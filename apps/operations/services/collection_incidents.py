from datetime import timedelta

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from apps.auditlog.models import AuditEvent
from apps.auditlog.services import record_event
from ..models import MilkReceipt, PricePeriod, ProducerCollectionIncident, ProducerRequest, RouteTrip, WeighbridgeRecord
from .documents import receipt_route, save_validated_receipt, trip_producers
from .notifications import enqueue_notification
from .pricing import terms_at
from .trips import trip_day_cutoff


class CollectionConflict(Exception):
    def __init__(self, message, code="EXTERNAL_ID_CONFLICT"):
        super().__init__(message)
        self.code = code


def match_incident(item, user, data):
    incident = getattr(item, "collection_incident", None)
    if item.requested_by_id != user.pk or incident is None or any(getattr(incident, key) != value for key, value in data.items()):
        raise CollectionConflict("El identificador ya corresponde a otra captura o solicitud.")


@transaction.atomic
def submit_collection_incident(*, external_id, user, request, **data):
    item = ProducerRequest.objects.filter(external_id=external_id).first()
    if item:
        match_incident(item, user, data)
        return item, False
    if MilkReceipt.objects.filter(external_id=external_id).exists():
        raise CollectionConflict("El identificador ya corresponde a un recibido.")

    producer, product = (data[key] for key in ("producer", "product"))
    trip = RouteTrip.objects.select_for_update().get(pk=data["trip"].pk)
    data["trip"] = trip
    if trip.driver_id != user.pk:
        raise ValidationError({"trip": "Seleccione un recorrido propio."})
    if not producer.active:
        raise ValidationError({"producer": "Seleccione un productor activo."})
    if not product.active or product.family not in {"MILK", "WHEY"}:
        raise ValidationError({"product": "Seleccione un producto activo de leche o suero."})
    captured_at = data["collected_at"]
    cutoff = trip.ended_at or trip_day_cutoff(trip)
    if not trip.started_at <= captured_at <= min(cutoff, timezone.now() + timedelta(minutes=5)):
        raise ValidationError({"collected_at": "La fecha de captura debe estar dentro del recorrido y no puede estar en el futuro."})
    vehicle, _, _ = trip.vehicle_assignment_at(captured_at)
    if data.get("vehicle") and data["vehicle"].pk != vehicle.pk:
        raise ValidationError({"vehicle": "La placa no coincide con el vehículo del recorrido a la hora de la captura."})
    data["vehicle"] = vehicle
    planned_family = trip.schedule.collection_type if trip.schedule_id else trip.product.family
    assigned_to_trip = trip_producers(trip).filter(pk=producer.pk).exists()
    if product.family == planned_family and assigned_to_trip:
        raise CollectionConflict("El productor está asignado a este recorrido. Registre el recibido por la vía habitual.",
                                 code="PRODUCER_ASSIGNED")

    fields = ("name", "fiscal_category", "document_type", "document_number", "farm_name", "phone", "municipality", "village")
    item, created = ProducerRequest.objects.get_or_create(external_id=external_id, defaults={
        **{field: getattr(producer, field) for field in fields}, "requested_by": user, "requested_products": [product.code],
    })
    if not created:
        match_incident(item, user, data)
        return item, False

    ProducerCollectionIncident.objects.create(
        request=item, producer_route_id=producer.assigned_route_id,
        producer_outside_schedule=not assigned_to_trip, **data,
    )
    record_event(actor=user, action=AuditEvent.Action.CREATE, instance=item, changes={
        "kind": "OUTSIDE_ROUTE", "producer": str(producer.pk), "trip": str(trip.pk), "liters": str(data["liters"]),
    }, request=request)
    enqueue_notification(key=f"producer-request:{item.external_id}", subject="UBALAC · Recolección fuera de programación",
                         body=f"Solicitud {item.pk}. Revise la captura en la bandeja de solicitudes de productores.",
                         recipients=settings.OPERATIONS_NOTIFICATION_EMAILS or settings.ACCOUNTING_NOTIFICATION_EMAILS)
    return item, True


@transaction.atomic
def approve_collection_incident(incident, *, reviewer, request):
    incident = ProducerCollectionIncident.objects.select_for_update().get(pk=incident.pk)
    if incident.receipt_id:
        return incident.receipt
    trip = RouteTrip.objects.select_for_update(of=("self",)).select_related("route", "schedule", "vehicle").get(pk=incident.trip_id)
    if not trip.started_at <= incident.collected_at <= (trip.ended_at or trip_day_cutoff(trip)):
        raise ValidationError("La hora de la captura quedó fuera del recorrido.")
    if not incident.product.active:
        raise ValidationError("El producto de la captura está inactivo.")
    day = timezone.localtime(incident.collected_at).date()
    periods = PricePeriod.objects.select_for_update().filter(start__lte=day, end__gte=day).order_by("pk")
    if any(period.closed_at for period in periods):
        raise ValidationError("El período financiero de esta recolección ya está cerrado.")
    scale = WeighbridgeRecord.objects.select_for_update().filter(trip=trip).first()
    if scale and scale.status == WeighbridgeRecord.Status.VALIDATED:
        raise ValidationError("La báscula del recorrido ya está validada. Habilite una corrección antes de aprobar.")

    producer, product = incident.producer, incident.product
    unit_price, adjustments = terms_at(producer, product, incident.collected_at)
    receipt = save_validated_receipt(
        user=incident.request.requested_by, request=request, audit_actor=reviewer, external_id=incident.request.external_id,
        producer=producer, product=product, trip=trip, vehicle=incident.vehicle, route=receipt_route(trip, producer.pk),
        collected_at=incident.collected_at, liters=incident.liters, observations=incident.observations,
        support_type=incident.support_type, payment_method=incident.payment_method, support_number=incident.support_number,
        collection_shift=trip.schedule.shift if trip.schedule_id else "", unit_price=unit_price, adjustments=adjustments,
        source=MilkReceipt.Source.MOBILE,
    )
    incident.receipt = receipt
    incident.save(update_fields=["receipt", "updated_at"])
    return receipt
