from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("operations", "0014_daily_dispatch_and_module_access")]

    operations = [
        migrations.AddField(
            model_name="routeschedule",
            name="override_reason",
            field=models.CharField(blank=True, max_length=500, verbose_name="motivo del cambio para el turno"),
        ),
        migrations.AddField(
            model_name="routeschedule",
            name="default_assignment",
            field=models.JSONField(blank=True, default=dict, verbose_name="asignación base al programar"),
        ),
    ]
