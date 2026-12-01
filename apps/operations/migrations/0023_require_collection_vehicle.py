from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("operations", "0022_backfill_collection_vehicle")]
    operations = [
        migrations.AlterField(
            model_name="producercollectionincident", name="vehicle",
            field=models.ForeignKey(editable=False, on_delete=models.PROTECT, to="operations.vehicle"),
        ),
    ]
