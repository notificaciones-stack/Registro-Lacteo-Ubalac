"""Build a collection plan from the fleet and driver assignments."""
from collections import defaultdict
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F, Prefetch
from django.utils import timezone

from apps.accounts.models import User
from apps.auditlog.models import AuditEvent
from apps.auditlog.services import record_event

from ..assignments import producer_route_ids
from ..models import CollectionProduct, DriverProfile, Producer, Route, RouteSchedule, RouteTrip, SchedulePlanningDay, Vehicle
from .schedules import record_schedule_history
from .dispatch import incompatible_producers, producer_problem, producer_products, product_for


DRIVER_ROLES = (User.Role.DRIVER, User.Role.COLLECTOR)
MAX_ASSIGNMENTS = 50
MAX_PRODUCERS = 500
_RESOURCE_LABELS = {"driver": "el conductor", "vehicle": "el camión", "route": "la ruta", "producers": "uno o más productores"}


def tomorrow():
    return timezone.localdate() + timedelta(days=1)


def lock_schedule_days(*dates):
    """Serialize web changes and publication for a date, including the first plan."""
    for day in sorted(set(dates)):
        SchedulePlanningDay.objects.select_for_update().get_or_create(date=day)


def missing_vehicle_routes(vehicles):
    """Only suggest a route for an already assigned plate with one active route in its driver's profile."""
    incomplete = [vehicle for vehicle in vehicles if vehicle.driver_id and not vehicle.route_id]
    if not incomplete:
        return {}
    active_trips = set(RouteTrip.objects.filter(
        vehicle__in=incomplete, ended_at__isnull=True,
    ).values_list("vehicle_id", flat=True))
    choices = defaultdict(set)
    for driver_id, route_id in DriverProfile.objects.filter(
        user_id__in={vehicle.driver_id for vehicle in incomplete}, routes__active=True,
    ).values_list("user_id", "routes__pk"):
        choices[driver_id].add(route_id)
    return {vehicle.pk: next(iter(choices[vehicle.driver_id])) for vehicle in incomplete
            if vehicle.pk not in active_trips and len(choices[vehicle.driver_id]) == 1}


def planning_producers():
    producers = Producer.objects.select_related("assigned_route").prefetch_related("additional_routes").only(
        "id", "name", "farm_name", "village", "active", "assigned_route__name",
    ).order_by(F("assigned_route__name").asc(nulls_first=True), "assigned_route_id", "name", "pk")
    products_by_producer = producer_products()
    families = dict(CollectionProduct.objects.filter(active=True).values_list("code", "family"))
    result = []
    for producer in producers:
        route_ids = list(producer_route_ids(producer))
        route_names = ([producer.assigned_route.name] if producer.assigned_route_id else [])
        additional_routes = [
            route for route in producer.additional_routes.all()
            if route.pk != producer.assigned_route_id
        ]
        route_names.extend(route.name for route in additional_routes)
        result.append({
            "id": str(producer.pk),
            "label": " · ".join(dict.fromkeys(filter(None, (producer.name, producer.farm_name, producer.village)))),
            "active": producer.active,
            "route": str(producer.assigned_route_id or (route_ids[0] if route_ids else "")),
            "routes": [str(route_id) for route_id in route_ids],
            "route_label": " · ".join(route_names) if route_names else "Sin ruta",
            "products": sorted({
                families[code] for code in products_by_producer.get(producer.pk, {"leche"})
                if producer.active and code in families
            }),
        })
    return result


def planning_catalog():
    routes = Route.objects.filter(active=True).only("id", "name")
    drivers = list(User.objects.filter(is_active=True, role__in=DRIVER_ROLES)
                   .only("id", "first_name", "last_name", "username", "role")
                   .order_by("first_name", "last_name", "username"))
    vehicles = Vehicle.objects.filter(active=True)
    fleet = [{"id": str(v.pk), "label": str(v), "plate": v.plate} for v in vehicles]
    return {
        "drivers": [
            {
                "id": str(driver.pk), "label": driver.get_full_name() or driver.username, "username": driver.username,
            }
            for driver in drivers
        ],
        "routes": [{"id": str(r.pk), "label": r.name} for r in routes],
        "vehicles": fleet,
        "producers": planning_producers(),
        "limits": {"assignments": MAX_ASSIGNMENTS, "producers": MAX_PRODUCERS},
    }


def bookings(day, *, exclude_pk=None):
    qs = RouteSchedule.objects.filter(scheduled_date=day).exclude(status=RouteSchedule.Status.CANCELLED)
    if exclude_pk:
        qs = qs.exclude(pk=exclude_pk)
    qs = qs.order_by().select_related("driver").only(
        "id", "shift", "collection_type", "driver__first_name", "driver__last_name", "driver__username", "vehicle", "route",
    ).prefetch_related(
        Prefetch("producers", queryset=Producer.objects.only("id").order_by())
    )
    return [
        {"id": str(row.pk), "shift": row.shift, "collection_type": row.collection_type,
         "driver": str(row.driver_id), "driver_label": row.driver.get_full_name() or row.driver.username,
         "vehicle": str(row.vehicle_id), "route": str(row.route_id),
         "producers": [str(producer.pk) for producer in row.producers.all()]}
        for row in qs
    ]


