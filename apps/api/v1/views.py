from datetime import timedelta

from django.conf import settings
from django.core.mail import send_mail
from django.contrib.auth.models import update_last_login
from django.db import connection, transaction
from django.db.models import Exists, OuterRef, Value
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers, mixins, status, viewsets
from rest_framework.authtoken.models import Token
from rest_framework.authtoken.serializers import AuthTokenSerializer
from rest_framework.decorators import action
from rest_framework.filters import SearchFilter
from rest_framework.pagination import PageNumberPagination
from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.accounts.module_access import MODULES, EDIT, VIEW, access_for
from apps.operations.services.dispatch import PRODUCT_CODES, field_driver, runnable_plans
from apps.operations.models import MilkReceipt, Producer, ProducerRequest, Route, RouteTrip, RouteSchedule, Vehicle
from apps.operations.assignments import driver_profile
from apps.operations.services.collection_incidents import CollectionConflict, submit_collection_incident
from apps.operations.services.documents import trip_producers
from apps.operations.services.trips import auto_close_expired_trips, close_trip, start_trip
from apps.operations.services.vehicle_changes import VehicleChangeConflict, available_replacements, can_change_vehicle, change_trip_vehicle

from .permissions import RoleWritePermission
from .serializers import MilkReceiptSerializer, ProducerRequestSerializer, ProducerSerializer, RouteSerializer, RouteScheduleSerializer, RouteTripSerializer, VehicleSerializer
from .serializers import (CollectionCaptureSerializer, CollectionProducerSerializer, ProductSerializer,
                          ReplacementVehicleSerializer, TripVehicleChangeSerializer, VehicleChangeInputSerializer,
                          VehicleInspectionSerializer)
from apps.operations.models import CollectionProduct, VehicleInspection


def scheduled_producer_assignments(plans):
    assignments = {}
    for plan in plans:
        for producer in plan.producers.all():
            producer_id = str(producer.pk)
            route_id = str(plan.producer_routes.get(producer_id, plan.route_id))
            assignment = assignments.setdefault(producer_id, {
                "assigned_driver": str(plan.driver_id),
                "assigned_route": route_id,
                "assigned_routes": [],
                "assigned_vehicle": str(plan.vehicle_id),
            })
            if route_id not in assignment["assigned_routes"]:
                assignment["assigned_routes"].append(route_id)
    return assignments


class ProducerRequestViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.CreateModelMixin, viewsets.GenericViewSet):
    serializer_class = ProducerRequestSerializer
    permission_classes = [RoleWritePermission]
    write_roles = {User.Role.DRIVER, User.Role.COLLECTOR}
    queryset = ProducerRequest.objects.select_related("collection_incident__trip", "collection_incident__product",
                                                     "collection_incident__vehicle", "collection_incident__receipt").order_by("-created_at", "-pk")

    def get_queryset(self):
        qs = super().get_queryset()
        if not self.request.user.is_superuser and self.request.user.role not in {User.Role.ADMIN, User.Role.SUPERVISOR, User.Role.ACCOUNTING}:
            qs = qs.filter(requested_by=self.request.user)
        if self.action == "list":
            kind = self.request.query_params.get("kind", "NEW_PRODUCER")
            if kind in {"NEW_PRODUCER", "OUTSIDE_ROUTE"}:
                qs = qs.filter(collection_incident__isnull=kind == "NEW_PRODUCER")
            if kind == "OUTSIDE_ROUTE" and "collected_on" in self.request.query_params:
                date = serializers.DateField().run_validation(self.request.query_params["collected_on"])
                qs = qs.filter(collection_incident__collected_at__date=date)
        return qs

    def create(self, request):
        from apps.operations.services.notifications import enqueue_notification
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        values = serializer.validated_data.copy()
        external_id = values.pop("external_id")
        with transaction.atomic():
            item, created = ProducerRequest.objects.get_or_create(external_id=external_id, defaults={"requested_by": request.user, **values})
            if item.requested_by_id != request.user.pk or hasattr(item, "collection_incident"):
                return Response({"detail": "Identificador ya registrado por otro usuario."}, status=409)
            if created:
                enqueue_notification(key=f"producer-request:{item.external_id}", subject="UBALAC · Solicitud de productor",
                    body=f"Solicitud {item.pk}. Revísela en la bandeja de productores de UBALAC.",
                    recipients=settings.ACCOUNTING_NOTIFICATION_EMAILS)
        item.refresh_from_db()
        return Response(self.get_serializer(item).data, status=201 if created else 200)

    @action(detail=False, methods=["post"], url_path="collection")
    def collection(self, request):
        access = access_for(request.user)
        if not field_driver(request.user) or (access.explicit("receipts") and not access.allows("receipts", EDIT)):
            return Response({"detail": "No tiene permiso para registrar una recolección."}, status=403)
        serializer = CollectionCaptureSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            item, created = submit_collection_incident(user=request.user, request=request, **serializer.validated_data)
        except CollectionConflict as exc:
            return Response({"detail": str(exc), "code": exc.code}, status=409)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.message_dict if hasattr(exc, "message_dict") else exc.messages)
        item.refresh_from_db()
        return Response(self.get_serializer(item).data, status=201 if created else 200)


