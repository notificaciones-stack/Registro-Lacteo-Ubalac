from datetime import timedelta
from uuid import uuid4

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.operations.models import CollectionProduct, MilkReceipt, PricePeriod, Producer, ProducerProduct, ProducerRequest, Route, RouteTrip
from apps.operations.tests.factories import make_producer, make_schedule, make_user, make_vehicle


class CollectionIncidentTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.driver = make_user(username="driver-collection", role=User.Role.DRIVER)
        cls.other_driver = make_user(username="driver-other", role=User.Role.DRIVER)
        cls.admin = make_user()
        cls.route = Route.objects.create(name="Ruta del conductor")
        cls.other_route = Route.objects.create(name="Otra ruta")
        cls.vehicle = make_vehicle()
        cls.assigned = make_producer()
        cls.outside = Producer.objects.create(name="Afuera primero en alfabeto")
        Producer.objects.create(name="Inactivo", active=False)
        cls.milk = CollectionProduct.objects.get(code="leche")
        plan = make_schedule(cls.driver, cls.route, cls.vehicle, cls.assigned)
        cls.capture_at = timezone.now() - timedelta(minutes=10)
        cls.trip = RouteTrip.objects.create(driver=cls.driver, route=cls.route, vehicle=cls.vehicle, schedule=plan,
                                           product=cls.milk, started_at=cls.capture_at - timedelta(minutes=10),
                                           ended_at=cls.capture_at + timedelta(minutes=2))

    def setUp(self):
        self.api = APIClient()
        self.api.force_authenticate(self.driver)
        self.catalog = reverse("api-v1:producer-collection")
        self.endpoint = reverse("api-v1:producer-request-collection")
        self.payload = {
            "external_id": str(uuid4()), "producer": str(self.outside.pk), "trip": str(self.trip.pk),
            "product": str(self.milk.pk), "collected_at": self.capture_at.isoformat(), "liters": "28.50",
            "observations": "Visita fuera del recorrido", "support_number": "GU-1",
        }

    def test_catalog_prioritizes_assigned_searches_and_requires_own_trip(self):
        response = self.api.get(self.catalog, {"trip": self.trip.pk, "ordering": "name"})
        self.assertEqual(response.status_code, 200, response.data)
        items = response.data["results"]
        self.assertEqual([item["id"] for item in items], [str(self.assigned.pk), str(self.outside.pk)])
        self.assertFalse(items[0]["requires_review"])
        self.assertTrue(items[1]["requires_review"])
        self.assertEqual(items[0]["assigned_route"], str(self.route.pk))
        self.assertEqual(items[0]["assigned_routes"], [str(self.route.pk)])
        self.assertIsNone(items[1]["assigned_route"])
        self.assertEqual(items[1]["assigned_routes"], [])
        self.assertNotIn("document_number", items[1])
        search = self.api.get(self.catalog, {"trip": self.trip.pk, "search": "Afuera"})
        self.assertEqual(search.data["count"], 1)
        self.assertEqual(self.api.get(self.catalog).status_code, 400)
        self.api.force_authenticate(self.other_driver)
        self.assertEqual(self.api.get(self.catalog, {"trip": self.trip.pk}).status_code, 404)

    def test_complete_directory_includes_inactive_and_keeps_own_trip_boundary(self):
        response = self.api.get(self.catalog, {"scope": "directory", "include_inactive": 1, "page_size": 1})
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["count"], 3)
        self.assertEqual(len(response.data["results"]), 1)
        self.assertIsNotNone(response.data["next"])
        inactive = self.api.get(self.catalog, {"trip": self.trip.pk, "include_inactive": 1, "search": "Inactivo"})
        self.assertEqual(inactive.data["count"], 1)
        self.assertFalse(inactive.data["results"][0]["active"])
        self.assertNotIn("document_number", inactive.data["results"][0])
        self.api.force_authenticate(self.other_driver)
        self.assertEqual(self.api.get(self.catalog, {"trip": self.trip.pk, "scope": "directory"}).status_code, 404)

    def test_catalog_exposes_active_configured_products_without_prices(self):
        whey = CollectionProduct.objects.get(code="suero")
        ProducerProduct.objects.create(producer=self.outside, product=whey, unit_price=500)
        inactive = CollectionProduct.objects.create(code="inactivo-prueba", name="Inactivo de prueba", family="WHEY", active=False)
        ProducerProduct.objects.create(producer=self.outside, product=inactive)
        response = self.api.get(self.catalog, {"trip": self.trip.pk, "include_inactive": 1})
        self.assertEqual(response.status_code, 200, response.data)
        by_name = {row["name"]: row for row in response.data["results"]}
        self.assertEqual(by_name[self.assigned.name]["product_ids"], [str(self.milk.pk)])
        self.assertEqual(by_name[self.outside.name]["product_ids"], [str(whey.pk)])
        self.assertEqual(by_name["Inactivo"]["product_ids"], [])
        self.assertNotIn("product_prices", by_name[self.outside.name])

    def test_outside_product_is_listed_captured_and_kept_on_approval(self):
        whey = CollectionProduct.objects.get(code="suero")
        config = self.api.get(reverse("api-v1:driver-configuration"))
        self.assertEqual({item["code"] for item in config.data["collection_products"]}, {"leche", "suero"})
        payload = {**self.payload, "product": str(whey.pk)}
        captured = self.api.post(self.endpoint, payload, format="json")
        self.assertEqual(captured.status_code, 201, captured.data)
        self.assertEqual(captured.data["collection"]["product_name"], whey.name)
        self.assertIs(captured.data["collection"]["producer_outside_schedule"], True)
        self.assertEqual(self.api.post(self.endpoint, payload, format="json").status_code, 200)
        request_list = reverse("api-v1:producer-request-list")
        date = timezone.localtime(self.capture_at).date()
        self.assertEqual(self.api.get(request_list, {"kind": "OUTSIDE_ROUTE", "collected_on": date}).data["count"], 1)
        self.assertEqual(self.api.get(request_list, {"kind": "OUTSIDE_ROUTE", "collected_on": date - timedelta(days=1)}).data["count"], 0)
        self.client.force_login(self.admin)
        detail = reverse("operations:producer_request_detail", args=[captured.data["id"]])
        decision = {"review_status": "APPROVED", "reason": "Se verificó el producto recolectado"}
        self.assertEqual(self.client.post(detail, decision).status_code, 302)
        self.assertEqual(MilkReceipt.objects.get().product_id, whey.pk)

    def test_outside_family_remains_under_review_when_producer_becomes_assigned(self):
        whey = CollectionProduct.objects.get(code="suero")
        ProducerProduct.objects.create(producer=self.assigned, product=self.milk)
        ProducerProduct.objects.create(producer=self.assigned, product=whey)
        payload = {**self.payload, "producer": str(self.assigned.pk), "product": str(whey.pk)}
        response = self.api.post(self.endpoint, payload, format="json")
        self.assertEqual(response.status_code, 201)
        self.assertIs(response.data["collection"]["producer_outside_schedule"], False)
        self.assertFalse(MilkReceipt.objects.exists())

    def test_portal_inboxes_show_distinct_requests_and_filter_collection_details(self):
        capture = self.api.post(self.endpoint, self.payload, format="json")
        self.assertEqual(capture.status_code, 201)
        ProducerRequest.objects.create(external_id=uuid4(), requested_by=self.driver, name="Alta de prueba")
        self.client.force_login(self.admin)
        inbox = reverse("operations:producer_requests")
        registrations = self.client.get(inbox)
        self.assertContains(registrations, "Alta de prueba")
        self.assertNotContains(registrations, self.outside.name)
        captures = self.client.get(inbox, {
            "kind": "OUTSIDE_ROUTE", "q": f"{self.driver.username} {self.vehicle.plate}",
            "product": self.milk.pk, "date": timezone.localtime(self.capture_at).date(), "status": "PENDING",
        })
        self.assertContains(captures, self.outside.name)
        self.assertContains(captures, self.route.name)
        self.assertNotContains(captures, self.other_route.name)
        self.assertNotContains(captures, "Alta de prueba")
        detail = self.client.get(reverse("operations:producer_request_detail", args=[capture.data["id"]]))
        self.assertContains(detail, "Anular captura")
        self.assertNotContains(detail, "Vincular a un productor existente")

    def test_pending_approval_creates_exactly_one_receipt_with_original_capture(self):
        first = self.api.post(self.endpoint, self.payload, format="json")
        self.assertEqual(first.status_code, 201, first.data)
        self.assertEqual(first.data["kind"], "OUTSIDE_ROUTE")
        self.assertEqual(first.data["review_status"], "PENDING")
        self.assertIsNone(first.data["collection"]["receipt"])
        self.assertEqual(first.json()["collection"]["producer_route"], str(self.route.pk))
        self.assertFalse(MilkReceipt.objects.exists())
        self.assertEqual(self.api.post(self.endpoint, self.payload, format="json").status_code, 200)
        self.assertEqual(self.api.post(self.endpoint, {**self.payload, "liters": "2"}, format="json").status_code, 409)
        normal = self.api.post(reverse("api-v1:receipt-list"), {**self.payload, "vehicle": str(self.vehicle.pk)}, format="json")
        self.assertEqual(normal.data["code"], "COLLECTION_REQUEST_EXISTS")
        request_list = reverse("api-v1:producer-request-list")
        self.assertEqual(self.api.get(request_list).data["count"], 0)
        self.assertEqual(self.api.get(request_list, {"kind": "OUTSIDE_ROUTE"}).data["count"], 1)
        detail = reverse("api-v1:producer-request-detail", args=[first.data["id"]])
        self.api.force_authenticate(self.other_driver)
        self.assertEqual(self.api.get(detail).status_code, 404)
        self.assertEqual(self.api.post(self.endpoint, self.payload, format="json").status_code, 409)

        web_detail = reverse("operations:producer_request_detail", args=[first.data["id"]])
        self.client.force_login(self.driver)
        decision = {"review_status": "APPROVED", "reason": "Operaciones verificó la recolección"}
        self.assertEqual(self.client.post(web_detail, decision).status_code, 403)
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(web_detail), "Visita fuera del recorrido")
        self.assertEqual(self.client.post(web_detail, decision).status_code, 302)
        self.assertEqual(self.client.post(web_detail, decision).status_code, 200)
        receipt = MilkReceipt.objects.get()
        self.assertEqual(receipt.collected_by, self.driver)
        self.assertEqual(receipt.collected_at, self.capture_at)
        self.assertEqual(receipt.route, self.route)
        self.assertEqual(receipt.trip, self.trip)
        self.assertEqual(receipt.producer, self.outside)
        self.assertEqual(receipt.support_number, "GU-1")
        self.assertEqual(str(receipt.liters), "28.50")
        self.api.force_authenticate(self.driver)
        reviewed = self.api.get(detail).json()
        self.assertEqual(reviewed["review_status"], "APPROVED")
        self.assertEqual(reviewed["collection"]["receipt"], str(receipt.pk))
        self.assertEqual(self.api.get(reverse("api-v1:receipt-voucher", args=[receipt.pk])).status_code, 200)

    def test_assigned_invalid_and_rejected_captures_do_not_create_receipts(self):
        assigned = self.api.post(self.endpoint, {**self.payload, "producer": str(self.assigned.pk)}, format="json")
        self.assertEqual(assigned.data["code"], "PRODUCER_ASSIGNED")
        invalid = self.api.post(self.endpoint, {**self.payload, "collected_at": timezone.now().isoformat()}, format="json")
        self.assertEqual(invalid.status_code, 400)
        self.assertFalse(ProducerRequest.objects.exists())
        pending = self.api.post(self.endpoint, self.payload, format="json")
        self.client.force_login(self.admin)
        web_detail = reverse("operations:producer_request_detail", args=[pending.data["id"]])
        self.assertEqual(self.client.post(web_detail, {"review_status": "REJECTED", "reason": "Captura sin respaldo"}).status_code, 302)
        self.assertFalse(MilkReceipt.objects.exists())
        self.assertEqual(ProducerRequest.objects.get().review_status, "REJECTED")

    def test_approval_leaves_request_pending_when_period_is_closed(self):
        pending = self.api.post(self.endpoint, self.payload, format="json")
        self.assertEqual(pending.status_code, 201)
        day = timezone.localtime(self.capture_at).date()
        PricePeriod.objects.create(name="Cerrado", start=day, end=day, closed_at=timezone.now())
        self.client.force_login(self.admin)
        web_detail = reverse("operations:producer_request_detail", args=[pending.data["id"]])
        response = self.client.post(web_detail, {"review_status": "APPROVED", "reason": "Solicitud verificada"})
        self.assertContains(response, "ya está cerrado")
        self.assertEqual(ProducerRequest.objects.get().review_status, "PENDING")
        self.assertFalse(MilkReceipt.objects.exists())
