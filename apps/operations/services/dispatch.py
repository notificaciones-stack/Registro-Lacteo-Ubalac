"""Today's published plan is the authority for driver operations."""
from collections import defaultdict

from django.core.exceptions import ValidationError
from django.db.models import F, Q
from django.utils import timezone

from ..models import CollectionProduct, DriverProfile, ProducerProduct, RouteSchedule, Vehicle

DRIVER_ROLES = {"DRIVER", "COLLECTOR"}
PRODUCT_CODES = {"MILK": "leche", "WHEY": "suero"}
OVERRIDE_REASON_MIN = 8


def field_driver(user):
    return not user.is_superuser and user.role in DRIVER_ROLES


def product_for(collection_type):
    return CollectionProduct.objects.filter(active=True, code=PRODUCT_CODES.get(collection_type)).first()


def producer_products(producer_ids=None):
    """Match the receipt rule: a legacy producer without settings can supply milk."""
    qs = ProducerProduct.objects.all()
    if producer_ids is not None:
        qs = qs.filter(producer_id__in=producer_ids)
    by_producer = defaultdict(set)
    for pk, code, active in qs.values_list("producer_id", "product__code", "product__active"):
        codes = by_producer[pk]
        if active:
            codes.add(code)
    return by_producer


def incompatible_producers(producers, collection_type, configured=None):
    producers = list(producers)
    if configured is None:
        configured = producer_products([producer.pk for producer in producers])
    code = PRODUCT_CODES.get(collection_type)
    return [producer.name for producer in producers
            if not producer.active or code not in configured.get(producer.pk, {"leche"})]


def producer_problem(names):
    sample = ", ".join(names[:3])
    if len(names) > 3:
        sample += f" y {len(names) - 3} más"
    return f"Hay productores inactivos o sin el producto programado: {sample}."


def needs_schedule_override(driver, route, vehicle):
    return vehicle.route_id != route.pk or vehicle.driver_id != driver.pk


def linked_vehicle_problem(*, driver, route, vehicle, override_reason=""):
    if not driver.is_active or driver.role not in DRIVER_ROLES:
        return "Seleccione un conductor activo."
    if not vehicle.active or not route.active:
        return "El vehículo y la ruta deben estar activos."
    if override_reason:
        if len(override_reason.strip()) < OVERRIDE_REASON_MIN:
            return "Indique el motivo del cambio de ruta o placa (mínimo 8 caracteres)."
        if not vehicle.route_id or not vehicle.route.active:
            return "Configure una ruta base activa para esta placa antes de usarla en un cambio para el turno."
        return ""
    if not vehicle.route_id or vehicle.route_id != route.pk:
        return "Vincule esta placa a la ruta seleccionada en Vehículos."
    if not vehicle.driver_id or vehicle.driver_id != driver.pk:
        return "La placa debe estar vinculada al conductor seleccionado."
    return ""


def driver_default_assignments(driver_ids):
    """Snapshot the active fleet and profile routes, without relying on names typed on vehicle records."""
    ids = set(driver_ids)
    if not ids:
        return {}
    home = {pk: {"routes": set(), "plates": []} for pk in ids}
    for driver_id, name in DriverProfile.objects.filter(
        user_id__in=ids, routes__active=True,
    ).values_list("user_id", "routes__name"):
        home[driver_id]["routes"].add(name)
    for driver_id, plate, route, route_active in Vehicle.objects.filter(
        driver_id__in=ids, active=True,
    ).values_list("driver_id", "plate", "route__name", "route__active"):
        home[driver_id]["plates"].append(plate)
        if route_active:
            home[driver_id]["routes"].add(route)
    for values in home.values():
        values["routes"] = sorted(values["routes"])
        values["plates"].sort()
    return home


def runnable_plans(user, *, today_only=False):
    today = timezone.localdate()
    codes = active_product_codes()
    product_types = [kind for kind, code in PRODUCT_CODES.items()
                     if code in codes]
    qs = RouteSchedule.objects.filter(
        driver=user, status=RouteSchedule.Status.PLANNED, scheduled_date__gte=today,
        driver__is_active=True, driver__role__in=DRIVER_ROLES, vehicle__active=True, route__active=True,
        collection_type__in=product_types, execution__isnull=True,
    ).filter(
        Q(vehicle__driver_id=F("driver_id"), vehicle__route_id=F("route_id"))
        | (Q(vehicle__route__active=True) & ~Q(override_reason="")),
    ).select_related("driver", "route", "vehicle")
    return qs.filter(scheduled_date=today) if today_only else qs


def active_product_codes():
    return set(CollectionProduct.objects.filter(active=True).values_list("code", flat=True))


def driver_plan_for_start(user, route, vehicle, product, schedule_id=None):
    codes_by_kind = {code: kind for kind, code in PRODUCT_CODES.items()}
    # Lock the base plan before reading its master relations and consuming it.
    qs = runnable_plans(user, today_only=True).filter(route=route, vehicle=vehicle)
    if schedule_id:
        qs = qs.filter(pk=schedule_id)
    if product:
        qs = qs.filter(collection_type=codes_by_kind.get(product.code, ""))
    plan = qs.select_for_update(of=("self",)).order_by("shift").first()
    if not plan:
        raise ValidationError("No tiene una programación disponible hoy para esa ruta, placa y producto.")
    chosen_product = product_for(plan.collection_type)
    if not chosen_product:
        raise ValidationError("El producto de la programación no está activo.")
    incompatible = incompatible_producers(plan.producers.all(), plan.collection_type)
    if incompatible:
        raise ValidationError(producer_problem(incompatible) + " Pida a Programaciones revisar el turno.")
    return plan, chosen_product
