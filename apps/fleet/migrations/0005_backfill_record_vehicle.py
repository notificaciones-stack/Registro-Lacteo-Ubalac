from django.db import migrations
from django.db.models import OuterRef, Subquery


def preserve_record_vehicle(apps, schema_editor):
    Trip = apps.get_model("operations", "RouteTrip")
    alias = schema_editor.connection.alias
    vehicle = Trip.objects.using(alias).filter(pk=OuterRef("trip_id")).values("vehicle_id")[:1]
    for name in ("FuelEntry", "FatigueSurvey"):
        apps.get_model("fleet", name).objects.using(alias).filter(vehicle__isnull=True).update(vehicle_id=Subquery(vehicle))


class Migration(migrations.Migration):
    dependencies = [("fleet", "0004_record_vehicle")]
    operations = [migrations.RunPython(preserve_record_vehicle, migrations.RunPython.noop)]
