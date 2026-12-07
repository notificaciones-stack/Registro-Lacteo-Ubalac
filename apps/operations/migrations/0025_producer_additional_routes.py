from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("operations", "0024_weighbridgerecord_measured_liters_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="producer",
            name="additional_routes",
            field=models.ManyToManyField(blank=True, related_name="additional_producers", to="operations.route"),
        ),
    ]
