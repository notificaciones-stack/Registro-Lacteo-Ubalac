from decimal import Decimal

from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import serializers

from apps.operations.models import CollectionProduct, VehicleInspection, MilkReceipt, Producer, ProducerCollectionIncident, ProducerRequest, Route, RouteTrip, RouteSchedule, TripVehicleChange, Vehicle
from apps.operations.services import create_receipt


class CollectionCaptureSerializer(serializers.ModelSerializer):
    external_id = serializers.UUIDField()
    vehicle = serializers.PrimaryKeyRelatedField(queryset=Vehicle.objects.all(), required=False)
    liters = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal("0.01"))

    class Meta:
        model = ProducerCollectionIncident
        fields = ["external_id", "producer", "product", "trip", "vehicle", "collected_at", "liters", "observations", "support_type", "payment_method", "support_number"]
        extra_kwargs = {name: {"default": ""} for name in ("observations", "support_type", "payment_method", "support_number")}


class CollectionIncidentSerializer(serializers.ModelSerializer):
    product_name = serializers.CharField(source="product.name", read_only=True)
    vehicle = serializers.UUIDField(source="vehicle_id", read_only=True)
    vehicle_plate = serializers.CharField(source="vehicle.plate", read_only=True)
    route = serializers.UUIDField(source="trip.route_id", read_only=True)
    receipt_number = serializers.CharField(source="receipt.internal_number", read_only=True, allow_null=True)

    class Meta:
        model = ProducerCollectionIncident
        fields = ["producer", "producer_route", "product", "product_name", "trip", "vehicle", "vehicle_plate", "route", "collected_at", "liters",
                  "producer_outside_schedule", "observations", "support_type", "payment_method", "support_number",
                  "receipt", "receipt_number"]


class ProducerRequestSerializer(serializers.ModelSerializer):
    external_id = serializers.UUIDField(validators=[])
    kind = serializers.SerializerMethodField()
    collection = CollectionIncidentSerializer(source="collection_incident", read_only=True, allow_null=True)

    def get_kind(self, obj):
        return "OUTSIDE_ROUTE" if hasattr(obj, "collection_incident") else "NEW_PRODUCER"

    def validate(self, attrs):
        category = attrs.get("fiscal_category", "SUPPORT")
        if category != "SMALL" and not attrs.get("document_number", "").strip():
            raise serializers.ValidationError({"document_number": "Indique documento para esta clasificación."})
        if category != "SMALL" and not attrs.get("document_type"):
            attrs["document_type"] = "CC"  # compatibility with older mobile requests
        codes = attrs.get("requested_products", [])
        if not isinstance(codes, list) or not all(isinstance(code, str) for code in codes) or len(codes) > 100:
            raise serializers.ValidationError({"requested_products": "Seleccione una lista de códigos de producto."})
        if set(codes) - set(CollectionProduct.objects.filter(active=True).values_list("code", flat=True)):
            raise serializers.ValidationError({"requested_products": "Producto desconocido o inactivo."})
        return attrs

    class Meta:
        model = ProducerRequest
        fields = ["id", "external_id", "kind", "collection", "name", "fiscal_category", "document_type", "requested_products", "document_number", "farm_name", "phone", "municipality", "village", "notes", "email_status", "emailed_at", "created_at", "review_status", "review_reason", "resolved_producer"]
        read_only_fields = ["id", "email_status", "emailed_at", "created_at", "review_status", "review_reason", "resolved_producer"]


class CollectionProducerSerializer(serializers.ModelSerializer):
    assigned_to_trip = serializers.BooleanField(read_only=True)
    requires_review = serializers.SerializerMethodField()
    product_ids = serializers.SerializerMethodField()
    assigned_route = serializers.SerializerMethodField()
    assigned_routes = serializers.SerializerMethodField()

    def get_requires_review(self, obj):
        return not obj.assigned_to_trip

    def get_product_ids(self, obj):
        if not obj.active:
            return []
        prices = list(obj.product_prices.all())
        if prices:
            return [str(price.product_id) for price in prices if price.product.active]
        implicit_milk_id = self.context.get("implicit_milk_id")
        return [str(implicit_milk_id)] if implicit_milk_id else []

    def get_assigned_route(self, obj):
        routes = self.get_assigned_routes(obj)
        return routes[0] if routes else None

    def get_assigned_routes(self, obj):
        trip = self.context.get("trip")
        if not trip or not obj.assigned_to_trip:
            return []
        route_id = trip.schedule.producer_routes.get(str(obj.pk), str(trip.route_id)) if trip.schedule_id else str(trip.route_id)
        return [route_id]

    class Meta:
        model = Producer
        fields = ["id", "name", "farm_name", "municipality", "village", "active", "assigned_route", "assigned_routes", "assigned_to_trip", "requires_review", "product_ids"]