class HealthCheckView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = []

    def get(self, request):
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
        return Response({"status": "ok"})


class ProductViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = ProductSerializer
    queryset = CollectionProduct.objects.filter(active=True)

    def get_queryset(self):
        qs = super().get_queryset()
        if field_driver(self.request.user) and getattr(self, "action", None) != "collection":
            plans = runnable_plans(self.request.user, today_only=True).values_list("collection_type", flat=True)
            return qs.filter(family__in=plans)
        return qs


class VehicleInspectionViewSet(mixins.ListModelMixin, mixins.CreateModelMixin, viewsets.GenericViewSet):
    sst_readable = True
    serializer_class = VehicleInspectionSerializer
    permission_classes = [RoleWritePermission]
    write_roles = {User.Role.DRIVER, User.Role.COLLECTOR}
    queryset = VehicleInspection.objects.select_related("vehicle", "driver")

    def get_queryset(self):
        qs = super().get_queryset()
        if not (self.request.user.is_superuser or self.request.user.role in {User.Role.ADMIN, User.Role.SUPERVISOR, User.Role.SST}):
            qs = qs.filter(driver=self.request.user)
        return qs

    def create(self, request, *args, **kwargs):
        import uuid
        external_id = request.data.get("external_id")
        try:
            external_id = uuid.UUID(str(external_id))
        except (ValueError, TypeError):
            return Response({"detail": "external_id inválido"}, status=400)
        existing = VehicleInspection.objects.filter(external_id=external_id).first()
        if existing:
            if existing.driver_id != request.user.pk:
                return Response({"detail": "Identificador de otro conductor"}, status=409)
            return Response(self.get_serializer(existing).data)
        return super().create(request, *args, **kwargs)

    def perform_create(self, serializer):
        from apps.operations.services.notifications import enqueue_notification
        from apps.auditlog.services import record_event
        from apps.auditlog.models import AuditEvent
        with transaction.atomic():
            item = serializer.save(driver=self.request.user)
            record_event(actor=self.request.user, action=AuditEvent.Action.CREATE, instance=item, request=self.request)
            if item.has_issues or not item.safe_to_operate:
                enqueue_notification(key=f"inspection:{item.pk}", subject="UBALAC · Novedad en inspección vehicular", body=f"Placa: {item.vehicle.plate}\nConductor: {self.request.user}\nNovedades: {item.observations}\nApto: {item.safe_to_operate}")


class SecureTokenView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [AnonRateThrottle]

    def post(self, request):
        serializer = AuthTokenSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        user = serializer.validated_data["user"]
        if user.must_change_password:
            return Response(
                {"detail": "Debe cambiar la contraseña desde el portal web."},
                status=status.HTTP_403_FORBIDDEN,
            )
        profile = driver_profile(user) if user.role in {User.Role.DRIVER, User.Role.COLLECTOR} else None
        if profile and profile.device_id and request.headers.get("X-Device-ID") != profile.device_id:
            return Response({"detail": "Equipo no autorizado. Solicite al administrador que registre el ID de este dispositivo."}, status=status.HTTP_403_FORBIDDEN)
        with transaction.atomic():
            Token.objects.filter(user=user).delete()
            token = Token.objects.create(user=user)
            update_last_login(None, user)
        expires_at = timezone.now() + timedelta(hours=settings.API_TOKEN_TTL_HOURS)
        return Response(
            {
                "token": token.key,
                "expires_at": expires_at.isoformat(),
                "user": {"id": str(user.pk), "username": user.username, "role": user.role},
            }
        )


