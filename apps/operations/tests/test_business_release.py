from datetime import timedelta
from decimal import Decimal
from io import BytesIO
from uuid import uuid4

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from openpyxl import Workbook, load_workbook
from rest_framework.test import APIClient

from apps.operations.models import (CollectionProduct, FinancialClose, FiscalParameter, MilkReceipt,
                                    Producer, ProducerProduct, ProducerRequest, Route, RouteSchedule, Vehicle)
from apps.operations.services.bulk import HEADERS, import_workbook
from apps.operations.services.financial_close import freeze_period
from apps.operations.services.pricing import receipt_amounts
from .factories import make_user


class BusinessReleaseTests(TestCase):
    def setUp(self):
        from datetime import time
        from unittest.mock import patch
        self.today = timezone.localdate()
        now = timezone.make_aware(timezone.datetime.combine(self.today, time(13)))
        clock = patch("django.utils.timezone.now", return_value=now)
        clock.start()
        self.addCleanup(clock.stop)
        self.now = now
        self.admin = make_user(username="release-admin", role="ADMIN")
        self.driver = make_user(username="release-driver", role="DRIVER")
        self.vehicle = Vehicle.objects.create(plate="REL100", tracks_odometer=False)
        self.a = Route.objects.create(name="release a")
        self.b = Route.objects.create(name="release b")
        self.whey = CollectionProduct.objects.get(code="suero")
        self.special = CollectionProduct.objects.create(code="suero-especial", name="Suero especial", family="WHEY")
        self.producer = Producer.objects.create(name="Proveedor release", fiscal_category="SMALL")
        ProducerProduct.objects.create(producer=self.producer, product=self.whey, unit_price=1500)
        self.api = APIClient()
        self.api.force_authenticate(self.driver)
        self.client.force_login(self.admin)

    @override_settings(ACCOUNTING_NOTIFICATION_EMAILS=[])
    def test_requests_are_registered_and_approved_without_email(self):
        response = self.api.post(reverse("api-v1:producer-request-list"), {
            "external_id": str(uuid4()), "fiscal_category": "SMALL", "name": "Alta release",
            "requested_products": ["suero"],
        }, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        item = ProducerRequest.objects.get()
        self.assertEqual(item.review_status, "PENDING")
        endpoint = reverse("operations:producer_request_detail", args=[item.pk])
        self.assertEqual(self.client.get(endpoint).status_code, 200)
        self.assertEqual(self.client.post(endpoint, {"review_status": "APPROVED", "reason": "Solicitud revisada"}).status_code, 302)
        item.refresh_from_db()
        self.assertEqual(item.review_status, "APPROVED")
        self.assertTrue(item.resolved_producer.products.filter(pk=self.whey.pk).exists())
        self.assertEqual(self.client.post(endpoint, {"review_status": "APPROVED", "reason": "Solicitud revisada"}).status_code, 200)
        self.assertEqual(Producer.objects.filter(name="Alta release").count(), 1)

    def test_producer_xlsx_cell_and_atomic_rollback(self):
        book = Workbook()
        book.active.title = "Productores"
        book.active.append(HEADERS["producers"])
        book.active.append(["CC", "541", "Válido"])
        book.active.append(["CC", "542", "Error", "", "", "", "", "", "", "", "no-existe"])
        output = BytesIO()
        book.save(output)
        output.seek(0)
        created, updated, errors = import_workbook(output, "producers", self.admin)
        self.assertEqual((created, updated), (0, 0))
        self.assertIn("Fila 3 · columna K", errors[0])
        self.assertFalse(Producer.objects.filter(document_number="541").exists())

    def test_am_pm_no_mileage_multiroute_whey_arrival_and_export(self):
        import json
        assignment = {"driver": str(self.driver.pk), "vehicle": str(self.vehicle.pk),
                      "routes": [str(self.a.pk), str(self.b.pk)], "producers": [str(self.producer.pk)],
                      "producer_routes": {str(self.producer.pk): str(self.b.pk)},
                      "collection_type": "WHEY", "shift": "DAY"}
        planned = self.client.post(reverse("operations:schedule_create"), {
            "date": self.today.isoformat(), "assignments": json.dumps([assignment, {**assignment, "shift": "NIGHT"}]),
        })
        self.assertEqual(planned.status_code, 302, getattr(planned, "context", None))
        am, pm = [RouteSchedule.objects.get(shift=shift) for shift in ("DAY", "NIGHT")]
        self.assertEqual(am.routes.count(), 2)
        check = self.api.post(reverse("api-v1:vehicle-inspection-list"), {
            "external_id": str(uuid4()), "vehicle": str(self.vehicle.pk), "safe_to_operate": True,
            **{key: "ISSUE" if key == "lights" else "OK" for key in ("brakes", "tires", "lights", "fluids", "tank_hygiene", "documents", "safety_kit")},
            "observations": "Novedad registrada sin bloqueo crítico",
        }, format="json")
        self.assertEqual(check.status_code, 201, check.data)
        self.assertIsNone(check.data["odometer_km"])
        def open_shift(plan):
            return self.api.post(reverse("api-v1:route-trip-list"), {
                "route": str(self.a.pk), "vehicle": str(self.vehicle.pk), "schedule": str(plan.pk), "inspection": check.data["id"],
            }, format="json")
        self.assertContains(open_shift(pm), "Cierre y sincronice el turno AM", status_code=400)
        opened = open_shift(am)
        self.assertEqual(opened.status_code, 201, opened.data)
        self.assertEqual(opened.data["shift_label"], "Turno AM")
        for _ in range(2):
            saved = self.api.post(reverse("api-v1:receipt-list"), {
                "external_id": str(uuid4()), "producer": str(self.producer.pk), "product": str(self.special.pk),
                "route": str(self.b.pk), "vehicle": str(self.vehicle.pk), "collected_at": self.now.isoformat(), "liters": "10",
            }, format="json")
            self.assertEqual(saved.status_code, 201, saved.data)
        from apps.fleet.models import FuelEntry
        from apps.fleet.tests import photo
        fuel = {"external_id": str(uuid4()), "trip": opened.data["id"], "fueled_at": self.now.isoformat(),
                "gallons": "10", "total_price": "50000", "full_tank": True, "fuel_photo": photo(), "invoice_photo": photo()}
        fuel_response = self.api.post(reverse("api-v1:fuel-entry-list"), fuel, format="json")
        self.assertEqual(fuel_response.status_code, 201, fuel_response.data)
        self.assertIsNone(FuelEntry.objects.get().odometer_km)
        arrived = self.api.post(reverse("api-v1:route-trip-arrival", args=[opened.data["id"]]), {}, format="json")
        self.assertEqual(arrived.status_code, 200, arrived.data)
        self.assertIsNotNone(arrived.data["arrived_at"])
        self.assertEqual(self.api.post(reverse("api-v1:route-trip-close", args=[opened.data["id"]])).status_code, 200)
        opened_pm = open_shift(pm)
        self.assertEqual(opened_pm.status_code, 201, opened_pm.data)
        self.assertEqual(str(opened_pm.data["inspection"]), check.data["id"])
        self.assertEqual(MilkReceipt.objects.filter(route=self.b, product=self.special).count(), 2)
        export = self.client.get(reverse("operations:inspection_excel"))
        self.assertEqual(export.status_code, 200)
        self.assertIn("Turno AM", str(list(load_workbook(BytesIO(export.content)).active.values)))
        self.assertEqual(self.client.get(reverse("operations:schedule_list"), {"date": self.today, "producer": self.producer.pk}).status_code, 200)

    def test_rate_exception_dashboard_and_closed_xlsx_are_consistent(self):
        from apps.operations.models import PricePeriod
        from apps.operations.services.documents import create_receipt
        tax = FiscalParameter.objects.create(name="Retención de prueba", rate=Decimal("2.5"))
        self.producer.deductions.add(tax)
        prior = self.now - timedelta(days=5)
        span = self.client.post(reverse("operations:finance_periods"), {"name": "Prueba", "start": prior.date(), "end": prior.date()})
        self.assertEqual(span.status_code, 302)
        period = PricePeriod.objects.get()
        url = reverse("operations:finance_period", args=[period.pk])
        receipt = create_receipt(user=self.admin, producer=self.producer, vehicle=self.vehicle,
                                 product=self.whey, collected_at=prior, liters=Decimal(400))
        common = {"producer": self.producer.pk, "product": self.whey.pk, "start": period.start, "end": period.end, "reason": "Precio convenido"}
        self.assertEqual(self.client.post(url, {**common, "price": 1000}).status_code, 302)
        self.assertEqual(self.client.post(url, {**common, "price": 1500, "exceptional": "on"}).status_code, 302)
        self.assertEqual(receipt_amounts(receipt)["deductions"], Decimal("15000"))
        close = freeze_period(period, self.admin)
        self.assertEqual(Decimal(close.snapshot["totals"]["net"]), Decimal("585000"))
        self.assertEqual(self.client.post(url, {**common, "price": 2100}).status_code, 200)
        FiscalParameter.objects.filter(pk=tax.pk).update(rate=60)
        self.assertEqual(FinancialClose.objects.get().snapshot, close.snapshot)
        book = load_workbook(BytesIO(self.client.get(url, {"export": "xlsx"}).content))
        self.assertEqual(book["Resumen"]["J2"].value, 585000)
