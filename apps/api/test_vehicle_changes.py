from datetime import datetime, timedelta
from unittest.mock import patch
from uuid import uuid4

from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.fleet.tests import photo
from apps.operations.models import CollectionProduct, MilkReceipt, Producer, ProducerCollectionIncident, Route, RouteTrip, TripVehicleChange, Vehicle
from apps.operations.services.collection_incidents import approve_collection_incident
from apps.operations.tests.factories import make_inspection, make_producer, make_schedule, make_user, make_vehicle


class VehicleChangeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.driver = make_user(username="conductor", role=User.Role.DRIVER)
        cls.other = make_user(username="otro-conductor", role=User.Role.DRIVER)
        cls.admin = make_user()
        cls.route = Route.objects.create(name="Ruta de prueba varado")
        cls.original = make_vehicle()
        cls.replacement = Vehicle.objects.create(plate="REP456")
        cls.busy = Vehicle.objects.create(plate="BUS789")
        cls.inactive = Vehicle.objects.create(plate="INA101", active=False)
        cls.producer = make_producer()
        cls.outside = Producer.objects.create(name="Finca fuera de ruta")
        cls.milk = CollectionProduct.objects.get(code="leche")
        cls.now = datetime.fromisoformat("2026-12-01T12:00:00-05:00")
        with patch("django.utils.timezone.now", return_value=cls.now):
            inspection = make_inspection(cls.driver, cls.original)
            schedule = make_schedule(cls.driver, cls.route, cls.original, cls.producer)
            cls.trip = RouteTrip.objects.create(
                driver=cls.driver, route=cls.route, vehicle=cls.original, schedule=schedule, inspection=inspection,
                product=cls.milk, started_at=cls.now - timedelta(hours=1),
            )
            RouteTrip.objects.create(
                driver=cls.other, route=cls.route, vehicle=cls.busy, started_at=cls.now - timedelta(hours=1),
            )

    def setUp(self):
        clock = patch("django.utils.timezone.now", return_value=self.now)
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        self.api = APIClient()
        self.api.force_authenticate(self.driver)
        self.endpoint = reverse("api-v1:route-trip-vehicle-changes", args=[self.trip.pk])

    def inspect(self, *, apt=True):
        values = {
            key: "OK" for key in ("brakes", "tires", "lights", "fluids", "tank_hygiene", "documents", "safety_kit")
        }
        response = self.api.post(reverse("api-v1:vehicle-inspection-list"), {
            **values, "external_id": str(uuid4()), "vehicle": str(self.replacement.pk), "odometer_km": 90,
            "safe_to_operate": apt, "replacement_trip": str(self.trip.pk),
        }, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        return response.data["id"]

    def payload(self, inspection):
        return {
            "external_id": str(uuid4()), "expected_revision": 0, "replacement": str(self.replacement.pk),
            "inspection_id": inspection, "reason": "Avería en el sistema de arranque",
        }

    def test_report_is_idempotent_and_requires_owned_trip_idle_vehicle_and_latest_apt_inspection(self):
        self.api.force_authenticate(self.other)
        self.assertEqual(self.api.get(self.endpoint).status_code, 404)
        self.assertEqual(self.api.post(self.endpoint, {}, format="json").status_code, 404)
        self.api.force_authenticate(self.driver)
        options = self.api.get(self.endpoint)
        self.assertEqual(options.status_code, 200, options.data)
        self.assertEqual([item["plate"] for item in options.data["available_vehicles"]], [self.replacement.plate])
        self.assertNotIn("driver_document", options.data["available_vehicles"][0])

        payload = self.payload(self.inspect(apt=False))
        self.assertEqual(self.api.post(self.endpoint, payload, format="json").status_code, 400)
        self.clock.return_value = self.now + timedelta(seconds=1)
        payload["inspection_id"] = self.inspect()
        busy = {**payload, "replacement": str(self.busy.pk)}
        self.assertEqual(self.api.post(self.endpoint, busy, format="json").status_code, 409)
        saved = self.api.post(self.endpoint, payload, format="json")
        self.assertEqual(saved.status_code, 201, saved.data)
        retry = self.api.post(self.endpoint, payload, format="json")
        self.assertEqual(retry.status_code, 200, retry.data)
        self.assertEqual(retry.data, saved.data)
        self.assertEqual(self.api.post(self.endpoint, {**payload, "reason": "Otro motivo"}, format="json").status_code, 409)
        self.assertEqual(self.api.post(self.endpoint, {**payload, "external_id": str(uuid4())}, format="json").status_code, 409)
        self.assertEqual(TripVehicleChange.objects.count(), 1)
        self.assertEqual(self.api.get(self.endpoint).data["history"][0]["previous_plate"], self.original.plate)
        self.trip.refresh_from_db()
        self.assertEqual(self.trip.vehicle_id, self.replacement.pk)
        self.assertEqual(self.trip.schedule.vehicle_id, self.original.pk)
        self.assertEqual(self.trip.vehicle_revision, 1)

        self.client.force_login(self.admin)
        report = self.client.get(reverse("operations:trip_list"))
        self.assertContains(report, payload["reason"])
        self.assertContains(report, f"{self.original.plate} → {self.replacement.plate}")

    def test_late_receipts_and_pending_approvals_keep_the_historical_plate(self):
        saved = self.api.post(self.endpoint, self.payload(self.inspect()), format="json")
        self.assertEqual(saved.status_code, 201, saved.data)
        Vehicle.objects.filter(pk=self.original.pk).update(active=False)
        before = self.now - timedelta(minutes=2)
        after = self.now + timedelta(minutes=2)
        self.clock.return_value = self.now + timedelta(minutes=3)
        base = {"producer": str(self.producer.pk), "product": str(self.milk.pk), "liters": "12"}
        endpoint = reverse("api-v1:receipt-list")
        for moment, vehicle in ((before, self.original), (after, self.replacement)):
            result = self.api.post(endpoint, {
                **base, "external_id": str(uuid4()), "vehicle": str(vehicle.pk), "collected_at": moment.isoformat(),
            }, format="json")
            self.assertEqual(result.status_code, 201, result.data)
            self.assertEqual(result.data["vehicle_plate"], vehicle.plate)
            self.assertEqual(result.data["trip"], self.trip.pk)
        wrong = self.api.post(endpoint, {
            **base, "external_id": str(uuid4()), "vehicle": str(self.replacement.pk), "collected_at": before.isoformat(),
        }, format="json")
        self.assertEqual(wrong.status_code, 400)

        capture = {
            **base, "external_id": str(uuid4()), "producer": str(self.outside.pk), "trip": str(self.trip.pk),
            "vehicle": str(self.original.pk), "collected_at": before.isoformat(),
        }
        incident_endpoint = reverse("api-v1:producer-request-collection")
        result = self.api.post(incident_endpoint, capture, format="json")
        self.assertEqual(result.status_code, 201, result.data)
        self.assertEqual(result.data["collection"]["vehicle_plate"], self.original.plate)
        incident = ProducerCollectionIncident.objects.get(request_id=result.data["id"])
        receipt = approve_collection_incident(incident, reviewer=self.admin, request=None)
        self.assertEqual(receipt.vehicle_id, self.original.pk)
        self.assertEqual(MilkReceipt.objects.filter(trip=self.trip).count(), 3)

    def test_fleet_history_and_arrival_use_the_correct_vehicle_readings(self):
        saved = self.api.post(self.endpoint, self.payload(self.inspect()), format="json")
        self.assertEqual(saved.status_code, 201, saved.data)
        before = self.now - timedelta(minutes=2)
        after = self.now + timedelta(minutes=2)
        self.clock.return_value = self.now + timedelta(minutes=3)
        endpoint = reverse("api-v1:fuel-entry-list")
        image = photo()
        for moment, vehicle, km in ((before, self.original, 99000), (after, self.replacement, 100)):
            item = self.api.post(endpoint, {
                "external_id": str(uuid4()), "trip": str(self.trip.pk), "vehicle": str(vehicle.pk),
                "fueled_at": moment.isoformat(), "gallons": "8", "total_price": "20000", "odometer_km": km,
                "fuel_photo": image, "invoice_photo": image, "full_tank": True,
            }, format="json")
            self.assertEqual(item.status_code, 201, item.data)
            self.assertEqual(item.data["vehicle_plate"], vehicle.plate)
        arrival = reverse("api-v1:route-trip-arrival", args=[self.trip.pk])
        self.assertEqual(self.api.post(arrival, {"odometer_km": 99500, "vehicle_revision": 0}, format="json").status_code, 400)
        confirmed = self.api.post(arrival, {"odometer_km": 110, "vehicle_revision": 1}, format="json")
        self.assertEqual(confirmed.status_code, 200, confirmed.data)
        fatigue = self.api.post(reverse("api-v1:fatigue-survey-list"), {
            "external_id": str(uuid4()), "trip": str(self.trip.pk), "recorded_at": after.isoformat(),
            "vehicle": str(self.replacement.pk), "sleep_hours": 7, "sleepy": False, "rested": True,
            "fatigue": False, "commitment": True,
        }, format="json")
        self.assertEqual(fatigue.status_code, 201, fatigue.data)
        self.assertEqual(fatigue.data["vehicle_plate"], self.replacement.plate)
        self.assertEqual(self.api.get(self.endpoint).data["available_vehicles"], [])