class ProducerSerializer(serializers.ModelSerializer):
    product_prices = serializers.SerializerMethodField()
    assigned_driver = serializers.SerializerMethodField()
    assigned_route = serializers.SerializerMethodField()
    assigned_routes = serializers.SerializerMethodField()
    assigned_vehicle = serializers.SerializerMethodField()

    def get_assigned_driver(self, obj):
        return self._legacy_assignment(obj).get("assigned_driver")

    def get_assigned_route(self, obj):
        return self._legacy_assignment(obj).get("assigned_route")

    def get_assigned_routes(self, obj):
        return self._legacy_assignment(obj).get("assigned_routes", [])

    def get_assigned_vehicle(self, obj):
        return self._legacy_assignment(obj).get("assigned_vehicle")

    def _legacy_assignment(self, obj):
        return self.context.get("legacy_assignments", {}).get(str(obj.pk), {})

    def get_product_prices(self, obj):
        prices = list(obj.product_prices.all()) if "implicit_milk" in self.context else list(obj.product_prices.select_related("product").all())
        implicit = self.context.get("implicit_milk")
        if not prices and implicit:
            return [{"product": str(implicit.pk), "product_name": implicit.name, "unit_price": None}]
        return [{"product": str(p.product_id), "product_name": p.product.name, "unit_price": str(p.unit_price) if p.unit_price is not None else None} for p in prices if p.product.active]

    class Meta:
        model = Producer
        fields = ["id", "fiscal_category", "document_type", "document_number", "name", "farm_name", "phone", "municipality", "village", "notes", "active", "product_prices", "assigned_driver", "assigned_route", "assigned_routes", "assigned_vehicle"]


class ProductSerializer(serializers.ModelSerializer):
    class Meta:
        model = CollectionProduct
        fields = ["id", "code", "name", "active", "family"]


class VehicleInspectionSerializer(serializers.ModelSerializer):
    external_id = serializers.UUIDField(validators=[])
    replacement_trip = serializers.UUIDField(write_only=True, required=False)
    vehicle_plate = serializers.CharField(source="vehicle.plate", read_only=True)

    class Meta:
        model = VehicleInspection
        fields = ["id", "external_id", "vehicle", "vehicle_plate", "inspected_on", "odometer_km", "brakes", "tires", "lights", "fluids", "tank_hygiene", "documents", "safety_kit", "observations", "safe_to_operate", "created_at", "replacement_trip"]
        read_only_fields = ["id", "inspected_on", "created_at"]

    def validate(self, attrs):
        from apps.operations.services.dispatch import field_driver, runnable_plans
        from apps.operations.services.vehicle_changes import available_replacements, can_change_vehicle
        from django.utils import timezone
        user = self.context["request"].user
        vehicle = attrs["vehicle"]
        replacement_trip_id = attrs.pop("replacement_trip", None)
        if field_driver(user):
            if replacement_trip_id:
                trip = RouteTrip.objects.filter(pk=replacement_trip_id, driver=user).first()
                if not trip or not can_change_vehicle(trip, user) or not available_replacements(trip).filter(pk=vehicle.pk).exists():
                    raise serializers.ValidationError("La placa no está disponible como reemplazo para este recorrido.")
            elif not (
                runnable_plans(user, today_only=True).filter(vehicle=vehicle).exists()
                or RouteTrip.objects.filter(driver=user, vehicle=vehicle, started_at__date=timezone.localdate(),
                                            ended_at__isnull=True).exists()
            ):
                raise serializers.ValidationError("La placa no está programada para su usuario hoy.")
        if not vehicle.tracks_odometer:
            attrs["odometer_km"] = None
        instance = VehicleInspection(**attrs, driver=self.context["request"].user)
        try:
            instance.full_clean(exclude=["external_id"])
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.message_dict if hasattr(exc, "message_dict") else exc.messages)
        return attrs


