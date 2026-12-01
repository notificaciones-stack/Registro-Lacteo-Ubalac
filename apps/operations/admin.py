from django.contrib import admin
from django import forms
from django.contrib.auth.hashers import make_password

from django.urls import reverse, path
from django.http import HttpResponse
from django.shortcuts import render, redirect
from django.contrib import messages
from django.db import transaction
from openpyxl import Workbook, load_workbook
from io import BytesIO
from .forms import validate_driver_password
from .password_vault import encrypt_driver_password

from apps.accounts.models import User
from .models import DocumentSequence, DriverModuleSecurity, MilkReceipt, Producer, ProducerRequest, Route, RouteTrip, RouteSchedule, RouteScheduleHistory, Vehicle, WeighbridgeRecord, WeighbridgeRevision
from .models import CollectionProduct, FiscalParameter, PurchaseTerms, VehicleInspection, Notification, ProducerProduct, DriverProfile
from .forms import ProducerForm, FiscalParameterForm, RouteScheduleForm
from .services.planning import booking_conflicts, bookings, lock_schedule_days, schedule_booking
from .services.schedule_mail import supersede_schedule_email
from .services.schedules import record_schedule_history


@admin.register(ProducerRequest)
class ProducerRequestAdmin(admin.ModelAdmin):
    list_display = ("name", "document_number", "requested_by", "email_status", "created_at")
    list_filter = ("email_status", "created_at")
    search_fields = ("name", "document_number", "requested_by__username", "external_id")
    readonly_fields = ("external_id", "requested_by", "name", "document_number", "farm_name", "phone", "municipality", "village", "notes", "email_status", "emailed_at", "created_at", "updated_at")

    def has_add_permission(self, request):
        return False

    def get_readonly_fields(self, request, obj=None):
        return [field.name for field in self.model._meta.fields]

    def has_delete_permission(self, request, obj=None):
        return False


class DriverModuleSecurityForm(forms.ModelForm):
    new_password = forms.CharField(label="Nueva clave del módulo", min_length=4, widget=forms.PasswordInput, help_text="Mínimo 4 caracteres. Se almacena como hash y no puede consultarse.")
    confirm_password = forms.CharField(label="Confirmar clave", widget=forms.PasswordInput)

    class Meta:
        model = DriverModuleSecurity
        fields = []

    def clean(self):
        values = super().clean()
        if values.get("new_password") != values.get("confirm_password"):
            raise forms.ValidationError("Las claves no coinciden.")
        return values

    def save(self, commit=True):
        instance = super().save(commit=False)
        instance.password_hash = make_password(self.cleaned_data["new_password"])
        if commit:
            instance.save()
        return instance


@admin.register(DriverModuleSecurity)
class DriverModuleSecurityAdmin(admin.ModelAdmin):
    form = DriverModuleSecurityForm
    fields = ("new_password", "confirm_password", "updated_at")
    readonly_fields = ("updated_at",)
    list_display = ("__str__", "updated_at")

    def has_add_permission(self, request):
        return self.has_module_permission(request) and not DriverModuleSecurity.objects.exists()

    def has_module_permission(self, request):
        return request.user.is_superuser or request.user.role == User.Role.ADMIN

    def has_change_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_delete_permission(self, request, obj=None):
        return False


class BulkAdmin(admin.ModelAdmin):
    change_list_template = "admin/operations/bulk_change_list.html"
    bulk_kind = None

    def changelist_view(self, request, extra_context=None):
        extra_context = extra_context or {}
        extra_context.update(
            bulk_import_url=reverse("operations:bulk_import", kwargs={"kind": self.bulk_kind}),
            bulk_export_url=reverse("operations:bulk_export", kwargs={"kind": self.bulk_kind}),
            bulk_can_import=request.user.is_superuser or request.user.role == User.Role.ADMIN or (self.bulk_kind != "receipts" and request.user.role == User.Role.SUPERVISOR),
        )
        return super().changelist_view(request, extra_context=extra_context)


