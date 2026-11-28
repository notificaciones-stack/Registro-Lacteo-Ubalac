from django.db import migrations


def classify(apps, schema_editor):
    Product = apps.get_model("operations", "CollectionProduct")
    Product.objects.filter(code__iexact="suero").update(family="WHEY")
    Product.objects.filter(code__istartswith="suero-").update(family="WHEY")
    apps.get_model("operations", "RouteTrip").objects.filter(tracks_odometer__isnull=True).update(tracks_odometer=True)


class Migration(migrations.Migration):
    dependencies = [("operations", "0017_routeschedule_producer_routes")]
    operations = [migrations.RunPython(classify, migrations.RunPython.noop)]
