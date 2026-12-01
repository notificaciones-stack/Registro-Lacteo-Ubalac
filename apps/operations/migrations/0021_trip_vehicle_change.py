import uuid

from django.db import migrations, models

class Migration(migrations.Migration):
    dependencies = [("operations", "0020_producer_collection_incident_outside_schedule")]

    operations = [
        migrations.AddField(
            model_name="routetrip", name="vehicle_revision", field=models.PositiveIntegerField(default=0),
        ),
        migrations.CreateModel(
            name="TripVehicleChange",
            fields=[
                ("id", models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("external_id", models.UUIDField(unique=True)),
                ("previous_tracks_odometer", models.BooleanField()),
                ("changed_at", models.DateTimeField()),
                ("revision", models.PositiveIntegerField()),
                ("reason", models.CharField(max_length=1000)),
                ("trip", models.ForeignKey(on_delete=models.PROTECT, related_name="vehicle_changes", to="operations.routetrip")),
                ("previous_vehicle", models.ForeignKey(on_delete=models.PROTECT, related_name="+", to="operations.vehicle")),
                ("replacement_vehicle", models.ForeignKey(on_delete=models.PROTECT, related_name="+", to="operations.vehicle")),
                ("previous_inspection", models.ForeignKey(null=True, on_delete=models.PROTECT, related_name="+", to="operations.vehicleinspection")),
                ("replacement_inspection", models.ForeignKey(on_delete=models.PROTECT, related_name="+", to="operations.vehicleinspection")),
            ],
            options={
                "ordering": ["changed_at", "revision"],
                "indexes": [models.Index(fields=["trip", "changed_at"], name="trip_vehicle_change_time")],
                "constraints": [models.UniqueConstraint(fields=["trip", "revision"], name="trip_vehicle_change_revision")],
            },
        ),
        migrations.AddField(
            model_name="producercollectionincident", name="vehicle",
            field=models.ForeignKey(editable=False, null=True, on_delete=models.PROTECT, to="operations.vehicle"),
        ),
    ]