@admin.register(Producer)
class ProducerAdmin(BulkAdmin):
    form = ProducerForm
    bulk_kind = "producers"
    list_display = ("name", "document_type", "document_number", "farm_name", "municipality", "village", "assigned_driver", "assigned_route", "assigned_vehicle", "active")
    list_filter = ("active", "document_type", "municipality")
    search_fields = ("name", "farm_name", "document_number")

    def get_fields(self, request, obj=None):
        fields = [*ProducerForm.Meta.fields, "active"]
        if not (request.user.is_superuser or request.user.role == "ADMIN"):
            fields.remove("deductions")
        return fields + [f"price_{product.pk}" for product in CollectionProduct.objects.filter(active=True)]

    def get_form(self, request, obj=None, **kwargs):
        fields = kwargs.get("fields")
        kwargs["fields"] = [field for field in (fields if fields is not None else self.get_fields(request, obj)) if not field.startswith("price_")]
        parent = super().get_form(request, obj, **kwargs)
        class RequestProducerForm(parent):
            def __init__(self, *args, **form_kwargs):
                form_kwargs["user"] = request.user
                super().__init__(*args, **form_kwargs)
        return RequestProducerForm


@admin.register(CollectionProduct, FiscalParameter)
class PurchaseCatalogAdmin(admin.ModelAdmin):
    list_display = ("name", "active")

    def get_form(self, request, obj=None, **kwargs):
        if self.model is FiscalParameter:
            kwargs["form"] = FiscalParameterForm
        return super().get_form(request, obj, **kwargs)

    def has_module_permission(self, request):
        return request.user.is_superuser or request.user.role == "ADMIN"

    def has_view_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def has_add_permission(self, request):
        return self.has_module_permission(request)

    def has_change_permission(self, request, obj=None):
        return self.has_module_permission(request)

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        if isinstance(form.instance, FiscalParameter):
            from .services.pricing import snapshot_terms
            for producer in form.instance.producers.all():
                snapshot_terms(producer)


@admin.register(PurchaseTerms, VehicleInspection, Notification, ProducerProduct, WeighbridgeRevision)
class OperationalHistoryAdmin(admin.ModelAdmin):
    def get_readonly_fields(self, request, obj=None):
        return [f.name for f in self.model._meta.fields if f.name not in {"encrypted_login_password", "attachment_content"}]

    def has_add_permission(self, request):
        return False


@admin.register(Vehicle)
class VehicleAdmin(BulkAdmin):
    bulk_kind = "vehicles"
    list_display = ("plate", "route", "driver", "driver_name", "capacity_liters", "active")
    list_filter = ("active",)
    search_fields = ("plate", "name")
    autocomplete_fields = ("driver", "route")


@admin.register(RouteTrip)
class RouteTripAdmin(admin.ModelAdmin):
    list_display = ("route", "vehicle", "driver", "started_at", "ended_at")
    list_filter = ("route", "started_at", "ended_at")
    search_fields = ("route__name", "vehicle__plate", "driver__username")
    readonly_fields = ("route", "vehicle", "driver", "product", "inspection", "started_at", "ended_at", "notes", "created_at", "updated_at")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return request.user.is_superuser or request.user.role in {User.Role.ADMIN, User.Role.SUPERVISOR}

    def has_delete_permission(self, request, obj=None):
        return False


class WeighbridgeRevisionInline(admin.TabularInline):
    model = WeighbridgeRevision
    extra = 0
    can_delete = False
    readonly_fields = [field.name for field in WeighbridgeRevision._meta.fields]

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(WeighbridgeRecord)
class WeighbridgeRecordAdmin(admin.ModelAdmin):
    list_display = ("trip", "status", "actual_liters", "variance_liters", "result", "validated_by", "validated_at")
    list_filter = ("status", "result", "weighed_at")
    search_fields = ("trip__route__name", "trip__vehicle__plate", "scale_ticket")
    readonly_fields = [field.name for field in WeighbridgeRecord._meta.fields]
    inlines = (WeighbridgeRevisionInline,)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return request.user.is_superuser or request.user.role in {User.Role.ADMIN, User.Role.SUPERVISOR}

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Route)
class RouteAdmin(BulkAdmin):
    bulk_kind = "routes"
    list_display = ("name", "description", "active")
    search_fields = ("name", "description")
    list_filter = ("active",)


