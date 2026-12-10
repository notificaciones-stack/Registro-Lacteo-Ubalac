from __future__ import annotations

from decimal import Decimal
import json

from django import forms
from django.contrib.auth.password_validation import CommonPasswordValidator, MinimumLengthValidator, NumericPasswordValidator, UserAttributeSimilarityValidator, validate_password
from django.db import models
from django.utils import timezone
from django.utils.functional import cached_property

from apps.accounts.models import User
from .models import CollectionProduct, FiscalParameter, ProducerProduct, DriverProfile, MilkReceipt, Producer, Route, RouteTrip, RouteSchedule, Vehicle, VehicleInspection, WeighbridgeRecord
from .assignments import assigned_routes, assigned_vehicles, producer_route_ids


class StyledModelForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            css_class = "form-check-input" if isinstance(field.widget, forms.CheckboxInput) else "form-control"
            if isinstance(field.widget, forms.CheckboxSelectMultiple):
                css_class = "assignment-checkboxes"
            elif isinstance(field.widget, forms.Select):
                css_class = "form-select"
            field.widget.attrs.setdefault("class", css_class)


class ProducerForm(StyledModelForm):
    class Media:
        js = ("js/producer-form.js", "js/assignment-defaults.js")

    products = forms.ModelMultipleChoiceField(label="Productos que entrega", queryset=CollectionProduct.objects.filter(active=True), widget=forms.CheckboxSelectMultiple)
    deductions = forms.ModelMultipleChoiceField(label="Retenciones e impuestos", queryset=FiscalParameter.objects.all(), required=False, widget=forms.CheckboxSelectMultiple)
    additional_routes = forms.ModelMultipleChoiceField(
        label="Rutas adicionales",
        queryset=Route.objects.filter(active=True),
        required=False,
        widget=forms.CheckboxSelectMultiple,
        help_text="La ruta principal se selecciona arriba; agregue aquí las demás rutas del proveedor.",
    )

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        from .assignment_defaults import assignment_catalog
        self.fields["assigned_driver"].queryset = User.objects.filter(is_active=True, role__in=[User.Role.DRIVER, User.Role.COLLECTOR])
        self.fields["assigned_route"].queryset = Route.objects.filter(active=True)
        if self.instance.pk and not self.instance._state.adding:
            self.fields["additional_routes"].queryset = Route.objects.filter(
                models.Q(active=True) | models.Q(pk__in=self.instance.additional_routes.values("pk"))
            )
        self.fields["assigned_vehicle"].queryset = Vehicle.objects.filter(active=True)
        self.fields["assigned_driver"].widget.attrs["data-assignments"] = json.dumps(assignment_catalog())
        self.fields["assigned_driver"].help_text = "Se completan las opciones únicas. Si hay varias rutas o placas, elija la correspondiente."
        self.fields["document_type"].required = False
        self.fields["document_number"].required = False
        self.can_set_fiscal = user is None or user.is_superuser or user.role == User.Role.ADMIN
        if not self.can_set_fiscal:
            self.fields.pop("deductions")
        if self.instance.pk and not self.instance._state.adding:
            self.initial["products"] = self.instance.products.all()
        else:
            self.initial["products"] = CollectionProduct.objects.filter(code="leche")
        for product in CollectionProduct.objects.filter(active=True):
            value = self.instance.product_prices.filter(product=product).first() if self.instance.pk and not self.instance._state.adding else None
            self.fields[f"price_{product.pk}"] = forms.DecimalField(label=f"{product.name} · precio de compra por litro (COP)", required=False, min_value=0, max_digits=14, decimal_places=2, initial=value.unit_price if value else None, widget=forms.NumberInput(attrs={"class": "form-control", "step": "0.01", "min": "0"}))

    def clean(self):
        values = super().clean()
        for product in values.get("products", []):
            if values.get(f"price_{product.pk}") is None:
                self.add_error(f"price_{product.pk}", "Defina el precio para este producto seleccionado.")
        if self.can_set_fiscal:
            total = sum(p.rate for p in values.get("deductions", []) if p.kind == "WITHHOLDING" and p.active)
            if total > 100:
                self.add_error("deductions", "Los descuentos no pueden superar el 100 %.")
        if values.get("assigned_route") in values.get("additional_routes", []):
            self.add_error("additional_routes", "La ruta principal no debe repetirse entre las rutas adicionales.")
        return values

    def _save_m2m(self):
        # The through model retains independent prices for every product.
        selected = self.cleaned_data.get("products", [])
        self.instance.product_prices.exclude(product__in=selected).delete()
        for product in selected:
            ProducerProduct.objects.update_or_create(producer=self.instance, product=product, defaults={"unit_price": self.cleaned_data[f"price_{product.pk}"]})
        if self.can_set_fiscal:
            self.instance.deductions.set(self.cleaned_data.get("deductions", []))
        additional_routes = self.cleaned_data.get("additional_routes", [])
        self.instance.additional_routes.set(
            route for route in additional_routes if route != self.cleaned_data.get("assigned_route")
        )
        from .services.pricing import snapshot_terms
        snapshot_terms(self.instance)

    class Meta:
        model = Producer
        fields = ["fiscal_category", "document_type", "document_number", "name", "farm_name", "phone", "municipality", "village", "notes", "assigned_driver", "assigned_route", "additional_routes", "assigned_vehicle", "products", "deductions"]
        labels = {
            "assigned_driver": "Conductor asignado",
            "assigned_route": "Ruta principal",
            "assigned_vehicle": "Placa asignada",
            "fiscal_category": "Clasificación del proveedor",
            "document_type": "Tipo de documento",
            "document_number": "Número de documento",
            "name": "Nombre o razón social",
            "farm_name": "Nombre de la finca",
            "phone": "Teléfono",
            "municipality": "Municipio",
            "village": "Vereda",
            "notes": "Observaciones",
        }