class RouteSerializer(serializers.ModelSerializer):
    class Meta:
        model = Route
        fields = ["id", "name", "description", "active"]


class VehicleSerializer(serializers.ModelSerializer):
    class Meta:
        model = Vehicle
        fields = ["id", "plate", "tracks_odometer", "route", "name", "driver", "driver_name", "driver_document", "driver_phone", "capacity_liters", "notes", "active"]


class RouteScheduleSerializer(serializers.ModelSerializer):
    driver_name = serializers.SerializerMethodField()
    route_name = serializers.CharField(source="route_labels", read_only=True)
    route_ids = serializers.SerializerMethodField()

    def get_route_ids(self, obj):
        return [str(route.pk) for route in obj.scheduled_routes]
    vehicle_plate = serializers.CharField(source="vehicle.plate", read_only=True)
    producer_details = serializers.SerializerMethodField()
    product_id = serializers.SerializerMethodField()
    shift_label = serializers.CharField(source="get_shift_display", read_only=True)
    collection_type_label = serializers.CharField(source="get_collection_type_display", read_only=True)
    status_label = serializers.CharField(source="get_status_display", read_only=True)

    def get_driver_name(self, obj):
        return obj.driver.get_full_name() or obj.driver.username

    def get_product_id(self, obj):
        from apps.operations.services.dispatch import product_for
        if obj.collection_type not in self.context.setdefault("chosen_products", {}):
            self.context["chosen_products"][obj.collection_type] = product_for(obj.collection_type)
        value = self.context["chosen_products"][obj.collection_type]
        return value.pk if value else None

    def get_producer_details(self, obj):
        return [{"id": str(p.id), "name": p.name, "farm_name": p.farm_name, "village": p.village, "route": obj.producer_routes.get(str(p.pk), str(obj.route_id))} for p in obj.producers.all()]

    class Meta:
        model = RouteSchedule
        fields = ["id", "scheduled_date", "shift", "shift_label", "collection_type", "collection_type_label", "product_id", "status", "status_label", "driver", "driver_name", "route", "route_name", "route_ids", "vehicle", "vehicle_plate", "producer_details", "notes", "updated_at"]


class ReplacementVehicleSerializer(serializers.ModelSerializer):
    class Meta:
        model = Vehicle
        fields = ["id", "plate", "name", "tracks_odometer"]


class VehicleChangeInputSerializer(serializers.Serializer):
    external_id = serializers.UUIDField()
    expected_revision = serializers.IntegerField(min_value=0)
    replacement = serializers.PrimaryKeyRelatedField(queryset=Vehicle.objects.all())
    inspection_id = serializers.UUIDField()
    reason = serializers.CharField(max_length=1000)


class TripVehicleChangeSerializer(serializers.ModelSerializer):
    previous_plate = serializers.CharField(source="previous_vehicle.plate", read_only=True)
    replacement_plate = serializers.CharField(source="replacement_vehicle.plate", read_only=True)

    class Meta:
        model = TripVehicleChange
        fields = ["id", "external_id", "previous_vehicle", "previous_plate", "replacement_vehicle", "replacement_plate",
                  "changed_at", "reason", "revision"]


