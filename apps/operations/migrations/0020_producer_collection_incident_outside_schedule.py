from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("operations", "0019_producer_collection_incident")]

    operations = [
        migrations.AddField(
            model_name="producercollectionincident",
            name="producer_outside_schedule",
            field=models.BooleanField(blank=True, null=True),
        ),
    ]
