from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Count, Max, Sum
from django.utils import timezone

from apps.accounts.models import User
from apps.auditlog.models import AuditEvent
from apps.auditlog.services import record_event
from ..models import MilkReceipt, RouteTrip, WeighbridgeRecord, WeighbridgeRevision


LAB_ROLES = {User.Role.ADMIN, User.Role.SUPERVISOR, User.Role.LABORATORY}
MASTER_ROLES = {User.Role.ADMIN, User.Role.SUPERVISOR}
Q2 = Decimal("0.01")
Q4 = Decimal("0.0001")
Q8 = Decimal("0.00000001")


def _allowed(user, roles):
    from apps.accounts.module_access import EDIT, explicit_level
    return user.is_superuser or user.role in roles or explicit_level(user, "weighbridge", EDIT)


@transaction.atomic
def save_weighbridge_draft(*, trip, values, user, request=None):
    if not _allowed(user, LAB_ROLES):
        raise PermissionDenied("No tiene permiso para registrar la báscula.")
    trip = type(trip).objects.select_for_update().get(pk=trip.pk)
    if trip.ended_at is None:
        raise ValidationError("El recorrido debe estar cerrado antes de registrar la báscula.")
    record = WeighbridgeRecord.objects.select_for_update().filter(trip=trip).first()
    if record and record.status == WeighbridgeRecord.Status.VALIDATED:
        reason = (values.get("correction_reason") or "").strip()
        if len(reason) < 8:
            raise ValidationError("Indique un motivo de corrección de al menos ocho caracteres.")
        record.status = WeighbridgeRecord.Status.DRAFT
    if values.get("measured_liters") is None:
        raise ValidationError("Ingrese los litros registrados en báscula.")
    created = record is None
    record = record or WeighbridgeRecord(
        trip=trip, created_by=user, updated_by=user, weighed_at=timezone.now(),
    )
    for field, value in values.items():
        setattr(record, field, value)
    record.updated_by = user
    record.full_clean()
    record.save()
    record_event(actor=user, action=AuditEvent.Action.CREATE if created else AuditEvent.Action.UPDATE, instance=record,
                 changes={"status": record.status, "measured_liters": str(record.measured_liters)}, request=request)
    return validate_weighbridge(record=record, user=user, request=request)


@transaction.atomic
def validate_weighbridge(*, record, user, request=None):
    if not _allowed(user, LAB_ROLES):
        raise PermissionDenied("No tiene permiso para validar la báscula.")
    trip = RouteTrip.objects.select_for_update().select_related("product").get(pk=record.trip_id)
    locked = WeighbridgeRecord.objects.select_for_update(of=("self",)).select_related("trip", "trip__product").get(pk=record.pk)
    if locked.status == WeighbridgeRecord.Status.VALIDATED:
        return locked
    if locked.trip.ended_at is None:
        raise ValidationError("El recorrido debe estar cerrado.")
    if locked.measured_liters is None:
        raise ValidationError("Ingrese los litros reales medidos en báscula antes de aprobar.")
    family = trip.product.family
    if family not in {"MILK", "WHEY"}:
        raise ValidationError("El producto del recorrido no permite registrar un pesaje.")
    receipts = MilkReceipt.objects.filter(
        trip=locked.trip, status=MilkReceipt.Status.CONFIRMED, product__family=family,
    )
    list(receipts.select_for_update().values_list("pk", flat=True))
    duplicates = receipts.values("producer_id", "product_id").annotate(total=Count("id")).filter(total__gt=1)
    if family == "MILK" and duplicates.exists():
        raise ValidationError("Primero revise las alertas de recibidos repetidos de este recorrido.")
    collected = receipts.aggregate(total=Sum("liters"))["total"] or Decimal("0")
    actual = locked.measured_liters
    variance = (actual - collected).quantize(Q2, rounding=ROUND_HALF_UP)
    variance_percent = (
        ((variance / collected) * Decimal("100")).quantize(Q4, rounding=ROUND_HALF_UP)
        if collected else (Decimal("100.0000") if actual else Decimal("0.0000"))
    )
    threshold = collected * locked.tolerance_percent / Decimal("100")
    result = WeighbridgeRecord.Result.LOSS if variance < -threshold else WeighbridgeRecord.Result.GAIN if variance > threshold else WeighbridgeRecord.Result.BALANCED
    now = timezone.now()
    locked.collected_liters = collected
    locked.actual_liters = actual
    locked.variance_liters = variance
    locked.variance_percent = variance_percent
    locked.allocation_factor = (
        (actual / collected).quantize(Q8, rounding=ROUND_HALF_UP)
        if collected else Decimal("1.00000000")
    )
    locked.result = result
    locked.status = WeighbridgeRecord.Status.VALIDATED
    locked.validated_by = user
    locked.validated_at = now
    locked.updated_by = user
    locked.full_clean()
    locked.save()
    revision_number = (locked.revisions.select_for_update().aggregate(last=Max("revision_number"))["last"] or 0) + 1
    WeighbridgeRevision.objects.create(
        record=locked, revision_number=revision_number,
        density_kg_l=locked.density_kg_l,
        tolerance_percent=locked.tolerance_percent, collected_liters=collected,
        actual_liters=actual, variance_liters=variance, variance_percent=variance_percent,
        result=result, scale_ticket=locked.scale_ticket, laboratory_notes=locked.laboratory_notes,
        correction_reason=locked.correction_reason, validated_by=user, validated_at=now,
    )
    record_event(actor=user, action=AuditEvent.Action.UPDATE, instance=locked, changes={"status": locked.status, "actual_liters": str(actual), "variance_liters": str(variance), "result": result, "revision": revision_number}, request=request)
    locked.correction_reason = ""
    locked.save(update_fields=["correction_reason", "updated_at"])
    return locked


@transaction.atomic
def reopen_weighbridge(*, record, user, reason, request=None):
    if not _allowed(user, MASTER_ROLES):
        raise PermissionDenied("Solo administración o supervisión puede habilitar una corrección.")
    if len(reason.strip()) < 8:
        raise ValidationError("Indique un motivo de al menos ocho caracteres.")
    locked = WeighbridgeRecord.objects.select_for_update().get(pk=record.pk)
    if locked.status != WeighbridgeRecord.Status.VALIDATED:
        raise ValidationError("El registro ya está habilitado para edición.")
    locked.status = WeighbridgeRecord.Status.DRAFT
    locked.correction_reason = reason.strip()
    locked.updated_by = user
    locked.save(update_fields=["status", "correction_reason", "updated_by", "updated_at"])
    record_event(actor=user, action=AuditEvent.Action.UPDATE, instance=locked, changes={"status": locked.status, "correction_reason": locked.correction_reason}, request=request)
    return locked
