from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("fleet", "0005_backfill_record_vehicle")]
    operations = [
        migrations.AlterField(
            model_name="fuelentry", name="vehicle",
            field=models.ForeignKey(editable=False, on_delete=models.PROTECT, to="operations.vehicle"),
        ),
        migrations.AlterField(
            model_name="fatiguesurvey", name="vehicle",
            field=models.ForeignKey(editable=False, on_delete=models.PROTECT, to="operations.vehicle"),
        ),
    ]
