from uuid import uuid4

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import OuterRef, Prefetch, Subquery
from django.utils import timezone
from openpyxl import Workbook

from apps.auditlog.models import AuditEvent
from apps.auditlog.services import client_ip
from ..models import FiscalParameter, PeriodPrice, Producer, ProducerProduct, PurchaseTerms
from .bulk import HEADERS, PRICE_SHEET, make_sheet, workbook_response
from .financial_close import adjustments_for, period_prices_on


def active_prices():
    return ProducerProduct.objects.filter(producer__active=True, product__active=True).select_related("producer", "product")


def prices_as_of(prices, stamp):
    day = timezone.localtime(stamp).date()
    overrides = period_prices_on(day).filter(producer_id=OuterRef("producer_id"), product_id=OuterRef("product_id"))
    terms = PurchaseTerms.objects.filter(producer_id=OuterRef("producer_id"), product_id=OuterRef("product_id"), effective_from__lte=stamp)
    return prices.annotate(override_id=Subquery(overrides.values("pk")[:1]), terms_id=Subquery(terms.values("pk")[:1]))


def load_applied_prices(prices):
    rows = list(prices)
    overrides = PeriodPrice.objects.in_bulk({row.override_id for row in rows if row.override_id})
    terms = PurchaseTerms.objects.in_bulk({row.terms_id for row in rows if row.terms_id and not row.override_id})
    for row in rows:
        row.override = overrides.get(row.override_id)
        if row.override:
            row.applied_price = row.override.price
            row.applied_adjustments = row.override.adjustments
        else:
            snapshot = terms.get(row.terms_id)
            row.applied_price = snapshot.unit_price if snapshot else None
            row.applied_adjustments = snapshot.adjustments if snapshot else []
    return rows


def export_prices(prices):
    book = Workbook()
    book.remove(book.active)
    make_sheet(book, PRICE_SHEET, HEADERS["prices"], (
        [str(row.producer_id), row.product.code, row.unit_price, None, row.producer.name,
         row.producer.document_number, row.product.name, row.applied_price, row.override.end if row.override else None,
         "; ".join(f"{item['name']} ({item['rate']} %)" for item in row.applied_adjustments)]
        for row in load_applied_prices(prices)
    ))
    return workbook_response(book, "ubalac_precios_vigentes")


@transaction.atomic
def update_prices(rows, *, actor, reason, source, request):
    if not rows:
        return None, 0

    producer_ids = {row["producer"] for _, row in rows}
    product_codes = {row["product"] for _, row in rows}
    # Lock producers in a consistent order before locking their product prices.
    producers = Producer.objects.filter(pk__in=producer_ids).order_by("pk").select_for_update()
    list(producers.values_list("pk", flat=True))
    prices = active_prices().filter(producer_id__in=producer_ids, product__code__in=product_codes)
    prices = prices.select_for_update(of=("self",)).prefetch_related(
        Prefetch("producer__deductions", queryset=FiscalParameter.objects.filter(active=True).order_by("pk"),
                 to_attr="active_price_adjustments"),
    )
    by_key = {(row.producer_id, row.product.code): row for row in prices}

    errors, modified = [], []
    for number, value in rows:
        price = by_key.get((value["producer"], value["product"]))
        label = f"Fila {number}: " if number is not None else ""
        if price is None:
            errors.append(f"{label}el proveedor o producto está inactivo, no existe o el producto no está habilitado para el proveedor.")
        elif price.unit_price != value["new"]:
            if price.unit_price != value["previous"]:
                errors.append(f"{label}el precio base de {price.producer.name} · {price.product.name} cambió. Consulte el precio actual y vuelva a intentarlo.")
            else:
                modified.append((price, value["new"]))
    if errors:
        raise ValidationError(errors[:50])
    if not modified:
        return None, 0

    batch = str(uuid4())
    now = timezone.now()
    terms, audit = [], []
    for price, new_price in modified:
        audit.append(AuditEvent(
            actor=actor, action=AuditEvent.Action.UPDATE, entity_type=price._meta.label, entity_id=str(price.pk),
            ip_address=client_ip(request), request_id=getattr(request, "request_id", ""),
            changes={"price_batch": batch, "source": source, "reason": reason,
                     "producer": price.producer.name, "product": price.product.name,
                     "previous": str(price.unit_price) if price.unit_price is not None else None, "new": str(new_price)},
        ))
        price.unit_price = new_price
        price.updated_at = now
        terms.append(PurchaseTerms(producer_id=price.producer_id, product_id=price.product_id,
                                   effective_from=now, unit_price=new_price, adjustments=adjustments_for(price.producer)))

    ProducerProduct.objects.bulk_update([price for price, _ in modified], ["unit_price", "updated_at"], batch_size=500)
    PurchaseTerms.objects.bulk_create(terms, batch_size=500)
    AuditEvent.objects.bulk_create(audit, batch_size=500)
    return batch, len(modified)