@admin.register(MilkReceipt)
class MilkReceiptAdmin(BulkAdmin):
    bulk_kind = "receipts"
    list_display = ("internal_number", "producer", "vehicle", "collected_at", "liters", "status", "source")
    list_filter = ("status", "source", "sync_status", "collected_at")
    search_fields = ("internal_number", "producer__name", "producer__document_number", "vehicle__plate")
    readonly_fields = ("id", "external_id", "internal_number", "created_at", "updated_at")
    autocomplete_fields = ("producer", "vehicle", "collected_by")

    def get_readonly_fields(self, request, obj=None):
        return self.readonly_fields + (("producer", "product", "collected_at", "unit_price", "adjustments") if obj else ("unit_price", "adjustments"))

    def save_model(self, request, obj, form, change):
        if not change:
            from django.db import transaction
            from .services.pricing import terms_at
            from .services.documents import issue_document_number
            with transaction.atomic():
                obj.unit_price, obj.adjustments = terms_at(obj.producer, obj.product, obj.collected_at)
                obj.internal_number = issue_document_number(key="receipt", prefix="REC")
                obj.full_clean()
                super().save_model(request, obj, form, change)
        else:
            super().save_model(request, obj, form, change)


@admin.register(DocumentSequence)
class DocumentSequenceAdmin(admin.ModelAdmin):
    list_display = ("key", "prefix", "next_value", "updated_at")
    readonly_fields = ("key", "prefix", "next_value", "updated_at")

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class RouteScheduleAdminForm(RouteScheduleForm):
    def clean(self):
        values = super().clean()
        if self.errors:
            return values
        day = values["scheduled_date"]
        self.previous_day = day if self.instance._state.adding else self.instance.scheduled_date
        # Lock dates before the assignment, as in the planner and dispatch.
        lock_schedule_days(self.previous_day, day)
        if not self.instance._state.adding:
            current = RouteSchedule.objects.select_for_update().get(pk=self.instance.pk)
            if current.updated_at != self.instance.updated_at:
                raise forms.ValidationError("Otra persona modificó esta asignación. Abra de nuevo el registro.")
            if hasattr(current, "execution"):
                raise forms.ValidationError("La asignación ya está ligada al recorrido ejecutado.")
        if values["status"] != RouteSchedule.Status.CANCELLED:
            errors = [
                text for _, text in booking_conflicts(
                    [schedule_booking(self)], bookings(day, exclude_pk=self.instance.pk)
                )
            ]
            if errors:
                raise forms.ValidationError(errors)
        return values


@admin.register(RouteSchedule)
class RouteScheduleAdmin(admin.ModelAdmin):
    form = RouteScheduleAdminForm
    list_display = ("scheduled_date", "shift", "collection_type", "route", "vehicle", "driver", "status")
    list_filter = ("scheduled_date", "shift", "collection_type", "status")
    search_fields = ("route__name", "vehicle__plate", "driver__username", "driver__first_name", "driver__last_name")
    filter_horizontal = ("producers",)

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        obj.updated_by = request.user
        super().save_model(request, obj, form, change)

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        record_schedule_history(form.instance, request.user, form.cleaned_data["change_reason"] or "Programación creada")
        for day in {form.previous_day, form.instance.scheduled_date}:
            supersede_schedule_email(day)


@admin.register(RouteScheduleHistory)
class RouteScheduleHistoryAdmin(admin.ModelAdmin):
    list_display = ("schedule", "version", "changed_by", "changed_at", "reason")
    readonly_fields = ("schedule", "version", "changed_by", "changed_at", "reason", "snapshot")
    def has_add_permission(self, request): return False
    def has_change_permission(self, request, obj=None): return False


