from django.db import migrations
from django.db.models import OuterRef, Subquery


def preserve_collection_vehicle(apps, schema_editor):
    Incident = apps.get_model("operations", "ProducerCollectionIncident")
    Trip = apps.get_model("operations", "RouteTrip")
    alias = schema_editor.connection.alias
    vehicle = Trip.objects.using(alias).filter(pk=OuterRef("trip_id")).values("vehicle_id")[:1]
    Incident.objects.using(alias).filter(vehicle__isnull=True).update(vehicle_id=Subquery(vehicle))


class Migration(migrations.Migration):
    dependencies = [("operations", "0021_trip_vehicle_change")]
    operations = [migrations.RunPython(preserve_collection_vehicle, migrations.RunPython.noop)]
