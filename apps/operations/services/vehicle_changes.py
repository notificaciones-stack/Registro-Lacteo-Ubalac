from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.accounts.module_access import EDIT, access_for
from apps.auditlog.models import AuditEvent
from apps.auditlog.services import record_event
from ..models import RouteTrip, TripVehicleChange, Vehicle, VehicleInspection
from .dispatch import field_driver
from .trips import trip_day_cutoff


class VehicleChangeConflict(Exception):
    pass


def can_change_vehicle(trip, user):
    return (
        field_driver(user) and trip.driver_id == user.pk and access_for(user).allows("trips", EDIT)
        and not trip.ended_at and not trip.arrived_at and timezone.now() < trip_day_cutoff(trip)
    )


def available_replacements(trip):
    in_use = RouteTrip.objects.filter(ended_at__isnull=True).values("vehicle_id")
    return Vehicle.objects.filter(active=True).exclude(pk=trip.vehicle_id).exclude(pk__in=in_use)


@transaction.atomic
def change_trip_vehicle(*, trip, user, external_id, expected_revision, replacement, inspection_id, reason, request=None):
    if not field_driver(user) or trip.driver_id != user.pk or not access_for(user).allows("trips", EDIT):
        raise PermissionDenied()
    locked = RouteTrip.objects.select_for_update().get(pk=trip.pk)
    existing = TripVehicleChange.objects.filter(external_id=external_id).first()
    if existing:
        if (
            existing.trip_id != locked.pk or existing.replacement_vehicle_id != replacement.pk
            or existing.replacement_inspection_id != inspection_id or existing.reason != reason
            or existing.revision != expected_revision + 1
        ):
            raise VehicleChangeConflict("El identificador ya corresponde a otro reporte de varado.")
        return locked, existing, False
    if not can_change_vehicle(locked, user):
        raise ValidationError("El cambio se registra en un recorrido activo antes de confirmar la llegada.")
    if locked.vehicle_revision != expected_revision:
        raise VehicleChangeConflict("La placa del recorrido cambió. Actualice el recorrido y revise el historial.")
    replacement = Vehicle.objects.select_for_update().filter(pk=replacement.pk).first()
    if not replacement or not available_replacements(locked).filter(pk=replacement.pk).exists():
        raise VehicleChangeConflict("La placa de reemplazo ya no está disponible. Actualice la lista.")
    inspection = VehicleInspection.objects.filter(
        driver=user, vehicle=replacement, inspected_on=timezone.localdate(),
    ).first()
    if not inspection or inspection.pk != inspection_id or not inspection.safe_to_operate:
        raise ValidationError("Confirme la inspección apta más reciente del vehículo de reemplazo.")
    inspection.full_clean()

    try:
        with transaction.atomic():
            change = TripVehicleChange.objects.create(
                external_id=external_id, trip=locked, previous_vehicle_id=locked.vehicle_id,
                replacement_vehicle=replacement, previous_inspection_id=locked.inspection_id,
                replacement_inspection=inspection, previous_tracks_odometer=locked.uses_odometer,
                changed_at=timezone.now(), revision=locked.vehicle_revision + 1, reason=reason,
            )
            locked.vehicle = replacement
            locked.inspection = inspection
            locked.tracks_odometer = replacement.tracks_odometer
            locked.vehicle_revision = change.revision
            locked.save(update_fields=["vehicle", "inspection", "tracks_odometer", "vehicle_revision", "updated_at"])
    except IntegrityError:
        raise VehicleChangeConflict("La placa o el identificador se usaron en otro cambio. Actualice el recorrido.") from None

    record_event(actor=user, action=AuditEvent.Action.UPDATE, instance=locked, changes={
        "reason": "VEHICLE_BREAKDOWN", "previous_plate": change.previous_vehicle.plate,
        "replacement_plate": replacement.plate, "details": reason, "vehicle_change": str(change.pk),
    }, request=request)
    return locked, change, True
