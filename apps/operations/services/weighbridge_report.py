from decimal import Decimal

from django.db.models import Sum
from django.utils import timezone
from openpyxl import Workbook

from ..models import MilkReceipt
from .bulk import make_sheet, workbook_response


def export_daily_weighbridge(day, trips):
    trips = list(trips)
    receipts = (
        MilkReceipt.objects.filter(
            trip_id__in=[trip.pk for trip in trips],
            status=MilkReceipt.Status.CONFIRMED,
        )
        .values("trip_id", "product__family")
        .annotate(liters=Sum("liters"))
    )
    collected_by_trip_family = {
        (row["trip_id"], row["product__family"]): row["liters"] or Decimal("0")
        for row in receipts
    }

    def rows():
        for trip in trips:
            family = trip.product.family
            collected = collected_by_trip_family.get((trip.pk, family), Decimal("0"))
            record = getattr(trip, "weighbridge_record", None)
            actual = None
            if record:
                actual = record.actual_liters if record.actual_liters is not None else record.measured_liters
            difference = actual - collected if actual is not None else None
            yield [
                timezone.localtime(trip.ended_at).strftime("%Y-%m-%d %H:%M"),
                trip.route.name,
                trip.vehicle.plate,
                trip.driver.get_full_name() or trip.driver.username,
                trip.product.name,
                collected,
                actual,
                difference,
                record.tolerance_percent if record else None,
                record.get_status_display() if record else "Sin registrar",
                record.get_result_display() if record and record.result else "",
                record.validated_by.get_full_name() or record.validated_by.username
                if record and record.validated_by_id else "",
                timezone.localtime(record.validated_at).strftime("%Y-%m-%d %H:%M")
                if record and record.validated_at else "",
                record.laboratory_notes if record else "",
            ]

    book = Workbook()
    book.remove(book.active)
    make_sheet(
        book,
        "Báscula diaria",
        [
            "Cierre", "Ruta", "Vehículo", "Conductor", "Producto",
            "Litros registrados por conductor", "Litros reales en báscula",
            "Diferencia L", "Tolerancia %", "Estado", "Resultado",
            "Aprobado por", "Fecha de aprobación", "Observaciones",
        ],
        rows(),
    )
    return workbook_response(book, f"bascula-{day.isoformat()}")
