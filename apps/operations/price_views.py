from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_safe, require_http_methods

from apps.accounts.module_access import EDIT, access_for
from apps.auditlog.models import AuditEvent
from .business_views import require
from .forms import ImportWorkbookForm
from .models import CollectionProduct, ProducerProduct
from .services.bulk import read_rows
from .services.price_catalog import active_prices, export_prices, load_applied_prices, prices_as_of, update_prices


class PriceEditForm(forms.Form):
    previous = forms.DecimalField(required=False, min_value=0, max_digits=14, decimal_places=2, widget=forms.HiddenInput)
    new_price = forms.DecimalField(label="Nuevo precio base (COP/L)", min_value=0, max_digits=14, decimal_places=2)
    reason = forms.CharField(label="Motivo del cambio", min_length=8, max_length=500)


class PriceImportForm(ImportWorkbookForm):
    reason = forms.CharField(label="Motivo del cambio", min_length=8, max_length=500)


@login_required
@require_safe
def current_prices(request):
    require(request, "statements")
    now = timezone.now()
    query = request.GET.get("q", "").strip()
    product = request.GET.get("product", "")
    prices = active_prices().order_by("producer__name", "product__name", "pk")
    if query:
        prices = prices.filter(Q(producer__name__icontains=query) | Q(producer__document_number__icontains=query)
                               | Q(producer__farm_name__icontains=query))
    if product:
        prices = prices.filter(product__code=product)
    prices = prices_as_of(prices, now)
    if request.GET.get("export") == "xlsx":
        return export_prices(prices)

    page = Paginator(prices, 30).get_page(request.GET.get("page"))
    return render(request, "operations/current_prices.html", {
        "day": timezone.localtime(now).date(), "prices": load_applied_prices(page.object_list), "page_obj": page,
        "products": CollectionProduct.objects.filter(active=True), "selected_product": product, "query": query,
        "may_edit": access_for(request.user).allows("statements", EDIT),
    })


def save_changes(request, rows, reason, source):
    batch, count = update_prices(rows, actor=request.user, reason=reason, source=source, request=request)
    if batch is None:
        messages.info(request, "El envío no contiene precios nuevos para aplicar.")
        return redirect("operations:current_prices")
    messages.success(request, f"Precios actualizados: {count}.")
    return redirect("operations:price_batch", batch=batch)


@login_required
@require_http_methods(["GET", "POST"])
def edit_price(request, pk):
    require(request, "statements", EDIT)
    price = load_applied_prices([get_object_or_404(prices_as_of(active_prices(), timezone.now()), pk=pk)])[0]
    form = PriceEditForm(request.POST if request.method == "POST" else None,
                         initial={"previous": price.unit_price, "new_price": price.unit_price})
    if request.method == "POST" and form.is_valid():
        try:
            data = form.cleaned_data
            return save_changes(request, [(None, {"producer": price.producer_id, "product": price.product.code,
                                                 "previous": data["previous"], "new": data["new_price"]})],
                                data["reason"], "Individual")
        except ValidationError as exc:
            form.add_error(None, exc)

    return render(request, "operations/price_update.html", {"price": price, "form": form})


@login_required
@require_http_methods(["GET", "POST"])
def import_prices(request):
    require(request, "statements", EDIT)
    form = PriceImportForm(request.POST if request.method == "POST" else None, request.FILES)
    errors = []
    if request.method == "POST" and form.is_valid():
        try:
            rows, errors = read_rows(form.cleaned_data["file"], "prices")
            if not errors:
                return save_changes(request, rows, form.cleaned_data["reason"], "Excel")
        except ValidationError as exc:
            errors = exc.messages
        except ValueError as exc:
            errors = [str(exc)]
    return render(request, "operations/price_update.html", {"form": form, "errors": errors[:50]})


@login_required
@require_safe
def price_changes(request, batch=None):
    require(request, "statements")
    events = AuditEvent.objects.filter(entity_type=ProducerProduct._meta.label, changes__has_key="price_batch")
    if batch:
        events = events.filter(changes__price_batch=str(batch))
    page = Paginator(events.select_related("actor").order_by("-created_at", "-pk"), 50).get_page(request.GET.get("page"))
    return render(request, "operations/price_changes.html", {"page_obj": page, "batch": batch})
