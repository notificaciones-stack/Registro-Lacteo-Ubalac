"""Build a collection plan from the fleet and driver assignments."""
from collections import defaultdict
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Prefetch, Q
from django.utils import timezone

from apps.accounts.models import User
from apps.accounts.module_access import EDIT, access_for
from apps.auditlog.models import AuditEvent
from apps.auditlog.services import record_event

from ..models import DriverProfile, Producer, Route, RouteSchedule, RouteTrip, SchedulePlanningDay, Vehicle
from .schedules import record_schedule_history
from .dispatch import (
    driver_default_assignments, incompatible_producers, linked_vehicle_problem, needs_schedule_override,
    producer_problem, producer_products, product_for,
)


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


def planning_catalog(*, can_complete_route=False):
    routes = Route.objects.filter(active=True).only("id", "name")
    route_ids = {r.pk for r in routes}
    drivers = list(User.objects.filter(is_active=True, role__in=DRIVER_ROLES)
                   .only("id", "first_name", "last_name", "username", "role")
                   .order_by("first_name", "last_name", "username"))
    driver_ids = {driver.pk for driver in drivers}
    vehicles = list(Vehicle.objects.filter(active=True).filter(
        Q(driver_id__in=driver_ids) | Q(route__active=True),
    ).only("id", "plate", "name", "driver", "route"))
    linked = DriverProfile.objects.filter(user_id__in=[d.pk for d in drivers]).only("id", "user").prefetch_related(
        Prefetch("routes", queryset=Route.objects.filter(active=True).only("id").order_by()),
        Prefetch("producers", queryset=Producer.objects.filter(active=True).only("id").order_by()),
    )
    profiles = {p.user_id: p for p in linked}
    repairable = missing_vehicle_routes(vehicles) if can_complete_route else {}
    ready_routes = defaultdict(set)
    base_plates = defaultdict(list)
    incomplete_plates = defaultdict(list)
    fleet = []
    for vehicle in vehicles:
        if vehicle.driver_id in driver_ids:
            base_plates[vehicle.driver_id].append(vehicle.plate)
        route_id = vehicle.route_id or repairable.get(vehicle.pk)
        if route_id not in route_ids:
            incomplete_plates[vehicle.driver_id].append(vehicle.plate)
            continue
        ready_routes[vehicle.driver_id].add(route_id)
        fleet.append({
            "id": str(vehicle.pk), "label": str(vehicle), "plate": vehicle.plate, "driver": str(vehicle.driver_id or ""),
            "route": str(route_id), "needs_route": vehicle.route_id is None,
        })

    products_by_producer = producer_products()
    return {
        "drivers": [
            {
                "id": str(driver.pk), "label": driver.get_full_name() or driver.username, "username": driver.username,
                "routes": sorted(str(pk) for pk in ready_routes[driver.pk] | (
                    {r.pk for r in profiles[driver.pk].routes.all()} if driver.pk in profiles else set()
                )),
                "producers": [str(p.pk) for p in profiles[driver.pk].producers.all()] if driver.pk in profiles else [],
                "all_routes": driver.role == User.Role.COLLECTOR and driver.pk not in profiles,
                "base_plates": base_plates[driver.pk],
                "plates_without_route": incomplete_plates[driver.pk],
            }
            for driver in drivers
        ],
        "routes": [{"id": str(r.pk), "label": r.name} for r in routes],
        "vehicles": fleet,
        "producers": [
            {
                "id": str(p.pk),
                "label": " · ".join(dict.fromkeys(filter(None, (p.name, p.farm_name, p.village)))),
                "driver": str(p.assigned_driver_id or ""), "route": str(p.assigned_route_id or ""),
                "vehicle": str(p.assigned_vehicle_id or ""), "products": sorted(products_by_producer.get(p.pk, {"leche"})),
            }
            for p in Producer.objects.filter(active=True).only("id", "name", "farm_name", "village", "assigned_driver", "assigned_route", "assigned_vehicle")
        ],
        "limits": {"assignments": MAX_ASSIGNMENTS, "producers": MAX_PRODUCERS},
    }