def _resource_keys(row):
    shift = row["shift"]
    for name in ("driver", "vehicle"):
        yield name, (shift, name, str(row[name]))
    for producer in row["producers"]:
        yield "producers", (shift, "producer", row["collection_type"], str(producer))


def booking_conflicts(rows, occupied):
    reserved = {key for row in occupied for _, key in _resource_keys(row)}
    for index, row in enumerate(rows, start=1):
        keys = tuple(_resource_keys(row))
        fields = list(dict.fromkeys(name for name, key in keys if key in reserved))
        if fields:
            labels = ", ".join(_RESOURCE_LABELS[name] for name in fields)
            yield index, f"Ya está reservado en este turno: {labels}. Revise las asignaciones guardadas del día para editar la que corresponde, o elija otros recursos."
        reserved.update(key for _, key in keys)


def schedule_booking(form):
    values = form.cleaned_data
    return {
        "shift": values["shift"], "collection_type": values["collection_type"],
        **{name: values[name].pk for name in ("driver", "vehicle", "route")},
        "producers": [producer.pk for producer in values["producers"]],
    }


@transaction.atomic
def save_batched_schedules(*, day, rows, user, send_email, request=None):
    from .schedule_mail import queue_schedule_email, supersede_schedule_email

    lock_schedule_days(day)
    resources = {
        "driver": User.objects.filter(is_active=True, role__in=DRIVER_ROLES),
        "vehicle": Vehicle.objects.select_for_update().filter(active=True).order_by("pk").prefetch_related("route"),
        "route": Route.objects.filter(active=True),
        "producers": Producer.objects.filter(active=True).prefetch_related("additional_routes"),
    }
    available = {
        name: queryset.in_bulk({pk for row in rows for pk in (row[name] if name == "producers" else [row[name]])})
        for name, queryset in resources.items()
    }
    configured = producer_products(available["producers"])
    errors = []
    route_ids = set(Route.objects.filter(active=True, pk__in=[pk for row in rows for pk in row.get("routes", [row["route"]])]).values_list("pk", flat=True))
    for index, row in enumerate(rows, start=1):
        selected = set(row.get("routes", [row["route"]]))
        if row["driver"] not in available["driver"] or row["vehicle"] not in available["vehicle"] or not selected <= route_ids:
            errors.append(f"Asignación {index}: selección inactiva o no disponible (conductor, placa o ruta).")
            continue
        producers = [available["producers"].get(pk) for pk in row["producers"]]
        if any(
            p is None
            or (
                producer_route_ids(p) and not set(producer_route_ids(p)).intersection(selected)
            )
            for p in producers
        ):
            errors.append(f"Asignación {index}: los productores con ruta asignada deben pertenecer a una de las rutas seleccionadas.")
            continue
        incompatible = incompatible_producers(producers, row["collection_type"], configured)
        if incompatible:
            errors.append(f"Asignación {index}: {producer_problem(incompatible)}")
    inactive_kinds = {row["collection_type"] for row in rows if row["collection_type"]}.difference(
        kind for kind in ("MILK", "WHEY") if product_for(kind)
    )
    if inactive_kinds:
        errors.append("Uno de los productos programados no está activo.")
    errors += [f"Asignación {index}: {message}" for index, message in booking_conflicts(rows, bookings(day))]
    if errors:
        raise ValidationError(errors)

    for row in rows:
        reason = row.get("override_reason", "").strip()
        selected = set(row.get("routes", [row["route"]]))
        schedule = RouteSchedule.objects.create(
            scheduled_date=day, shift=row["shift"], collection_type=row["collection_type"],
            driver=available["driver"][row["driver"]], route=available["route"][row["route"]],
            vehicle=available["vehicle"][row["vehicle"]], notes=row["notes"], created_by=user, updated_by=user,
            override_reason="", producer_routes={
                str(pk): str(
                    next(
                        (
                            route_id for route_id in producer_route_ids(available["producers"][pk])
                            if route_id in selected
                        ),
                        row["route"],
                    )
                )
                for pk in row["producers"]
            },
        )
        schedule.routes.set(row.get("routes", [row["route"]]))
        schedule.producers.set(row["producers"])
        record_schedule_history(schedule, user, reason or "Asignación creada en el plan diario")
        record_event(actor=user, action=AuditEvent.Action.CREATE, instance=schedule,
                     changes={"schedule": str(schedule), "assignment_observation": schedule.assignment_observation}, request=request)

    if send_email:
        return queue_schedule_email(day, user, request=request)
    supersede_schedule_email(day)
    return None