class RouteForm(StyledModelForm):
    class Meta:
        model = Route
        fields = ["name", "description"]
        labels = {"name": "Nombre de la ruta", "description": "Descripción"}


class ProductForm(StyledModelForm):
    class Meta:
        model = CollectionProduct
        fields = ["code", "name", "family", "active"]
        labels = {"code": "Código único", "name": "Nombre del producto", "active": "Activo"}


class FiscalParameterForm(StyledModelForm):
    def clean(self):
        values = super().clean()
        if values.get("kind") == "WITHHOLDING" and values.get("active") and values.get("rate") is not None and not self.instance._state.adding:
            for producer in self.instance.producers.all():
                total = sum((p.rate for p in producer.deductions.exclude(pk=self.instance.pk).filter(active=True, kind="WITHHOLDING")), Decimal("0")) + values["rate"]
                if total > 100:
                    raise forms.ValidationError(f"Los descuentos de {producer.name} superarían 100 %.")
        return values
    class Meta:
        model = FiscalParameter
        fields = ["name", "kind", "rate", "description", "active"]
        labels = {"name": "Nombre", "kind": "Tipo de ajuste", "rate": "Porcentaje sobre el valor bruto", "description": "Descripción", "active": "Activo"}


class VehicleInspectionForm(StyledModelForm):
    class Meta:
        model = VehicleInspection
        fields = ["vehicle", "odometer_km", "brakes", "tires", "lights", "fluids", "tank_hygiene", "documents", "safety_kit", "observations", "safe_to_operate"]
        labels = {"vehicle": "Vehículo", "odometer_km": "Kilometraje", "brakes": "Frenos", "tires": "Llantas", "lights": "Luces", "fluids": "Niveles de fluidos", "tank_hygiene": "Higiene del tanque", "documents": "Documentación vigente", "safety_kit": "Equipo de carretera", "observations": "Novedades", "safe_to_operate": "Declaro que el vehículo es apto para operar"}


