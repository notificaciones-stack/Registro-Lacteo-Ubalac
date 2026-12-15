from django import forms
from django.core.exceptions import ValidationError

from .models import Producer, RouteSchedule
from .services.planning import MAX_ASSIGNMENTS, MAX_PRODUCERS


class ScheduleDayForm(forms.Form):
    date = forms.DateField(
        label="Fecha de programación", input_formats=["%Y-%m-%d"],
        widget=forms.DateInput(format="%Y-%m-%d", attrs={"type": "date", "class": "form-control"}),
    )


class ScheduleListFilters(ScheduleDayForm):
    shift = forms.ChoiceField(
        label="Turno", choices=[("", "Todos los turnos"), *RouteSchedule.Shift.choices], required=False,
    )
    producer = forms.ModelChoiceField(label="Productor", queryset=Producer.objects.filter(active=True), required=False)
    collection_type = forms.ChoiceField(
        label="Producto", choices=[("", "Todos los productos"), *RouteSchedule.CollectionType.choices], required=False,
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["date"].required = False


class ScheduleCancelForm(forms.Form):
    reason = forms.CharField(label="Motivo de la cancelación", max_length=500, widget=forms.Textarea(attrs={"rows": 3}))
    version = forms.DateTimeField(widget=forms.HiddenInput)


class AssignmentForm(forms.Form):
    shift = forms.ChoiceField(label="Turno", choices=RouteSchedule.Shift.choices)
    collection_type = forms.ChoiceField(label="Producto", choices=RouteSchedule.CollectionType.choices)
    driver = forms.UUIDField(label="Conductor")
    vehicle = forms.UUIDField(label="Camión")
    route = forms.UUIDField(label="Ruta principal", required=False)
    routes = forms.JSONField(label="Rutas", required=False)
    producer_routes = forms.JSONField(label="Ruta por productor", required=False)

    def clean(self):
        data = super().clean()
        raw = data.get("routes") or ([data["route"]] if data.get("route") else [])
        if not isinstance(raw, list) or not 1 <= len(raw) <= 50:
            self.add_error("routes", "Seleccione entre 1 y 50 rutas.")
            return data
        try:
            data["routes"] = list(dict.fromkeys(forms.UUIDField().clean(str(value)) for value in raw))
            data["route"] = data["routes"][0]
        except ValidationError as error:
            self.add_error("routes", error)
        raw_producer_routes = data.get("producer_routes") or {}
        if not isinstance(raw_producer_routes, dict) or any(
            not isinstance(producer, str) or not isinstance(route, str)
            for producer, route in raw_producer_routes.items()
        ):
            self.add_error("producer_routes", "Asigne una ruta válida a cada productor.")
        else:
            try:
                data["producer_routes"] = {
                    str(forms.UUIDField().clean(producer)): str(forms.UUIDField().clean(route))
                    for producer, route in raw_producer_routes.items()
                }
            except ValidationError as error:
                self.add_error("producer_routes", error)
            else:
                if data.get("producers"):
                    producer_ids = {str(producer) for producer in data["producers"]}
                    routes = {str(route) for route in data.get("routes", [])}
                    if data["producer_routes"] and (
                        set(data["producer_routes"]) != producer_ids
                        or not set(data["producer_routes"].values()) <= routes
                    ):
                        self.add_error("producer_routes", "Cada productor debe tener una de las rutas seleccionadas.")
        return data

    complete_vehicle_route = forms.BooleanField(label="Vincular la ruta de la placa", required=False)
    override_reason = forms.CharField(label="Motivo del cambio para el turno", max_length=500, required=False)
    notes = forms.CharField(label="Observaciones", required=False, max_length=1500)
    producers = forms.JSONField(label="Productores")

    def clean_producers(self):
        values = self.cleaned_data["producers"]
        if not isinstance(values, list) or not 1 <= len(values) <= MAX_PRODUCERS:
            raise ValidationError(f"Seleccione entre 1 y {MAX_PRODUCERS} productores.")
        if any(not isinstance(value, str) for value in values):
            raise ValidationError("Seleccione productores del catálogo.")
        uuid_field = forms.UUIDField()
        items = [uuid_field.clean(value) for value in values]
        if len(set(items)) != len(items):
            raise ValidationError("Un productor aparece más de una vez en la misma asignación.")
        return items


class ScheduleBatchForm(ScheduleDayForm):
    send_email = forms.BooleanField(
        label="Enviar el Excel de esta fecha por correo al guardar", required=False, initial=True,
    )
    assignments = forms.JSONField(
        label="Asignaciones", widget=forms.HiddenInput(attrs={"data-planning-assignments": ""}),
    )

    def clean_assignments(self):
        rows = self.cleaned_data["assignments"]
        if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_ASSIGNMENTS:
            raise ValidationError(f"Incluya entre 1 y {MAX_ASSIGNMENTS} asignaciones.")
        errors, cleaned = [], []
        for index, row in enumerate(rows, start=1):
            if not isinstance(row, dict) or any(
                not isinstance(row.get(name, ""), str)
                for name in ("shift", "collection_type", "driver", "vehicle", "route", "notes", "override_reason")
            ) or not isinstance(row.get("producers"), list) or not isinstance(row.get("complete_vehicle_route", False), bool):
                errors.append(f"Asignación {index}: revise los campos de la selección.")
                continue
            form = AssignmentForm(row)
            if form.is_valid():
                cleaned.append(form.cleaned_data)
            else:
                errors.extend(
                    f"Asignación {index}, {form[field].label}: {message}"
                    for field, messages in form.errors.items()
                    for message in messages
                )
        if errors:
            raise ValidationError(errors)
        return cleaned