class CollectionProducerPagination(PageNumberPagination):
    page_size_query_param = "page_size"
    max_page_size = 250


class ProducerViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = ProducerSerializer
    permission_classes = [RoleWritePermission]
    queryset = Producer.objects.filter(active=True)
    search_fields = ["name", "document_number", "farm_name"]
    ordering_fields = ["name", "document_number"]

    def get_serializer_context(self):
        context = super().get_serializer_context()
        if field_driver(self.request.user):
            plans = list(runnable_plans(self.request.user, today_only=True).prefetch_related("producers"))
            context["legacy_assignments"] = scheduled_producer_assignments(plans)
        return context

    def get_queryset(self):
        if field_driver(self.request.user):
            plans = runnable_plans(self.request.user, today_only=True).order_by()
            active = RouteTrip.objects.filter(driver=self.request.user, ended_at__isnull=True, schedule__isnull=False)
            from django.db.models import Q
            return self.queryset.filter(Q(route_schedules__in=plans) | Q(route_schedules__execution__in=active)).distinct()
        return self.queryset

    @action(detail=False, methods=["get"], url_path="collection", filter_backends=[SearchFilter],
            search_fields=["name", "farm_name", "municipality", "village"], serializer_class=CollectionProducerSerializer,
            pagination_class=CollectionProducerPagination)
    def collection(self, request):
        if not field_driver(request.user):
            return Response({"detail": "Disponible solo para conductores y recolectores."}, status=403)
        trip_param = request.query_params.get("trip")
        trip = None
        assigned = Value(False)
        if trip_param is not None or request.query_params.get("scope") != "directory":
            trip_id = serializers.UUIDField().run_validation(trip_param)
            trip = get_object_or_404(RouteTrip.objects.select_related("schedule", "driver", "product"), pk=trip_id, driver=request.user)
            assigned = Exists(trip_producers(trip).filter(pk=OuterRef("pk")))
        context = {
            **self.get_serializer_context(),
            "implicit_milk_id": CollectionProduct.objects.filter(code="leche", active=True).values_list("pk", flat=True).first(),
            "trip": trip,
        }
        producers = Producer.objects.all() if request.query_params.get("include_inactive") == "1" else self.queryset
        catalog = (producers.annotate(assigned_to_trip=assigned)
                   .prefetch_related("product_prices__product").order_by("-assigned_to_trip", "name", "pk"))
        catalog = self.filter_queryset(catalog)
        page = self.paginate_queryset(catalog)
        if page is not None:
            return self.get_paginated_response(self.get_serializer(page, many=True, context=context).data)
        return Response(self.get_serializer(catalog, many=True, context=context).data)


class VehicleViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = VehicleSerializer
    permission_classes = [RoleWritePermission]
    queryset = Vehicle.objects.filter(active=True)
    search_fields = ["plate", "name"]
    ordering_fields = ["plate", "name"]

    def get_queryset(self):
        if field_driver(self.request.user):
            return self.queryset.filter(pk__in=runnable_plans(self.request.user, today_only=True).order_by().values("vehicle_id"))
        return self.queryset


class RouteViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = RouteSerializer
    permission_classes = [RoleWritePermission]
    queryset = Route.objects.filter(active=True)
    search_fields = ["name"]
    ordering_fields = ["name"]

    def get_queryset(self):
        if field_driver(self.request.user):
            return self.queryset.filter(pk__in={r.pk for plan in runnable_plans(self.request.user, today_only=True) for r in plan.scheduled_routes})
        return self.queryset


