import uuid
from django import forms
from .models import FatigueSurvey, FuelEntry
from .services import visible_trips


class FleetForm(forms.ModelForm):
    external_id = forms.UUIDField(widget=forms.HiddenInput, initial=uuid.uuid4)
    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['trip'].queryset = visible_trips(user)
        self.fields['trip'].label = 'Recorrido (conductor, vehículo y ruta vinculados)'
        self.fields['trip'].empty_label = 'Seleccione un recorrido'


class FuelForm(FleetForm):
    fuel_photo = forms.FileField(label='Foto del tanqueo', widget=forms.FileInput(attrs={'accept': 'image/jpeg,image/png,image/webp'}))
    invoice_photo = forms.FileField(label='Foto de la factura', widget=forms.FileInput(attrs={'accept': 'image/jpeg,image/png,image/webp'}))
    class Meta:
        model = FuelEntry
        fields = ['external_id', 'trip', 'fueled_at', 'gallons', 'total_price', 'odometer_km', 'full_tank', 'observations']
        widgets = {'fueled_at': forms.DateTimeInput(attrs={'type': 'datetime-local'}, format='%Y-%m-%dT%H:%M'), 'observations': forms.Textarea(attrs={'rows': 3})}


class FuelAdjustmentForm(forms.ModelForm):
    class Meta:
        model = FuelEntry
        fields = ['gallons', 'total_price']
        labels = {
            'gallons': 'Galones tanqueados',
            'total_price': 'Valor total de la factura (COP)',
        }
        widgets = {
            'gallons': forms.NumberInput(attrs={'step': '0.001', 'min': '0.001'}),
            'total_price': forms.NumberInput(attrs={'step': '0.01', 'min': '0.01'}),
        }


class FatigueForm(FleetForm):
    expected_cycle = forms.CharField(required=False, widget=forms.HiddenInput)
    commitment = forms.BooleanField(label='Me comprometo a informar la fatiga y no iniciar o continuar conduciendo hasta su evaluación y medidas seguras.')
    class Meta:
        model = FatigueSurvey
        fields = ['external_id', 'trip', 'sleep_hours', 'sleepy', 'rested', 'fatigue', 'observations', 'commitment']
        widgets = {
            **{key: forms.RadioSelect(choices=[(True, 'Sí'), (False, 'No')]) for key in ('sleepy', 'rested', 'fatigue')},
            'observations': forms.Textarea(attrs={'rows': 3}),
        }


class ReportFilter(forms.Form):
    date_from = forms.DateField(label='Desde', required=False, widget=forms.DateInput(attrs={'type': 'date'}))
    date_to = forms.DateField(label='Hasta', required=False, widget=forms.DateInput(attrs={'type': 'date'}))
    vehicle = forms.ChoiceField(label='Vehículo', required=False)
    driver = forms.ChoiceField(label='Conductor', required=False)
    route = forms.ChoiceField(label='Ruta', required=False)
    group = forms.ChoiceField(label='Agrupar', choices=[('day', 'Día'), ('week', 'Semana'), ('month', 'Mes')], required=False)
    def __init__(self, *args, user, is_fatigue=False, **kwargs):
        super().__init__(*args, **kwargs)
        trips = visible_trips(user)
        if is_fatigue:
            self.fields.pop('group')
        model = FatigueSurvey if is_fatigue else FuelEntry
        vehicle_pairs = set(trips.order_by().values_list('vehicle_id', 'vehicle__plate').distinct())
        vehicle_pairs.update(model.objects.filter(trip__in=trips).order_by().values_list('vehicle_id', 'vehicle__plate').distinct())
        self.fields['vehicle'].choices = [('', 'Todos')] + [
            (str(pk), plate) for pk, plate in sorted(vehicle_pairs, key=lambda pair: pair[1])
        ]
        routes = trips.order_by('route__name').values_list('route_id', 'route__name').distinct()
        self.fields['route'].choices = [('', 'Todos')] + [(str(pk), name) for pk, name in routes]
        drivers = trips.order_by('driver__first_name', 'driver__last_name', 'driver__username').values_list(
            'driver_id', 'driver__first_name', 'driver__last_name', 'driver__username',
        ).distinct()
        self.fields['driver'].choices = [('', 'Todos')] + [
            (str(pk), f'{first} {last}'.strip() or username) for pk, first, last, username in drivers
        ]
    def clean(self):
        data = super().clean()
        if data.get('date_from') and data.get('date_to') and data['date_from'] > data['date_to']:
            raise forms.ValidationError('Desde no puede ser posterior a Hasta.')
        return data