def bookings(day, *, exclude_pk=None):
    qs = RouteSchedule.objects.filter(scheduled_date=day).exclude(status=RouteSchedule.Status.CANCELLED)
    if exclude_pk:
        qs = qs.exclude(pk=exclude_pk)
    qs = qs.order_by().only("id", "shift", "collection_type", "driver", "vehicle", "route").prefetch_related(
        Prefetch("producers", queryset=Producer.objects.only("id").order_by())
    )
    return [
        {"shift": row.shift, "collection_type": row.collection_type,
         "driver": str(row.driver_id), "vehicle": str(row.vehicle_id), "route": str(row.route_id),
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
            yield index, f"Ya está reservado en este turno: {labels}. Elija otra opción o cambie de turno."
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
        "producers": Producer.objects.filter(active=True),
    }
    available = {
        name: queryset.in_bulk({pk for row in rows for pk in (row[name] if name == "producers" else [row[name]])})
        for name, queryset in resources.items()
    }
    configured = producer_products(available["producers"])
    requested_links = {row["vehicle"] for row in rows if row.get("complete_vehicle_route")}
    can_complete = bool(requested_links and access_for(user).allows("vehicles", EDIT))
    repairable = missing_vehicle_routes([
        vehicle for pk, vehicle in available["vehicle"].items() if pk in requested_links
    ]) if can_complete else {}
    confirmed_links = {}
    override_reasons = {}
    errors = []
    for index, row in enumerate(rows, start=1):
        missing = [
            _RESOURCE_LABELS[name] for name, items in available.items()
            if any(pk not in items for pk in (row[name] if name == "producers" else [row[name]]))
        ]
        if missing:
            errors.append(f"Asignación {index}: selección inactiva o no disponible: {', '.join(missing)}.")
        if not missing:
            driver = available["driver"][row["driver"]]
            route = available["route"][row["route"]]
            vehicle = available["vehicle"][row["vehicle"]]
            reason = row.get("override_reason", "").strip() if needs_schedule_override(driver, route, vehicle) else ""
            problem = linked_vehicle_problem(driver=driver, route=route, vehicle=vehicle, override_reason=reason)
            if row.get("complete_vehicle_route") and reason:
                problem = "Seleccione si va a vincular la ruta base de la placa o a programar un cambio solo para el turno."
            elif row.get("complete_vehicle_route") and vehicle.route_id is None:
                if not can_complete:
                    problem = "Solo un usuario con permiso de edición en Vehículos puede vincular la placa a una ruta."
                elif vehicle.driver_id == driver.pk and repairable.get(vehicle.pk) == route.pk:
                    confirmed_links[vehicle.pk] = route
                    problem = ""
                else:
                    problem = "No se puede completar el vínculo de esta placa. Revise su conductor y ruta en Vehículos."
            if problem:
                errors.append(f"Asignación {index}: {problem}")
            elif reason:
                override_reasons[index] = reason
            incompatible = incompatible_producers(
                (available["producers"][pk] for pk in row["producers"]), row["collection_type"], configured,
            )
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

    for pk, route in confirmed_links.items():
        vehicle = available["vehicle"][pk]
        vehicle.route = route
        Vehicle.objects.filter(pk=pk).update(route=route, updated_at=timezone.now())
        record_event(actor=user, action=AuditEvent.Action.UPDATE, instance=vehicle,
                     changes={"route": route.name, "origin": "schedule_planner"}, request=request)

    defaults = driver_default_assignments(rows[index - 1]["driver"] for index in override_reasons)
    for index, row in enumerate(rows, start=1):
        reason = override_reasons.get(index, "")
        schedule = RouteSchedule.objects.create(
            scheduled_date=day, shift=row["shift"], collection_type=row["collection_type"],
            driver=available["driver"][row["driver"]], route=available["route"][row["route"]],
            vehicle=available["vehicle"][row["vehicle"]], notes=row["notes"], created_by=user, updated_by=user,
            override_reason=reason, default_assignment=defaults[row["driver"]] if reason else {},
        )
        schedule.producers.set(row["producers"])
        record_schedule_history(schedule, user, reason or "Asignación creada en el plan diario")
        record_event(actor=user, action=AuditEvent.Action.CREATE, instance=schedule,
                     changes={"schedule": str(schedule), "assignment_observation": schedule.assignment_observation}, request=request)

    if send_email:
        return queue_schedule_email(day, user, request=request)
    supersede_schedule_email(day)
    return None