@admin.register(DriverProfile)
class DriverBulkAdmin(admin.ModelAdmin):
    change_list_template = "admin/operations/driver_change_list.html"
    list_display = ("user", "document_number", "phone", "device_id")
    search_fields = ("user__username", "user__first_name", "user__last_name", "document_number")

    def has_module_permission(self, request):
        return request.user.is_authenticated and (request.user.is_superuser or request.user.role == User.Role.ADMIN)

    def get_urls(self):
        custom = [path("importar/", self.admin_site.admin_view(self.import_drivers), name="operations_driverprofile_import")]
        return custom + super().get_urls()

    def import_drivers(self, request):
        if not self.has_module_permission(request):
            from django.core.exceptions import PermissionDenied
            raise PermissionDenied
        columns = ["usuario", "nombre", "apellido", "correo", "documento", "telefono", "contrasena", "rutas", "placas", "productores", "productos", "id_equipo"]
        if request.GET.get("plantilla") == "1":
            wb = Workbook(); ws = wb.active; ws.title = "Conductores"; ws.append(columns)
            output = BytesIO(); wb.save(output)
            response = HttpResponse(output.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
            response["Content-Disposition"] = 'attachment; filename="plantilla_conductores.xlsx"'
            return response
        errors = []
        if request.method == "POST":
            upload = request.FILES.get("archivo")
            if not upload or not upload.name.lower().endswith(".xlsx") or upload.size > 3 * 1024 * 1024:
                errors.append("Seleccione un Excel .xlsx de hasta 3 MB.")
            else:
                try:
                    wb = load_workbook(upload, read_only=True, data_only=True)
                    ws = wb.active
                    rows = ws.iter_rows(values_only=True)
                    header = [str(v or "").strip().lower() for v in next(rows)]
                    if header != columns:
                        errors.append("Los encabezados no coinciden con la plantilla. Descargue la plantilla oficial.")
                    else:
                        entries = []
                        usernames = set(); devices = set(); plates_used = set()
                        for number, values in enumerate(rows, 2):
                            if not any(v is not None and str(v).strip() for v in values):
                                continue
                            if number > 1001:
                                errors.append("Máximo 1000 conductores por archivo."); break
                            d = dict(zip(columns, [str(v).strip() if v is not None else "" for v in values]))
                            username = d["usuario"]
                            if not username or not d["nombre"] or not d["contrasena"]:
                                errors.append(f"Fila {number}: usuario, nombre y contraseña son obligatorios.")
                            if username.lower() in usernames or User.objects.filter(username__iexact=username).exists():
                                errors.append(f"Fila {number}: usuario duplicado o existente: {username}.")
                            usernames.add(username.lower())
                            try: validate_driver_password(d["contrasena"], None)
                            except forms.ValidationError as exc: errors.append(f"Fila {number}: {exc.messages[0]}")
                            if d["id_equipo"]:
                                if d["id_equipo"] in devices or DriverProfile.objects.filter(device_id=d["id_equipo"]).exists():
                                    errors.append(f"Fila {number}: ID de equipo repetido.")
                                devices.add(d["id_equipo"])
                            assignments = {}
                            for key, model, lookup in [("rutas", Route, "name"), ("placas", Vehicle, "plate"), ("productores", Producer, "document_number"), ("productos", CollectionProduct, "code")]:
                                found = []
                                for item in [v.strip() for v in d[key].split(";") if v.strip()]:
                                    obj = model.objects.filter(**{f"{lookup}__iexact": item}, active=True).first()
                                    if not obj:
                                        errors.append(f"Fila {number}: {key} inexistente o inactivo: {item}.")
                                    else:
                                        found.append(obj)
                                        if key == "placas":
                                            if obj.driver_id or obj.pk in plates_used:
                                                errors.append(f"Fila {number}: placa ya asignada: {item}.")
                                            plates_used.add(obj.pk)
                                assignments[key] = found
                            entries.append((d, assignments))
                        if not errors:
                            with transaction.atomic():
                                for d, a in entries:
                                    user = User(username=d["usuario"], first_name=d["nombre"], last_name=d["apellido"], email=d["correo"], role=User.Role.DRIVER)
                                    user.set_password(d["contrasena"]); user.save()
                                    profile = DriverProfile.objects.create(user=user, document_number=d["documento"], phone=d["telefono"], device_id=d["id_equipo"] or None, encrypted_login_password=encrypt_driver_password(d["contrasena"]))
                                    profile.routes.set(a["rutas"]); profile.producers.set(a["productores"]); profile.products.set(a["productos"])
                                    for vehicle in a["placas"]:
                                        vehicle.driver = user; vehicle.save()
                            messages.success(request, f"Se importaron {len(entries)} conductores.")
                            return redirect("admin:operations_driverprofile_changelist")
                except Exception as exc:
                    errors.append(f"No se pudo procesar el archivo: {type(exc).__name__}.")
        return render(request, "admin/operations/driver_import.html", {"title": "Importar conductores", "errors": errors, "opts": self.model._meta})
