from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from openpyxl import Workbook

from apps.accounts.module_access import EDIT, VIEW, access_for
from apps.auditlog.models import AuditEvent
from apps.auditlog.services import record_event
from .models import (CollectionProduct, FinancialClose, MilkReceipt, PeriodPrice, PricePeriod,
                     Producer, ProducerProduct, ProducerRequest, RouteTrip)
from .services.bulk import make_sheet, workbook_response
from .services.collection_incidents import approve_collection_incident
from .services.financial_close import freeze_period, export_close, adjustments_for
from .services.trips import register_arrival


def require(request, module, level=VIEW):
    if not access_for(request.user).allows(module, level):
        raise PermissionDenied()


class ResolveProducer(forms.Form):
    review_status = forms.ChoiceField(label="Decisión")
    producer = forms.ModelChoiceField(label="Vincular a un productor existente (opcional)", queryset=Producer.objects.filter(active=True), required=False)
    reason = forms.CharField(label="Motivo", min_length=8, max_length=1000, widget=forms.Textarea(attrs={"rows": 4}))

    def __init__(self, *args, collection=False, **kwargs):
        super().__init__(*args, **kwargs)
        decisions = ProducerRequest.Review.choices[1:]
        if collection:
            self.fields.pop("producer")
            decisions = [
                (ProducerRequest.Review.APPROVED, "Aprobar recolección"),
                (ProducerRequest.Review.REJECTED, "Anular captura"),
                (ProducerRequest.Review.NEEDS_INFO, "Dejar por completar"),
            ]
        self.fields["review_status"].choices = [("", "Seleccione una decisión"), *decisions]