class RouteTripSerializer(serializers.ModelSerializer):
    reopened_at = serializers.SerializerMethodField()
    shift_label = serializers.CharField(source="schedule.get_shift_display", read_only=True, default="Sin turno")
    tracks_odometer = serializers.BooleanField(source="uses_odometer", read_only=True)
    schedule = serializers.UUIDField(source="schedule_id", required=False, allow_null=True)

    def get_reopened_at(self, obj):
        # Stable revision token shared with close/fatigue endpoints (avoid Z vs +00:00 mismatches).
        return obj.reopened_at.isoformat() if obj.reopened_at else None

    product_name = serializers.CharField(source="product.name", read_only=True)
    route_name = serializers.CharField(source="route.name", read_only=True)
    vehicle_plate = serializers.CharField(source="vehicle.plate", read_only=True)
    driver_name = serializers.CharField(source="driver.get_full_name", read_only=True)

    class Meta:
        model = RouteTrip
        fields = ["id", "schedule", "shift_label", "tracks_odometer", "arrived_at", "arrival_odometer_km", "product", "product_name", "inspection", "route", "route_name", "vehicle", "vehicle_plate", "vehicle_revision", "driver", "driver_name", "started_at", "ended_at", "reopened_at", "notes"]
        read_only_fields = ["id", "driver", "driver_name", "started_at", "ended_at", "reopened_at", "arrived_at", "arrival_odometer_km", "vehicle_revision"]


class MilkReceiptSerializer(serializers.ModelSerializer):
    producer_document_type = serializers.CharField(source="producer.get_document_type_display", read_only=True)
    municipality = serializers.CharField(source="producer.municipality", read_only=True)
    village = serializers.CharField(source="producer.village", read_only=True)

    product_name = serializers.CharField(source="product.name", read_only=True)
    amounts = serializers.SerializerMethodField()
    unit_price = serializers.SerializerMethodField()

    def get_unit_price(self, obj):
        value = self.get_amounts(obj)["unit_price"]
        return str(value) if value is not None else None

    def get_amounts(self, obj):
        from apps.operations.services.pricing import receipt_amounts
        if not hasattr(obj, "_api_amounts"):
            obj._api_amounts = receipt_amounts(obj)
        return obj._api_amounts
    external_id = serializers.UUIDField(required=False, validators=[])
    collected_by_username = serializers.CharField(source="collected_by.username", read_only=True)
    collected_by_name = serializers.SerializerMethodField()
    producer_name = serializers.CharField(source="producer.name", read_only=True)
    producer_document = serializers.SerializerMethodField()
    farm_name = serializers.CharField(source="producer.farm_name", read_only=True)
    vehicle_plate = serializers.CharField(source="vehicle.plate", read_only=True)
    vehicle_name = serializers.CharField(source="vehicle.name", read_only=True)
    route_name = serializers.CharField(source="route.name", read_only=True, default="")

    class Meta:
        model = MilkReceipt
        fields = [
            "id",
            "external_id",
            "internal_number",
            "producer",
            "product", "product_name", "unit_price", "amounts",
            "producer_name",
            "producer_document", "producer_document_type", "municipality", "village",
            "farm_name",
            "route",
            "route_name",
            "trip",
            "vehicle",
            "vehicle_plate",
            "vehicle_name",
            "collected_by_username",
            "collected_by_name",
            "collected_at",
            "liters",
            "collection_shift",
            "source_reference",
            "support_type",
            "payment_method",
            "support_number",
            "observations",
            "source",
            "status",
            "sync_status",
            "created_at",
        ]
        read_only_fields = [
            "unit_price",
            "id",
            "internal_number",
            "collected_by_username",
            "producer_name",
            "producer_document", "producer_document_type", "municipality", "village",
            "farm_name",
            "vehicle_plate",
            "vehicle_name",
            "route_name",
            "trip",
            "source",
            "source_reference",
            "status",
            "sync_status",
            "created_at",
        ]

    def get_producer_document(self, obj):
        return f"{obj.producer.get_document_type_display()} {obj.producer.document_number}"

    def get_collected_by_name(self, obj):
        return obj.collected_by.get_full_name() or obj.collected_by.username

    def validate_producer(self, producer):
        if not producer.active:
            raise serializers.ValidationError("El productor está inactivo.")
        return producer

    def create(self, validated_data):
        request = self.context["request"]
        external_id = validated_data.pop("external_id", None)
        try:
            return create_receipt(
                user=request.user,
                request=request,
                external_id=external_id,
                source=MilkReceipt.Source.MOBILE,
                sync_status=MilkReceipt.SyncStatus.SYNCED,
                **validated_data,
            )
        except DjangoValidationError as exc:
            raise serializers.ValidationError(exc.message_dict if hasattr(exc, "message_dict") else exc.messages)
