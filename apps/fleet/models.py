from decimal import Decimal
from django.db import models
from django.core.validators import MinValueValidator
from django.utils import timezone
from apps.operations.models import UUIDTimeStampedModel


class FleetVehicleRecord(UUIDTimeStampedModel):
    vehicle = models.ForeignKey('operations.Vehicle', on_delete=models.PROTECT, editable=False)

    class Meta:
        abstract = True

    def save(self, *args, **kwargs):
        if self.vehicle_id is None:
            self.vehicle_id = self.trip.vehicle_id
        return super().save(*args, **kwargs)


class FatigueSurvey(FleetVehicleRecord):
    external_id = models.UUIDField(unique=True)
    trip = models.ForeignKey('operations.RouteTrip', on_delete=models.PROTECT, related_name='fatigue_surveys')
    cycle = models.CharField(max_length=64, blank=True)  # reopening timestamp, not client clock
    sleep_hours = models.DecimalField('Horas de sueño en el último descanso', max_digits=4, decimal_places=1, validators=[MinValueValidator(0)])
    sleepy = models.BooleanField('¿Siente sueño, cansancio excesivo o dificultad para mantenerse alerta?')
    rested = models.BooleanField('¿El descanso previo fue suficiente para conducir de forma segura?')
    fatigue = models.BooleanField('¿Tiene alguna condición de fatiga que afecte su conducción?')
    observations = models.TextField('Observaciones', blank=True, max_length=2000)
    commitment = models.BooleanField('Confirmo que informaré cualquier fatiga y no continuaré conduciendo hasta su evaluación')

    class Meta:
        ordering = ['-created_at']
        constraints = [models.UniqueConstraint(fields=['trip', 'cycle'], name='fatigue_trip_cycle_unique')]

    @property
    def has_risk(self):
        return self.sleep_hours < 6 or self.sleepy or not self.rested or self.fatigue


class FuelEntry(FleetVehicleRecord):
    external_id = models.UUIDField(unique=True)
    trip = models.ForeignKey('operations.RouteTrip', on_delete=models.PROTECT, related_name='fuel_entries')
    fueled_at = models.DateTimeField('Fecha y hora del tanqueo', default=timezone.now)
    gallons = models.DecimalField('Galones (galón estadounidense)', max_digits=9, decimal_places=3, validators=[MinValueValidator(Decimal('0.001'))])
    total_price = models.DecimalField('Valor total (COP)', max_digits=14, decimal_places=2, validators=[MinValueValidator(Decimal('0.01'))])
    odometer_km = models.PositiveIntegerField('Kilometraje del vehículo', null=True, blank=True)
    full_tank = models.BooleanField('Tanque lleno', default=False)
    observations = models.TextField('Observaciones', blank=True, max_length=2000)
    fuel_photo = models.BinaryField()  # normalized JPEG; backed up together with database
    invoice_photo = models.BinaryField()

    class Meta:
        ordering = ['-fueled_at', '-created_at']
        constraints = [models.CheckConstraint(condition=models.Q(gallons__gt=0, total_price__gt=0), name='fuel_positive_amounts')]


class ReopenRequest(UUIDTimeStampedModel):
    trip = models.ForeignKey('operations.RouteTrip', on_delete=models.PROTECT, related_name='reopen_requests')
    closed_at = models.DateTimeField()
    reason = models.TextField(max_length=2000)
    status = models.CharField(max_length=12, default='PENDING', choices=[('PENDING', 'Pendiente'), ('APPROVED', 'Aprobada'), ('REJECTED', 'Rechazada')])
    resolution = models.TextField(blank=True, max_length=2000)
    reviewed_by = models.ForeignKey('accounts.User', null=True, blank=True, on_delete=models.SET_NULL)
    reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [models.UniqueConstraint(fields=['trip', 'closed_at'], name='reopen_request_trip_close_unique')]
