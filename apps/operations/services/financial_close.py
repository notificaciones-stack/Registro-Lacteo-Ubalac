from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count
from django.utils import timezone
from openpyxl import Workbook

from apps.auditlog.models import AuditEvent
from apps.auditlog.services import record_event
from ..models import FinancialClose, MilkReceipt, PeriodPrice, PricePeriod
from .bulk import make_sheet, workbook_response


def adjustments_for(producer):
    parameters = getattr(producer, "active_price_adjustments", None)
    if parameters is None:
        parameters = producer.deductions.filter(active=True).order_by("pk")
    return [{"id": str(p.pk), "name": p.name, "kind": p.kind, "rate": str(p.rate)}
            for p in parameters]


def current_price(producer_id, product_id, stamp):
    return period_prices_on(timezone.localtime(stamp).date()).filter(producer_id=producer_id, product_id=product_id).first()


def period_prices_on(day):
    return PeriodPrice.objects.filter(start__lte=day, end__gte=day).order_by("-exceptional", "-created_at", "-pk")


@transaction.atomic
def freeze_period(period, actor, request=None):
    from .pricing import receipt_amounts
    period = PricePeriod.objects.select_for_update().get(pk=period.pk)
    if period.closed_at:
        return period.financial_close
    if period.end >= timezone.localdate():
        raise ValidationError("Solo se cierran periodos que ya terminaron.")
    receipts = MilkReceipt.objects.filter(collected_at__date__range=(period.start, period.end), status=MilkReceipt.Status.CONFIRMED)
    if receipts.exclude(sync_status=MilkReceipt.SyncStatus.SYNCED).exists():
        raise ValidationError("Hay recibidos sin sincronización confirmada.")
    if not receipts.exists():
        raise ValidationError("No hay recibidos confirmados para el periodo.")
    if receipts.filter(trip__isnull=False, product__family="MILK").order_by().values("trip", "producer", "product").annotate(n=Count("pk")).filter(n__gt=1).exists():
        raise ValidationError("Hay recibidos duplicados de leche. Resuelva las alertas antes de cerrar.")
    rows, totals = [], dict.fromkeys(("liters", "gross", "deductions", "taxes", "net"), Decimal(0))
    for item in receipts.select_related("producer", "product", "trip__product", "trip__weighbridge_record", "route", "vehicle").order_by("collected_at", "pk"):
        scale = getattr(item.trip, "weighbridge_record", None)
        if scale and scale.status != "VALIDATED":
            raise ValidationError(f"Báscula pendiente para {item.internal_number}.")
        if scale and scale.status == "VALIDATED" and (
            scale.measured_liters is None or item.product.family == item.trip.product.family
        ):
            liters = item.liters * scale.allocation_factor
        else:
            liters = item.liters
        values = receipt_amounts(item, liters)
        if not values["priced"]:
            raise ValidationError(f"Falta precio vigente para {item.internal_number}.")
        for key, value in {"liters": liters, **{k: values[k] for k in totals if k != "liters"}}.items():
            totals[key] += value
        rows.append({"id": str(item.pk), "number": item.internal_number, "at": timezone.localtime(item.collected_at).isoformat(),
                     "producer": item.producer.name, "product": item.product.name, "route": str(item.route or ""), "plate": item.vehicle.plate,
                     "liters": str(liters), "price": str(values["unit_price"]), "terms_id": values["period_price_id"],
                     **{k: str(values[k]) for k in totals if k != "liters"},
                     "adjustments": [{**p, "amount": str(p["amount"])} for p in values["lines"]]})
    cutoff = timezone.now()
    result = FinancialClose.objects.create(period=period, created_by=actor, snapshot={"version": 1, "cutoff": cutoff.isoformat(),
         "name": period.name, "start": str(period.start), "end": str(period.end), "totals": {k: str(v) for k, v in totals.items()}, "rows": rows})
    period.closed_at = cutoff
    period.save(update_fields=["closed_at", "updated_at"])
    record_event(actor=actor, action=AuditEvent.Action.CREATE, instance=result, changes={"receipt_count": len(rows)}, request=request)
    return result


def export_close(record):
    snap = record.snapshot
    book = Workbook()
    book.remove(book.active)
    make_sheet(book, "Resumen", ["Periodo", "Desde", "Hasta", "Fecha de cierre", "Recibidos", "Litros", "Bruto", "Retenciones", "Impuestos", "Neto"],
               [[snap["name"], snap["start"], snap["end"], snap["cutoff"], len(snap["rows"]), *[Decimal(snap["totals"][k]) for k in ("liters", "gross", "deductions", "taxes", "net")]]])
    make_sheet(book, "Detalle", ["Recibido", "Fecha", "Productor", "Producto", "Ruta", "Placa", "Litros", "Precio", "Bruto", "Retenciones", "Impuestos", "Neto", "ID de vigencia"],
               ([r[k] for k in ("number", "at", "producer", "product", "route", "plate")] + [Decimal(r[k]) for k in ("liters", "price", "gross", "deductions", "taxes", "net")] + [r["terms_id"]] for r in snap["rows"]))
    make_sheet(book, "Retenciones e impuestos", ["Recibido", "Concepto", "Tipo", "Tasa %", "Base", "Monto"],
               ([r["number"], p["name"], p["kind"], Decimal(p["rate"]), Decimal(r["gross"]), Decimal(p["amount"])] for r in snap["rows"] for p in r["adjustments"]))
    return workbook_response(book, f"cierre-{snap['start']}-{snap['end']}.xlsx")