class VehicleForm(StyledModelForm):
    class Media:
        js = ("js/assignment-defaults.js",)

    def clean(self):
        values = super().clean()
        driver = values.get("driver")
        if driver:
            profile = getattr(driver, "driver_profile", None)
            values["driver_name"] = driver.get_full_name() or driver.username
            values["driver_document"] = profile.document_number if profile else ""
            values["driver_phone"] = profile.phone if profile else ""
            if not values.get("route"):
                routes = assigned_routes(driver)
                if routes.count() == 1:
                    values["route"] = routes.first()
        return values

    class Meta:
        model = Vehicle
        fields = ["plate", "tracks_odometer", "route", "name", "driver", "driver_name", "driver_document", "driver_phone", "capacity_liters", "notes"]
        labels = {
            "plate": "Placa",
            "name": "Nombre o referencia",
            "capacity_liters": "Capacidad en litros",
            "route": "Ruta",
            "driver_name": "Nombre del conductor",
            "driver": "Usuario conductor asignado",
            "driver_document": "Documento del conductor",
            "driver_phone": "Teléfono del conductor",
            "notes": "Observaciones",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["route"].queryset = Route.objects.filter(active=True)
        self.fields["driver"].queryset = User.objects.filter(is_active=True, role__in=[User.Role.DRIVER, User.Role.COLLECTOR])
        from .assignment_defaults import assignment_catalog
        self.fields["driver"].widget.attrs["data-assignments"] = json.dumps(assignment_catalog())


class RouteScheduleForm(StyledModelForm):
    change_reason = forms.CharField(label="Motivo del ajuste", required=False, max_length=500, widget=forms.Textarea(attrs={"rows": 2}), help_text="Obligatorio cuando modifica una programación ya creada.")

    class Meta:
        model = RouteSchedule
        fields = ["scheduled_date", "shift", "collection_type", "driver", "route", "routes", "vehicle", "producers", "status", "notes"]
        labels = {
            "scheduled_date": "Fecha programada", "shift": "Turno", "collection_type": "Tipo de recolección",
            "driver": "Conductor", "route": "Ruta", "vehicle": "Placa / vehículo",
            "override_reason": "Motivo del cambio para el turno", "producers": "Productores programados", "status": "Estado", "notes": "Observaciones",
        }
        widgets = {
            "scheduled_date": forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"}),
            "routes": forms.CheckboxSelectMultiple(),
            "producers": forms.CheckboxSelectMultiple(),
            "override_reason": forms.Textarea(attrs={"rows": 2}),
            "notes": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        existing = not self.instance._state.adding
        for field, model, active in (
            ("driver", User, models.Q(is_active=True, role__in=[User.Role.DRIVER, User.Role.COLLECTOR])),
            ("route", Route, models.Q(active=True)),
            ("vehicle", Vehicle, models.Q(active=True)),
        ):
            if existing:
                active |= models.Q(pk=getattr(self.instance, f"{field}_id"))
            self.fields[field].queryset = model.objects.filter(active)
        selectable = models.Q(active=True)
        if existing:
            selectable |= models.Q(pk__in=self.instance.producers.values("pk"))
        self.fields["producers"].queryset = Producer.objects.filter(selectable).order_by("name").prefetch_related("additional_routes")
        self.fields["routes"].queryset = Route.objects.filter(active=True)
        self.fields["route"].required = False
        self.fields["route"].widget = forms.HiddenInput()
        if not self.is_bound and existing and not self.instance.routes.exists():
            self.initial["routes"] = [self.instance.route_id]
        if not self.is_bound and not existing:
            self.initial["scheduled_date"] = timezone.localdate()

    def clean(self):
        values = super().clean()
        if not self.instance._state.adding and not (values.get("change_reason") or "").strip():
            self.add_error("change_reason", "Indique el motivo de la modificación para conservar el historial.")
        if values.get("status") == RouteSchedule.Status.CANCELLED:
            values["route"] = self.instance.route
        else:
            if values.get("driver") and not values["driver"].is_active:
                self.add_error("driver", "Seleccione un conductor activo.")
            routes = list(values.get("routes") or ([values["route"]] if values.get("route") else []))
            if not routes:
                self.add_error("routes", "Seleccione al menos una ruta.")
            else:
                values["route"] = routes[0]
                route_ids = {route.pk for route in routes}
                if any(
                    producer_route_ids(p) and not set(producer_route_ids(p)).intersection(route_ids)
                    for p in values.get("producers", [])
                ):
                    self.add_error("producers", "Seleccione productores que pertenezcan a las rutas.")
            if values.get("route"):
                self.instance.producer_routes = {
                    str(p.pk): str(
                        next(
                            (
                                route_id for route_id in producer_route_ids(p)
                                if route_id in {route.pk for route in routes}
                            ),
                            values["route"].pk,
                        )
                    )
                    for p in values.get("producers", [])
                }
            if values.get("collection_type") and "producers" in values:
                from .services.dispatch import incompatible_producers, producer_problem
                incompatible = incompatible_producers(values["producers"], values["collection_type"])
                if incompatible:
                    self.add_error("producers", producer_problem(incompatible))
        return values


class StartTripForm(forms.Form):
    product = forms.ModelChoiceField(label="Producto a recoger", queryset=CollectionProduct.objects.filter(active=True), widget=forms.Select(attrs={"class": "form-select"}))
    inspection = forms.ModelChoiceField(label="Inspección vehicular del día", required=False, queryset=VehicleInspection.objects.none(), widget=forms.Select(attrs={"class": "form-select"}))
    route = forms.ModelChoiceField(label="Ruta", queryset=Route.objects.filter(active=True), widget=forms.Select(attrs={"class": "form-select"}))
    vehicle = forms.ModelChoiceField(label="Vehículo", queryset=Vehicle.objects.filter(active=True), widget=forms.Select(attrs={"class": "form-select"}))

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        from .services.dispatch import PRODUCT_CODES, field_driver, runnable_plans
        if user and field_driver(user):
            plans = runnable_plans(user, today_only=True).order_by()
            self.fields["inspection"].required = True
            self.fields["inspection"].queryset = VehicleInspection.objects.filter(driver=user, inspected_on=timezone.localdate(), safe_to_operate=True, vehicle_id__in=plans.values("vehicle_id"))
            self.fields["product"].queryset = CollectionProduct.objects.filter(active=True, code__in={PRODUCT_CODES[kind] for kind in plans.values_list("collection_type", flat=True)})
            self.fields["vehicle"].queryset = Vehicle.objects.filter(pk__in=plans.values("vehicle_id"))
            self.fields["route"].queryset = Route.objects.filter(pk__in=plans.values("route_id"))


class TripReopenForm(forms.Form):
    reason = forms.CharField(label="Motivo de reapertura", min_length=8, max_length=500, widget=forms.Textarea(attrs={"class": "form-control", "rows": 3}))


class WeighbridgeRecordForm(StyledModelForm):
    measured_liters = forms.DecimalField(
        label="Litros reales en báscula", max_digits=14, decimal_places=2, min_value=0,
        widget=forms.NumberInput(attrs={"step": "0.01", "min": "0"}),
    )

    class Meta:
        model = WeighbridgeRecord
        fields = ["measured_liters", "tolerance_percent", "laboratory_notes", "correction_reason"]
        labels = {
            "tolerance_percent": "Tolerancia permitida (%)",
            "laboratory_notes": "Observaciones (opcional)",
            "correction_reason": "Motivo de corrección",
        }
        help_texts = {
            "tolerance_percent": "La diferencia se muestra como informativa; no impide aprobar el pesaje.",
            "correction_reason": "Obligatorio al modificar un registro ya guardado.",
        }
        widgets = {
            "tolerance_percent": forms.NumberInput(attrs={"step": "0.001", "min": "0", "max": "100"}),
            "laboratory_notes": forms.Textarea(attrs={"rows": 4}),
            "correction_reason": forms.Textarea(attrs={"rows": 2}),
        }

    def __init__(self, *args, trip=None, **kwargs):
        super().__init__(*args, **kwargs)
        family = trip.product.family if trip else "MILK"
        product_label = "suero" if family == "WHEY" else "leche"
        self.fields["measured_liters"].label = f"Litros de {product_label} en báscula"
        self.fields["laboratory_notes"].required = False
        self.fields["correction_reason"].required = self.instance.status == WeighbridgeRecord.Status.VALIDATED
        if self.instance.status == WeighbridgeRecord.Status.VALIDATED:
            self.fields["correction_reason"].help_text = "Explique el error que corrige. Mínimo ocho caracteres."
        if not self.is_bound and self.instance.measured_liters is None:
            self.initial["measured_liters"] = self.instance.actual_liters

    def clean_correction_reason(self):
        reason = (self.cleaned_data.get("correction_reason") or "").strip()
        if self.instance.status == WeighbridgeRecord.Status.VALIDATED and len(reason) < 8:
            raise forms.ValidationError("Indique un motivo de corrección de al menos ocho caracteres.")
        return reason


class WeighbridgeCorrectionForm(forms.Form):
    reason = forms.CharField(label="Motivo de corrección", min_length=8, max_length=500, widget=forms.Textarea(attrs={"class": "form-control", "rows": 4}))


class DuplicateReviewForm(forms.Form):
    selected_id = forms.ChoiceField(label="Recibido válido", widget=forms.RadioSelect)
    reason = forms.CharField(label="Motivo de anulación de los demás", min_length=8, max_length=500, widget=forms.Textarea(attrs={"class": "form-control", "rows": 3}))

    def __init__(self, *args, receipts=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["selected_id"].choices = [(str(item.pk), f"{item.internal_number} · {item.liters} L · {timezone.localtime(item.collected_at):%H:%M} · {item.observations[:70]}") for item in receipts]


class DriverConfigurationForm(StyledModelForm):
    first_name = forms.CharField(label="Nombre", max_length=150, required=False)
    last_name = forms.CharField(label="Apellidos", max_length=150, required=False)
    username = forms.CharField(label="Usuario de acceso", max_length=150)
    email = forms.EmailField(label="Correo", required=False)
    class Meta:
        model = DriverProfile
        fields = ["first_name", "last_name", "username", "email", "document_number", "phone", "device_id"]
        labels = {"document_number": "Documento", "phone": "Teléfono", "device_id": "ID del equipo móvil"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        user = self.instance.user
        self.initial.update(first_name=user.first_name, last_name=user.last_name, username=user.username, email=user.email)

    def clean_username(self):
        username = self.cleaned_data["username"].strip()
        if User.objects.filter(username__iexact=username).exclude(pk=self.instance.user_id).exists():
            raise forms.ValidationError("Ya existe un usuario con este nombre.")
        return username

class DriverCreateForm(DriverConfigurationForm):
    password1 = forms.CharField(label="Contraseña inicial", min_length=4, widget=forms.PasswordInput(attrs={"autocomplete": "new-password", "class": "form-control"}))
    password2 = forms.CharField(label="Confirmar contraseña", widget=forms.PasswordInput(attrs={"autocomplete": "new-password", "class": "form-control"}))

    def clean(self):
        values = super().clean()
        password = values.get("password1")
        if password and values.get("password2") and password != values["password2"]:
            self.add_error("password2", "Las contraseñas no coinciden.")
        if password:
            user = self.instance.user
            user.username = values.get("username", "")
            user.first_name = values.get("first_name", "")
            user.last_name = values.get("last_name", "")
            try:
                validate_driver_password(password, user)
            except forms.ValidationError as exc:
                self.add_error("password1", exc)
        return values


class DriverPasswordResetForm(forms.Form):
    password1 = forms.CharField(label="Nueva contraseña", min_length=4, widget=forms.PasswordInput(attrs={"class": "form-control", "autocomplete": "new-password"}))
    password2 = forms.CharField(label="Confirmar contraseña", widget=forms.PasswordInput(attrs={"class": "form-control", "autocomplete": "new-password"}))

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user

    def clean(self):
        values = super().clean()
        password = values.get("password1")
        if password and values.get("password2") and password != values["password2"]:
            self.add_error("password2", "Las contraseñas no coinciden.")
        if password:
            try:
                validate_driver_password(password, self.user)
            except forms.ValidationError as exc:
                self.add_error("password1", exc)
        return values


class DriverModuleUnlockForm(forms.Form):
    password = forms.RegexField(
        regex=r"\A[0-9]{4}\Z",
        label="PIN del módulo de conductores",
        strip=False,
        error_messages={"invalid": "Ingrese exactamente 4 dígitos."},
        widget=forms.PasswordInput(attrs={
            "class": "form-control", "inputmode": "numeric", "pattern": "[0-9]{4}",
            "maxlength": "4", "autocomplete": "off",
        }),
    )


def validate_driver_password(password, user):
    # Exclusivo para credenciales de conductores; no modifica validadores globales.
    if len(password) < 4:
        raise forms.ValidationError("La contraseña debe tener al menos 4 caracteres.")


class MilkReceiptForm(StyledModelForm):
    class Media:
        js = ("js/assignment-defaults.js",)

    product = forms.ModelChoiceField(label="Producto", queryset=CollectionProduct.objects.filter(active=True), required=False)

    def clean_product(self):
        from .models import default_product
        product = self.cleaned_data.get("product") or CollectionProduct.objects.filter(pk=default_product(), active=True).first()
        if product is None:
            raise forms.ValidationError("Seleccione un producto activo del catálogo.")
        return product
    class Meta:
        model = MilkReceipt
        fields = ["producer", "product", "vehicle", "route", "collected_at", "liters", "collection_shift", "support_type", "payment_method", "support_number", "observations"]
        labels = {
            "producer": "Productor",
            "vehicle": "Vehículo",
            "collected_at": "Fecha y hora de recolección",
            "liters": "Litros recibidos",
            "route": "Ruta",
            "collection_shift": "Jornada (AM/PM)",
            "support_type": "Tipo de soporte",
            "payment_method": "Medio de pago (referencia informativa)",
            "support_number": "Número de soporte",
            "observations": "Observaciones",
        }
        widgets = {
            "collected_at": forms.DateTimeInput(
                attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"
            ),
            "observations": forms.Textarea(attrs={"rows": 4}),
        }

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        from .assignments import assigned_producers

        self.fields["producer"].queryset = assigned_producers(user) if user else Producer.objects.filter(active=True)
        self.fields["product"].queryset = CollectionProduct.objects.filter(active=True)
        self.fields["product"].label = "Producto recibido"
        self.fields["producer"].widget.attrs["data-producers"] = json.dumps([{"id": str(p.pk), "route": str(p.assigned_route_id or ""), "vehicle": str(p.assigned_vehicle_id or "")} for p in self.fields["producer"].queryset])
        self.fields["vehicle"].queryset = assigned_vehicles(user) if user else Vehicle.objects.filter(active=True)
        self.fields["route"].queryset = assigned_routes(user) if user else Route.objects.filter(active=True)
        self.fields["collected_at"].input_formats = ["%Y-%m-%dT%H:%M"]
        if not self.is_bound and not self.instance.pk:
            self.initial["collected_at"] = timezone.localtime().strftime("%Y-%m-%dT%H:%M")


class VoidReasonForm(forms.Form):
    reason = forms.CharField(
        label="Motivo",
        max_length=500,
        widget=forms.Textarea(attrs={"class": "form-control", "rows": 4}),
    )


class ImportWorkbookForm(forms.Form):
    file = forms.FileField(label="Archivo Excel (.xlsx)", widget=forms.ClearableFileInput(attrs={"class": "form-control", "accept": ".xlsx"}))

    def clean_file(self):
        file = self.cleaned_data["file"]
        if not file.name.lower().endswith(".xlsx") or file.size > 5 * 1024 * 1024:
            raise forms.ValidationError("Use un archivo .xlsx de hasta 5 MB.")
        return file