class DriverConfigurationView(APIView):
    """The authenticated driver only; never expose module or login passwords."""

    def get(self, request):
        if request.user.role not in {User.Role.DRIVER, User.Role.COLLECTOR}:
            return Response({"detail": "Disponible solo para conductores."}, status=status.HTTP_403_FORBIDDEN)
        user = request.user
        profile = driver_profile(user)
        access = access_for(user)
        today = timezone.localdate()
        active_trip = (RouteTrip.objects.filter(driver=user, ended_at__isnull=True, started_at__date=today)
                       .select_related("schedule", "schedule__driver", "schedule__route", "schedule__vehicle", "route", "vehicle", "product")
                       .first()) if access.allows("trips") else None
        upcoming = list(runnable_plans(user).prefetch_related("producers").order_by("scheduled_date", "shift", "route__name"))
        active_plan = active_trip.schedule if active_trip and active_trip.schedule_id else None
        context_plans = [plan for plan in upcoming if plan.scheduled_date == today]
        if active_plan:
            context_plans.append(active_plan)
        producer_ids = {producer.pk for plan in context_plans for producer in plan.producers.all()}
        product_families = {plan.collection_type for plan in context_plans}
        active_products = CollectionProduct.objects.filter(active=True, family__in=("MILK", "WHEY"))
        products = list(active_products.filter(family__in=product_families))
        collection_products = active_products if access.allows("receipts") else active_products.none()
        routes = {route.pk: route for plan in context_plans for route in plan.scheduled_routes}
        vehicles = {plan.vehicle_id: plan.vehicle for plan in context_plans}
        if active_trip:
            routes[active_trip.route_id] = active_trip.route
            vehicles[active_trip.vehicle_id] = active_trip.vehicle
        inspections = VehicleInspection.objects.filter(driver=user, inspected_on=today, vehicle_id__in=vehicles) if access.allows("inspections") else VehicleInspection.objects.none()
        accesses = {key: access.get(key) for key in MODULES}
        # Operational driver workflows have legacy access until explicitly restricted.
        for key, level in (("planning", VIEW), ("reopen", EDIT)):
            if not access.explicit(key):
                accesses[key] = level
        producers = (Producer.objects.filter(pk__in=producer_ids).prefetch_related("product_prices__product")
                     if access.allows("receipts") else Producer.objects.none())
        context = {
            "implicit_milk": next((item for item in products if item.code == "leche"), None),
            "legacy_assignments": scheduled_producer_assignments(context_plans),
        }
        codes_to_id = {p.code: p.pk for p in CollectionProduct.objects.filter(active=True, code__in=PRODUCT_CODES.values())}
        return Response({
            "plan_governed": True, "business_date": today, "module_access": accesses,
            "user": {"id": str(user.pk), "username": user.username, "name": user.get_full_name(), "email": user.email, "role": user.role},
            "document_number": profile.document_number if profile else "",
            "phone": profile.phone if profile else "",
            "device_registered": bool(profile and profile.device_id),
            "products": ProductSerializer(products, many=True).data,
            "collection_products": ProductSerializer(collection_products, many=True).data,
            "today_inspections": VehicleInspectionSerializer(inspections, many=True).data,
            "routes": RouteSerializer(routes.values(), many=True).data,
            "vehicles": VehicleSerializer(vehicles.values(), many=True).data,
            "producers": ProducerSerializer(producers, many=True, context=context).data,
            "schedules": RouteScheduleSerializer(upcoming, many=True, context={"codes_to_id": codes_to_id}).data,
            "active_schedule": RouteScheduleSerializer(active_plan, context={"codes_to_id": codes_to_id}).data if active_plan else None,
        })


class DriverScheduleViewSet(mixins.ListModelMixin, viewsets.GenericViewSet):
    serializer_class = RouteScheduleSerializer
    permission_classes = [RoleWritePermission]
    queryset = RouteSchedule.objects.select_related("driver", "route", "vehicle").prefetch_related("producers")

    def get_queryset(self):
        if field_driver(self.request.user):
            return runnable_plans(self.request.user).prefetch_related("producers").order_by("scheduled_date", "shift", "route__name")
        qs = super().get_queryset().filter(status=RouteSchedule.Status.PLANNED)
        if not (self.request.user.is_superuser or self.request.user.role in {User.Role.ADMIN, User.Role.SUPERVISOR}):
            qs = qs.filter(driver=self.request.user)
        return qs.filter(scheduled_date__gte=timezone.localdate()).order_by("scheduled_date", "shift", "route__name")


