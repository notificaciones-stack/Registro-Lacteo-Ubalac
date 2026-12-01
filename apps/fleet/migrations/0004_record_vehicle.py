from django.db import migrations, models

class Migration(migrations.Migration):
    dependencies = [
        ("fleet", "0003_alter_fuelentry_odometer_km"),
        ("operations", "0021_trip_vehicle_change"),
    ]

    operations = [
        migrations.AddField(
            model_name="fuelentry", name="vehicle",
            field=models.ForeignKey(editable=False, null=True, on_delete=models.PROTECT, to="operations.vehicle"),
        ),
        migrations.AddField(
            model_name="fatiguesurvey", name="vehicle",
            field=models.ForeignKey(editable=False, null=True, on_delete=models.PROTECT, to="operations.vehicle"),
        ),
    ]
