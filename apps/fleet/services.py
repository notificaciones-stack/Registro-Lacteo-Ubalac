import base64
import binascii
import io
from datetime import timedelta
from decimal import Decimal
from PIL import Image, ImageOps, UnidentifiedImageError
from django.core.exceptions import ValidationError, PermissionDenied
from django.db import transaction
from django.utils import timezone
from apps.operations.models import RouteTrip
from apps.operations.services.notifications import enqueue_notification
from apps.auditlog.services import record_event
from apps.auditlog.models import AuditEvent
from .models import FatigueSurvey, FuelEntry

STAFF = {'ADMIN', 'SUPERVISOR', 'ACCOUNTING', 'LABORATORY'}
WRITERS = {'ADMIN', 'SUPERVISOR', 'DRIVER', 'COLLECTOR'}


def visible_trips(user):
    qs = RouteTrip.objects.select_related('driver', 'vehicle', 'route')
    return qs if user.is_superuser or user.role in STAFF | {'SST'} else qs.filter(driver=user)


def cycle_for(trip):
    return trip.reopened_at.isoformat() if trip.reopened_at else ''


def normalize_photo(value):
    try:
        if hasattr(value, 'read'):
            raw = value.read(4 * 1024 * 1024 + 1)
        else:
            if not isinstance(value, str) or len(value) > 5600000:
                raise ValueError()
            raw = base64.b64decode(value, validate=True)
        if len(raw) > 4 * 1024 * 1024:
            raise ValueError()
        with Image.open(io.BytesIO(raw)) as im:
            if im.format not in ('JPEG', 'PNG', 'WEBP') or im.width * im.height > 24000000:
                raise ValueError()
            im.load()
            im = ImageOps.exif_transpose(im).convert('RGB')
            im.thumbnail((1600, 1600))
            output = io.BytesIO()
            im.save(output, 'JPEG', quality=82)
            return output.getvalue()
    except (ValueError, binascii.Error, UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise ValidationError('Adjunte una foto JPEG, PNG o WebP válida de máximo 4 MB y 24 megapíxeles.') from exc


@transaction.atomic
def save_record(model, data, user, request=None):
    data = dict(data)
    trip = visible_trips(user).select_for_update().get(pk=data['trip'].pk)
    from apps.accounts.module_access import EDIT, explicit_level
    module = "fatigue" if model is FatigueSurvey else "fuel"
    if not (user.is_superuser or user.role in WRITERS or explicit_level(user, module, EDIT)):
        raise PermissionDenied()
    # Serialize retries on the trip: an interrupted upload must not duplicate expenses.
    existing = model.objects.filter(external_id=data['external_id']).first()
    if existing:
        if existing.trip_id != trip.pk:
            raise ValidationError('Identificador ya utilizado en otro recorrido.')
        return existing
    reported_vehicle = data.pop('vehicle', None)
    if model is FatigueSurvey:
        from django.utils.dateparse import parse_datetime
        expected = data.pop('expected_cycle', cycle_for(trip))
        if expected and expected != cycle_for(trip):
            stamp = parse_datetime(expected)
            if not stamp or timezone.is_naive(stamp) or not trip.reopened_at or not trip.started_at <= stamp <= trip.reopened_at:
                raise ValidationError('Revisión de recorrido inválida. Sincronice antes de continuar.')
        # Retain late offline surveys in their original cycle, never use them to close a reopened cycle.
        data['cycle'] = expected
        existing = model.objects.filter(trip=trip, cycle=data['cycle']).first()
        if existing:
            return existing
        if not data.get('commitment') or not 0 <= data['sleep_hours'] <= 24:
            raise ValidationError('Confirme el compromiso y registre entre 0 y 24 horas de descanso.')
        recorded_at = data.pop('recorded_at', None)
        limit = timezone.now() + timedelta(minutes=5)
        if recorded_at and not trip.started_at <= recorded_at <= min(limit, trip.ended_at or limit):
            raise ValidationError('La fecha de la encuesta debe pertenecer al recorrido.')
        vehicle = trip.vehicle_assignment_at(recorded_at)[0] if recorded_at else trip.vehicle
    else:
        now = timezone.now()
        if data['fueled_at'] > now or data['fueled_at'] < trip.started_at or (trip.ended_at and data['fueled_at'] > trip.ended_at):
            raise ValidationError('El tanqueo debe pertenecer al intervalo del recorrido y no estar en el futuro.')
        vehicle, inspection, tracks_odometer = trip.vehicle_assignment_at(data['fueled_at'])
        if not tracks_odometer:
            data["odometer_km"] = None
        if tracks_odometer and data.get("odometer_km") is None:
            raise ValidationError("La placa requiere el kilometraje del tanqueo.")
        reading = data.get("odometer_km")
        readings = FuelEntry.objects.filter(vehicle=vehicle, odometer_km__isnull=False).defer('fuel_photo', 'invoice_photo')
        previous = readings.filter(fueled_at__lte=data['fueled_at']).order_by('-fueled_at').first()
        following = readings.filter(fueled_at__gt=data['fueled_at']).order_by('fueled_at').first()
        if reading is not None and ((previous and previous.odometer_km > reading) or (following and following.odometer_km < reading)):
            raise ValidationError('El kilometraje no concuerda con los tanqueos del vehículo.')
        if reading is not None and inspection and inspection.odometer_km is not None and reading < inspection.odometer_km:
            raise ValidationError('El kilometraje es menor al registrado en la inspección inicial.')
        data['fuel_photo'] = normalize_photo(data['fuel_photo'])
        data['invoice_photo'] = normalize_photo(data['invoice_photo'])
    if reported_vehicle and reported_vehicle.pk != vehicle.pk:
        raise ValidationError('La placa debe coincidir con el vehículo del recorrido a la hora del registro.')
    item = model(vehicle=vehicle, **data)
    item.full_clean()
    item.save()
    record_event(actor=user, action=AuditEvent.Action.CREATE, instance=item, request=request)
    if model is FatigueSurvey and item.has_risk:
        enqueue_notification(key=f'fatigue:{item.pk}', subject='UBALAC · Alerta de fatiga al cierre de turno', body=f'Conductor: {trip.driver}\nPlaca: {item.vehicle}\nRuta: {trip.route}\nObservaciones: {item.observations}\nRevisar antes de autorizar nueva conducción.')
    return item


def efficiency(entry):
    """Full-to-full interval; include intermediate partial fills, regardless of report filters."""
    if not entry.full_tank or entry.odometer_km is None:
        return None
    previous = FuelEntry.objects.filter(vehicle_id=entry.vehicle_id, full_tank=True, odometer_km__isnull=False, fueled_at__lt=entry.fueled_at).defer('fuel_photo', 'invoice_photo').order_by('-fueled_at').first()
    if not previous or entry.odometer_km <= previous.odometer_km:
        return None
    fills = FuelEntry.objects.filter(vehicle_id=entry.vehicle_id, fueled_at__gt=previous.fueled_at, fueled_at__lte=entry.fueled_at)
    gallons = sum(fills.values_list('gallons', flat=True), Decimal(0))
    return round(Decimal(entry.odometer_km - previous.odometer_km) / gallons, 2) if gallons else None


@transaction.atomic
def request_reopen(*, trip, user, reason, request=None):
    from .models import ReopenRequest
    from apps.operations.services.trips import trip_day_cutoff
    trip = RouteTrip.objects.select_for_update().get(pk=trip.pk)
    if user.role not in {'DRIVER', 'COLLECTOR'} or trip.driver_id != user.pk:
        raise PermissionDenied('Solo puede solicitar la reapertura de su propio recorrido.')
    if not trip.ended_at:
        raise ValidationError('Sincronice primero el cierre del recorrido.')
    if timezone.localdate(trip.started_at) != timezone.localdate() or timezone.now() >= trip_day_cutoff(trip):
        raise ValidationError('Solo puede solicitar reapertura del día actual antes de las 23:59.')
    reason = reason.strip()
    if not 8 <= len(reason) <= 2000:
        raise ValidationError('Explique el motivo entre 8 y 2000 caracteres.')
    item, created = ReopenRequest.objects.get_or_create(trip=trip, closed_at=trip.ended_at, defaults={'reason': reason})
    if created:
        record_event(actor=user, action=AuditEvent.Action.CREATE, instance=item, request=request)
        enqueue_notification(key=f'reopen:{item.pk}', subject='UBALAC · Solicitud de reapertura', body=f'Conductor: {trip.driver}\nTurno: {trip.schedule.get_shift_display() if trip.schedule_id else "Sin turno"}\nRuta: {trip.route}\nRevisar solicitud {item.pk} en la plataforma.')
    return item


@transaction.atomic
def resolve_reopen(*, item, user, approve, reason, request=None):
    from .models import ReopenRequest
    from apps.operations.services.trips import reopen_trip
    from apps.accounts.module_access import EDIT, explicit_level
    if not (user.is_superuser or user.role in {'ADMIN', 'SUPERVISOR'} or (user.role not in {'DRIVER', 'COLLECTOR'} and explicit_level(user, 'reopen', EDIT))):
        raise PermissionDenied()
    if not 8 <= len(reason.strip()) <= 2000:
        raise ValidationError('Indique el motivo de la decisión entre 8 y 2000 caracteres.')
    trip = RouteTrip.objects.select_for_update().get(pk=item.trip_id)
    item = ReopenRequest.objects.select_for_update().get(pk=item.pk)
    if item.status != 'PENDING':
        raise ValidationError('La solicitud ya fue resuelta.')
    if approve:
        if trip.ended_at != item.closed_at:
            raise ValidationError('El recorrido cambió desde esta solicitud. Revise su estado actual.')
        reopen_trip(trip=trip, user=user, reason=reason, request=request)
    item.status = 'APPROVED' if approve else 'REJECTED'
    item.resolution = reason.strip()
    item.reviewed_by = user
    item.reviewed_at = timezone.now()
    item.save()
    record_event(actor=user, action=AuditEvent.Action.UPDATE, instance=item, changes={'status': item.status, 'reason': item.resolution}, request=request)
    return item