class RouteTripViewSet(mixins.RetrieveModelMixin, mixins.ListModelMixin, viewsets.GenericViewSet):
    serializer_class = RouteTripSerializer
    permission_classes = [RoleWritePermission]
    write_roles = {User.Role.ADMIN, User.Role.SUPERVISOR, User.Role.COLLECTOR, User.Role.DRIVER}
    queryset = RouteTrip.objects.select_related("route", "vehicle", "driver")

    def get_queryset(self):
        auto_close_expired_trips()
        qs = super().get_queryset()
        if not field_driver(self.request.user) and (self.request.user.is_superuser or self.request.user.role in {User.Role.ADMIN, User.Role.SUPERVISOR} or access_for(self.request.user).explicit("trips")):
            return qs
        return qs.filter(driver=self.request.user)

    def create(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            trip = start_trip(user=request.user, route=serializer.validated_data["route"], vehicle=serializer.validated_data["vehicle"], product=serializer.validated_data.get("product"), inspection=serializer.validated_data.get("inspection"), schedule_id=serializer.validated_data.get("schedule_id"), request=request)
        except DjangoValidationError as exc:
            return Response({"detail": exc.messages}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(trip).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["get", "post"], url_path="reopen-request")
    def reopen_request(self, request, pk=None):
        from apps.fleet.models import ReopenRequest
        from apps.fleet.services import request_reopen
        trip = self.get_object()
        if request.user.role not in {User.Role.DRIVER, User.Role.COLLECTOR} or trip.driver_id != request.user.pk:
            return Response({"detail": "Solo puede consultar o solicitar la reapertura de su recorrido."}, status=403)
        if request.method == "POST":
            try:
                item = request_reopen(trip=trip, user=request.user, reason=str(request.data.get("reason", "")), request=request)
            except DjangoValidationError as exc:
                return Response({"detail": exc.messages}, status=400)
        else:
            requests = ReopenRequest.objects.filter(trip=trip)
            if trip.ended_at:
                requests = requests.filter(closed_at=trip.ended_at)
            item = requests.first()
        return Response({"status": item.status if item else None, "resolution": item.resolution if item else ""})

    @action(detail=True, methods=["get", "post"], url_path="vehicle-changes")
    def vehicle_changes(self, request, pk=None):
        trip = self.get_object()
        if request.method != "POST":
            allowed = can_change_vehicle(trip, request.user)
            vehicles = available_replacements(trip) if allowed else Vehicle.objects.none()
            inspections = VehicleInspection.objects.filter(
                driver=request.user, vehicle__in=vehicles, inspected_on=timezone.localdate(),
            ) if access_for(request.user).allows("inspections") else VehicleInspection.objects.none()
            return Response({
                "trip": self.get_serializer(trip).data,
                "can_change": allowed,
                "available_vehicles": ReplacementVehicleSerializer(vehicles, many=True).data,
                "inspections": VehicleInspectionSerializer(inspections, many=True).data,
                "history": TripVehicleChangeSerializer(
                    trip.vehicle_changes.select_related("previous_vehicle", "replacement_vehicle"), many=True,
                ).data,
            })
        values = VehicleChangeInputSerializer(data=request.data)
        values.is_valid(raise_exception=True)
        try:
            trip, change, created = change_trip_vehicle(
                trip=trip, user=request.user, request=request, **values.validated_data,
            )
        except VehicleChangeConflict as exc:
            return Response({"detail": str(exc), "code": "VEHICLE_CHANGE_CONFLICT"}, status=409)
        except DjangoValidationError as exc:
            return Response({"detail": exc.messages}, status=400)
        return Response({
            "trip": self.get_serializer(trip).data,
            "change": TripVehicleChangeSerializer(change).data,
        }, status=201 if created else 200)

    @action(detail=True, methods=["post"], url_path="arrival")
    @transaction.atomic
    def arrival(self, request, pk=None):
        from apps.operations.services.trips import register_arrival
        trip = self.get_object()
        field = serializers.IntegerField(min_value=0, max_value=2147483647, allow_null=True)
        try:
            reading = field.run_validation(request.data.get("odometer_km"))
            revision = serializers.IntegerField(min_value=0, allow_null=True).run_validation(request.data.get("vehicle_revision"))
            trip = register_arrival(trip=trip, user=request.user, reading=reading, expected_vehicle_revision=revision, request=request)
        except DjangoValidationError as exc:
            return Response({"detail": exc.messages}, status=400)
        except serializers.ValidationError as exc:
            return Response({"odometer_km": exc.detail}, status=400)
        return Response(self.get_serializer(trip).data)

    @action(detail=True, methods=["post"])
    @transaction.atomic
    def close(self, request, pk=None):
        try:
            trip = self.get_object()
            trip = RouteTrip.objects.select_for_update().get(pk=trip.pk)
            from apps.fleet.services import cycle_for
            from apps.fleet.models import FatigueSurvey
            if "expected_cycle" in request.data:
                if request.data["expected_cycle"] != cycle_for(trip):
                    return Response({"detail": "El recorrido fue reabierto en la web. Sincronice para continuar.", "code": "TRIP_REOPENED"}, status=409)
                if not trip.ended_at and not FatigueSurvey.objects.filter(trip=trip, cycle=cycle_for(trip)).exists():
                    return Response({"detail": "Complete y sincronice la encuesta de fatiga antes de cerrar."}, status=400)
            if trip.ended_at:
                return Response(self.get_serializer(trip).data)
            trip = close_trip(trip=trip, user=request.user, request=request)
        except DjangoValidationError as exc:
            trip = self.get_object()
            if trip.ended_at:
                return Response(self.get_serializer(trip).data)
            return Response({"detail": exc.messages}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(trip).data)


class MilkReceiptViewSet(viewsets.ModelViewSet):
    serializer_class = MilkReceiptSerializer
    permission_classes = [RoleWritePermission]
    write_roles = {User.Role.ADMIN, User.Role.SUPERVISOR, User.Role.COLLECTOR, User.Role.DRIVER}
    http_method_names = ["get", "post", "head", "options"]
    queryset = MilkReceipt.objects.select_related("producer", "vehicle", "route", "trip", "collected_by")
    filterset_fields = ["producer", "product", "vehicle", "status", "sync_status", "collected_at"]
    search_fields = ["internal_number", "producer__name", "vehicle__plate"]
    ordering_fields = ["collected_at", "liters", "created_at"]
    ordering = ["-collected_at"]

    def get_queryset(self):
        qs = super().get_queryset()
        if self.request.user.role in {User.Role.DRIVER, User.Role.COLLECTOR} and not self.request.user.is_superuser:
            return qs.filter(collected_by=self.request.user)
        return qs

    def create(self, request, *args, **kwargs):
        external_id = request.data.get("external_id")
        if external_id:
            external_id = serializers.UUIDField().run_validation(external_id)
            existing = MilkReceipt.objects.filter(external_id=external_id).first()
            if existing:
                if existing.collected_by_id != request.user.pk:
                    return Response({"detail": "El identificador de sincronización ya está en uso."}, status=status.HTTP_409_CONFLICT)
                from decimal import Decimal, InvalidOperation
                try:
                    changed = (str(request.data.get("producer")) != str(existing.producer_id)
                        or str(request.data.get("vehicle")) != str(existing.vehicle_id)
                        or (request.data.get("product") and str(request.data["product"]) != str(existing.product_id))
                        or Decimal(str(request.data.get("liters"))) != existing.liters)
                except InvalidOperation:
                    changed = True
                if changed:
                    return Response({"detail": "El identificador corresponde a un recibido con datos diferentes."}, status=409)
                return Response(self.get_serializer(existing).data, status=status.HTTP_200_OK)
            if ProducerRequest.objects.filter(external_id=external_id, collection_incident__isnull=False).exists():
                return Response({"detail": "El identificador corresponde a una solicitud de recolección.",
                                 "code": "COLLECTION_REQUEST_EXISTS"}, status=409)
        return super().create(request, *args, **kwargs)

    @action(detail=True, methods=["get"], url_path="voucher")
    def voucher(self, request, pk=None):
        receipt = self.get_object()
        return Response(
            {
                "document_type": "MILK_COLLECTION_RECEIPT",
                "copy_for": "PRODUCER",
                "receipt": self.get_serializer(receipt).data,
            }
        )