class ProducerRequestFilters(forms.Form):
    q = forms.CharField(label="Buscar", required=False, max_length=160, widget=forms.TextInput(attrs={
        "type": "search", "autocomplete": "off",
    }))
    status = forms.ChoiceField(label="Estado", required=False, widget=forms.Select(attrs={"data-search-managed": ""}))
    date = forms.DateField(label="Fecha", required=False, input_formats=["%Y-%m-%d"],
                           widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}))
    product = forms.ModelChoiceField(label="Producto", queryset=CollectionProduct.objects.all(), required=False,
                                     empty_label="Todos los productos")

    def __init__(self, *args, collection=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.collection = collection
        states = ProducerRequest.Review.choices
        if collection:
            states = [(value, "Captura anulada" if value == ProducerRequest.Review.REJECTED else label)
                      for value, label in states]
            states.append((MilkReceipt.Status.VOIDED, "Recibido anulado"))
            placeholder = "Productor, conductor, ruta o placa"
            self.fields["date"].label = "Fecha de captura"
        else:
            placeholder = "Nombre, documento o finca"
            self.fields.pop("product")
        self.fields["q"].widget.attrs["placeholder"] = placeholder
        self.fields["status"].choices = [("", "Todos los estados"), *states]

    def apply(self, rows):
        if not self.is_valid():
            return rows.none()
        data = self.cleaned_data
        if data["status"] == MilkReceipt.Status.VOIDED:
            rows = rows.filter(collection_incident__receipt__status=MilkReceipt.Status.VOIDED)
        elif data["status"]:
            rows = rows.filter(review_status=data["status"])
            if self.collection and data["status"] == ProducerRequest.Review.APPROVED:
                rows = rows.exclude(collection_incident__receipt__status=MilkReceipt.Status.VOIDED)
        if data["date"]:
            lookup = "collection_incident__collected_at__date" if self.collection else "created_at__date"
            rows = rows.filter(**{lookup: data["date"]})
        if data.get("product"):
            rows = rows.filter(collection_incident__product=data["product"])
        for term in data["q"].split():
            match = Q(name__icontains=term) | Q(document_number__icontains=term) | Q(farm_name__icontains=term)
            if self.collection:
                match |= (Q(requested_by__first_name__icontains=term) | Q(requested_by__last_name__icontains=term)
                          | Q(requested_by__username__icontains=term) | Q(collection_incident__trip__route__name__icontains=term)
                          | Q(collection_incident__producer_route__name__icontains=term)
                          | Q(collection_incident__trip__vehicle__plate__icontains=term))
            rows = rows.filter(match)
        return rows


@login_required
def producer_requests(request, pk=None):
    require(request, "producer_requests")
    may_review = access_for(request.user).allows("producer_requests", EDIT) and request.user.role not in {"DRIVER", "COLLECTOR"}
    rows = ProducerRequest.objects.select_related(
        "requested_by", "resolved_producer", "reviewed_by", "collection_incident__trip__route",
        "collection_incident__trip__vehicle", "collection_incident__producer_route", "collection_incident__product",
        "collection_incident__receipt",
    ).order_by("-created_at", "-pk")
    if request.user.role in {"DRIVER", "COLLECTOR"} and not request.user.is_superuser:
        rows = rows.filter(requested_by=request.user)
    item = get_object_or_404(rows, pk=pk) if pk else None
    incident = getattr(item, "collection_incident", None)
    form = ResolveProducer(request.POST if request.method == "POST" else None, collection=bool(incident)) if item and may_review else None
    if request.method == "POST":
        if not form:
            raise PermissionDenied()
        if form.is_valid():
            try:
                with transaction.atomic():
                    item = ProducerRequest.objects.select_for_update().get(pk=item.pk)
                    if item.review_status in {ProducerRequest.Review.APPROVED, ProducerRequest.Review.REJECTED}:
                        raise ValidationError("La solicitud ya fue resuelta.")
                    decision = form.cleaned_data["review_status"]
                    target = None
                    receipt = None
                    if decision == ProducerRequest.Review.APPROVED:
                        if incident:
                            receipt = approve_collection_incident(item.collection_incident, reviewer=request.user, request=request)
                            target = receipt.producer
                        else:
                            target = form.cleaned_data["producer"]
                        if target is None:
                            fields = ("name", "fiscal_category", "document_type", "document_number", "farm_name", "phone", "municipality", "village", "notes")
                            target = Producer(**{name: getattr(item, name) for name in fields})
                            if not target.document_number and Producer.objects.filter(name__iexact=target.name, farm_name__iexact=target.farm_name).exists():
                                raise ValidationError("Hay un productor con el mismo nombre y finca. Revíselo y vincúlelo explícitamente.")
                            products = list(CollectionProduct.objects.filter(code__in=item.requested_products or ["leche"], active=True))
                            if not products or (item.requested_products and {p.code for p in products} != set(item.requested_products)):
                                raise ValidationError("La solicitud contiene productos que ya no están disponibles.")
                            target.full_clean()
                            target.save()
                            ProducerProduct.objects.bulk_create([ProducerProduct(producer=target, product=p) for p in products])
                    elif form.cleaned_data.get("producer"):
                        raise ValidationError("Solo se puede vincular un productor al aprobar.")
                    item.review_status = decision
                    item.review_reason = form.cleaned_data["reason"]
                    item.reviewed_by = request.user
                    item.reviewed_at = timezone.now()
                    item.resolved_producer = target
                    item.save()
                    record_event(actor=request.user, action=AuditEvent.Action.UPDATE, instance=item, changes={
                        "status": decision, "reason": item.review_reason, "producer": str(target.pk) if target else None,
                        "receipt": str(receipt.pk) if receipt else None,
                    }, request=request)
                return redirect("operations:producer_request_detail", pk=item.pk)
            except ValidationError as exc:
                form.add_error(None, exc.messages)
            except IntegrityError:
                text = ("Ya existe un recibido con este identificador. Revise la captura."
                        if incident else "Hay un documento que ya está registrado. Vincule al productor existente.")
                form.add_error(None, text)
    collection = bool(incident) if item else request.GET.get("kind") == "OUTSIDE_ROUTE"
    kind = "OUTSIDE_ROUTE" if collection else "NEW_PRODUCER"
    filters = ProducerRequestFilters(request.GET, collection=collection)
    page = None
    if item is None:
        rows = filters.apply(rows.filter(collection_incident__isnull=not collection))
        page = Paginator(rows, 30).get_page(request.GET.get("page"))
    return render(request, "operations/business_requests.html", {
        "page_obj": page, "item": item, "incident": incident, "form": form,
        "filters": filters, "selected_kind": kind, "collection": collection, "may_review": may_review,
    })


class PeriodForm(forms.ModelForm):
    class Meta:
        model = PricePeriod
        fields = ("name", "start", "end")
        widgets = {key: forms.DateInput(attrs={"type": "date"}) for key in ("start", "end")}
    def clean(self):
        data = super().clean()
        if data.get("start") and data.get("end") and data["end"] < data["start"]:
            raise ValidationError("Hasta debe ser igual o posterior a Desde.")
        return data


class PeriodPriceForm(forms.ModelForm):
    class Meta:
        model = PeriodPrice
        fields = ("producer", "product", "start", "end", "price", "exceptional", "reason")
        widgets = {key: forms.DateInput(attrs={"type": "date"}) for key in ("start", "end")}


@login_required
def finance_periods(request, pk=None):
    require(request, "statements")
    may_edit = access_for(request.user).allows("statements", EDIT)
    period = get_object_or_404(PricePeriod, pk=pk) if pk else None
    if period and request.GET.get("export") == "xlsx":
        return export_close(get_object_or_404(FinancialClose, period=period))
    form = (PeriodPriceForm(request.POST or None, initial={"start": period.start, "end": period.end}) if period else PeriodForm(request.POST or None)) if may_edit else None
    if request.method == "POST":
        require(request, "statements", EDIT)
        operation = request.POST.get("action")
        try:
            if operation == "close" and period:
                freeze_period(period, request.user, request)
                return redirect("operations:finance_period", pk=period.pk)
            if form.is_valid():
                with transaction.atomic():
                    from .services.planning import lock_schedule_days
                    from datetime import date
                    lock_schedule_days(date(1900, 1, 1))  # serialize period definitions
                    row = form.save(commit=False)
                    if period:
                        period = PricePeriod.objects.select_for_update().get(pk=period.pk)
                        if period.closed_at or not period.start <= row.start <= row.end <= period.end:
                            raise ValidationError("La vigencia debe pertenecer a un periodo abierto.")
                        overlap = PeriodPrice.objects.filter(period=period, producer=row.producer, product=row.product, exceptional=row.exceptional, start__lte=row.end, end__gte=row.start)
                        if overlap.exists():
                            raise ValidationError("Hay una vigencia superpuesta del mismo tipo para este productor y producto.")
                        if len(row.reason.strip()) < 8:
                            raise ValidationError("Explique el motivo con al menos ocho caracteres.")
                        row.period = period
                        row.created_by = request.user
                        row.adjustments = adjustments_for(row.producer)
                    elif PricePeriod.objects.filter(start__lte=row.end, end__gte=row.start).exists():
                        raise ValidationError("Ya existe un periodo que se cruza con estas fechas.")
                    row.save()
                    record_event(actor=request.user, action=AuditEvent.Action.CREATE, instance=row, changes={"reason": getattr(row, "reason", ""), "start": row.start.isoformat(), "end": row.end.isoformat()}, request=request)
                return redirect("operations:finance_period", pk=period.pk if period else row.pk)
        except ValidationError as exc:
            form.add_error(None, exc.messages)
    return render(request, "operations/business_finance.html", {"periods": PricePeriod.objects.all(), "period": period, "prices": PeriodPrice.objects.filter(period=period).select_related("producer", "product") if period else None, "form": form})


@login_required
def arrival(request, pk):
    require(request, "trips", EDIT)
    trip = get_object_or_404(RouteTrip.objects.select_related("vehicle", "schedule"), pk=pk)
    if request.user.role in {"DRIVER", "COLLECTOR"} and not request.user.is_superuser and trip.driver_id != request.user.pk:
        raise PermissionDenied()
    form = forms.Form(request.POST or None)
    form.fields["odometer_km"] = forms.IntegerField(label="Kilometraje de llegada", required=trip.uses_odometer, min_value=0, max_value=2147483647, widget=forms.NumberInput if trip.uses_odometer else forms.HiddenInput)
    if request.method == "POST" and form.is_valid():
        try:
            register_arrival(trip=trip, user=request.user, reading=form.cleaned_data["odometer_km"], request=request)
            messages.success(request, "Llegada registrada.")
            return redirect("operations:trip_list")
        except ValidationError as exc:
            form.add_error(None, exc.messages)
    return render(request, "operations/business_arrival.html", {"trip": trip, "form": form})


@login_required
def inspections_excel(request):
    require(request, "inspections")
    from .extended_views import InspectionListView
    view = InspectionListView()
    view.request = request
    qs = view.get_queryset().prefetch_related("trips__schedule", "trips__route")
    book = Workbook()
    book.remove(book.active)
    make_sheet(book, "Inspecciones", ["Fecha", "Placa", "Conductor", "Odómetro inicial", "Turnos y llegadas", "Apto", "Con novedad", "Frenos", "Llantas", "Luces", "Fluidos", "Higiene", "Documentos", "Equipo", "Observaciones", "Rutas vinculadas"],
               ([item.inspected_on, item.vehicle.plate, item.driver.get_full_name() or item.driver.username, item.odometer_km,
                 ", ".join(f"{t.schedule.get_shift_display() if t.schedule_id else 'Sin turno'}: {timezone.localtime(t.arrived_at):%H:%M} / {t.arrival_odometer_km if t.arrival_odometer_km is not None else 'No aplica'}" if t.arrived_at else (t.schedule.get_shift_display() if t.schedule_id else "Sin turno") for t in item.trips.all()), item.safe_to_operate, item.has_issues,
                 item.brakes, item.tires, item.lights, item.fluids, item.tank_hygiene, item.documents, item.safety_kit,
                 item.observations, ", ".join(dict.fromkeys(t.route.name for t in item.trips.all()))] for item in qs.iterator(chunk_size=200)))
    return workbook_response(book, "inspecciones-ubalac")
