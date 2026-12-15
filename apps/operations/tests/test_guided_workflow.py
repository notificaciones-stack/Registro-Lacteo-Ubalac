import io
from datetime import timedelta
from django.contrib import admin
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.test import TestCase, RequestFactory
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook
from apps.accounts.models import User
from apps.dashboard.reports import report_data
from apps.operations.assignments import assigned_producers
from apps.operations.forms import ProducerForm, VehicleForm
from apps.operations.models import CollectionProduct, DriverProfile, MilkReceipt, Producer, ProducerProduct, Route, RouteTrip, Vehicle
from apps.operations.services import create_receipt
from apps.operations.services.bulk import export_workbook, import_workbook
from .factories import make_user, make_vehicle, make_producer


class GuidedWorkflowTests(TestCase):
    def setUp(self):
        self.admin = make_user(username='root', is_superuser=True)
        self.driver = make_user(username='driver', role=User.Role.DRIVER)
        self.route = Route.objects.create(name='NORTE')
        self.vehicle = make_vehicle()
        self.vehicle.driver, self.vehicle.route = self.driver, self.route
        self.vehicle.save()
        self.profile = DriverProfile.objects.create(user=self.driver, document_number='123', phone='300123')
        self.profile.routes.add(self.route)
        self.milk = CollectionProduct.objects.get(code='leche')
        self.whey = CollectionProduct.objects.get(code='suero')

    def form(self, **extra):
        return ProducerForm({'fiscal_category': 'SMALL', 'name': 'Nuevo', 'products': [str(self.milk.pk)], f'price_{self.milk.pk}': '1500', **extra}, user=self.admin)

    def test_producer_form_has_no_route_driver_or_vehicle_assignment(self):
        form = self.form()
        self.assertTrue(form.is_valid(), form.errors)
        producer = form.save()
        self.assertNotIn("assigned_driver", form.fields)
        self.assertNotIn("assigned_route", form.fields)
        self.assertNotIn("assigned_vehicle", form.fields)
        self.assertFalse(hasattr(producer, "assigned_route"))
        self.assertIn(producer, assigned_producers(self.driver))

    def test_driver_profile_producer_filter_is_independent_of_routes(self):
        other = make_user(username='other', role=User.Role.DRIVER)
        other_profile = DriverProfile.objects.create(user=other)
        other_profile.producers.add(Producer.objects.create(name="Otro productor"))
        form = self.form()
        self.assertTrue(form.is_valid(), form.errors)
        producer = form.save()
        self.assertNotIn(producer, assigned_producers(other))

    def test_vehicle_form_fills_driver_identity(self):
        form = VehicleForm({'plate': 'NEW123', 'driver': str(self.driver.pk)})
        self.assertTrue(form.is_valid(), form.errors)
        vehicle = form.save()
        self.assertEqual(vehicle.driver_name, 'driver')
        self.assertEqual(vehicle.driver_document, '123')
        self.assertEqual(vehicle.driver_phone, '300123')
        self.assertEqual(vehicle.route, self.route)

    def test_excel_round_trip_has_no_producer_route_assignment_columns(self):
        form = self.form()
        self.assertTrue(form.is_valid(), form.errors)
        form.save()
        response = export_workbook('producers')
        created, updated, errors = import_workbook(io.BytesIO(response.content), 'producers', self.admin)
        self.assertEqual((created, updated, errors), (0, 1, []))
        sheet = load_workbook(io.BytesIO(response.content), read_only=True)["Productores"]
        headers = [sheet.cell(1, column).value for column in range(1, sheet.max_column + 1)]
        self.assertNotIn("Usuario conductor asignado", headers)
        self.assertNotIn("Ruta asignada", headers)
        self.assertNotIn("Placa asignada", headers)

    def test_mixed_trip_review_does_not_void_other_product(self):
        producer = make_producer()
        for product in (self.milk, self.whey):
            ProducerProduct.objects.create(producer=producer, product=product, unit_price='1000')
        trip = RouteTrip.objects.create(driver=self.driver, vehicle=self.vehicle, route=self.route, product=self.milk, started_at=timezone.now() - timedelta(minutes=1))
        def collect(product):
            return create_receipt(user=self.driver, producer=producer, vehicle=self.vehicle, product=product, collected_at=timezone.now(), liters='10')
        milk, whey, repeated = collect(self.milk), collect(self.whey), collect(self.milk)
        self.assertEqual(whey.trip_id, trip.pk)
        self.client.force_login(self.admin)
        alerts = self.client.get(reverse('operations:duplicate_alerts'))
        self.assertEqual(len(alerts.context['alerts']), 1)
        self.assertEqual(alerts.context['alerts'][0]['product_id'], self.milk.pk)
        url = reverse('operations:duplicate_review_product', args=[trip.pk, producer.pk, self.milk.pk])
        self.assertEqual(self.client.post(url, {'selected_id': str(milk.pk), 'reason': 'Captura duplicada de leche'}).status_code, 302)
        whey.refresh_from_db(); repeated.refresh_from_db()
        self.assertEqual(whey.status, 'CONFIRMED')
        self.assertEqual(repeated.status, 'VOIDED')
        data = report_data({'start': timezone.localdate(), 'end': timezone.localdate(), 'product': self.whey})
        self.assertEqual(data['total_liters'], 10)
        self.assertIn(trip, data['trips'])

    def test_driver_cannot_capture_unassigned_product(self):
        producer = make_producer()
        ProducerProduct.objects.create(producer=producer, product=self.whey, unit_price='300')
        self.profile.products.add(self.milk)
        RouteTrip.objects.create(driver=self.driver, vehicle=self.vehicle, route=self.route, product=self.milk)
        with self.assertRaises(ValidationError):
            create_receipt(user=self.driver, producer=producer, vehicle=self.vehicle, product=self.whey, collected_at=timezone.now(), liters='1')

    def test_superuser_delete_covers_other_registered_models(self):
        group = Group.objects.create(name='Prueba')
        model_admin = admin.site._registry[Group]
        request = RequestFactory().get('/')
        request.user = self.admin
        self.assertTrue(model_admin.has_delete_permission(request, group))
        model_admin.delete_model(request, group)
        self.assertFalse(Group.objects.filter(pk=group.pk).exists())
        request.user = self.driver
        self.assertFalse(model_admin.has_delete_permission(request))
