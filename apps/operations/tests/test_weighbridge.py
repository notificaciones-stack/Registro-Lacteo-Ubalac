from decimal import Decimal
from datetime import timedelta

from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import User
from apps.dashboard.reports import report_data
from apps.operations.models import CollectionProduct, Route, RouteTrip, WeighbridgeRecord
from apps.operations.services import create_receipt
from apps.operations.services.weighbridge import reopen_weighbridge, save_weighbridge_draft, validate_weighbridge
from .factories import make_producer, make_user, make_vehicle


class WeighbridgeTests(TestCase):
    def setUp(self):
        from datetime import datetime, time
        from unittest.mock import patch
        now = timezone.make_aware(datetime.combine(timezone.localdate(), time(13)))
        clock = patch("django.utils.timezone.now", return_value=now)
        clock.start()
        self.addCleanup(clock.stop)
        self.admin = make_user(username="admin-scale", role=User.Role.ADMIN)
        self.lab = make_user(username="lab-scale", role=User.Role.LABORATORY)
        self.driver = make_user(username="driver-scale", role=User.Role.DRIVER)
        self.route = Route.objects.create(name="Báscula norte")
        self.vehicle = make_vehicle()
        self.vehicle.driver = self.driver
        self.vehicle.route = self.route
        self.vehicle.save()
        self.producer = make_producer()
        now = timezone.now()
        self.trip = RouteTrip.objects.create(route=self.route, vehicle=self.vehicle, driver=self.driver, started_at=now - timedelta(minutes=30))
        self.receipt = create_receipt(user=self.driver, producer=self.producer, vehicle=self.vehicle, collected_at=now - timedelta(minutes=20), liters="950.00")
        self.trip.ended_at = now
        self.trip.save(update_fields=["ended_at", "updated_at"])

    def draft(self):
        return save_weighbridge_draft(
            trip=self.trip,
            values={"measured_liters": Decimal("1000.00"), "density_kg_l": Decimal("1.0300"), "weighed_at": timezone.now(), "scale_ticket": "BAS-001", "tolerance_percent": Decimal("0.500"), "laboratory_notes": "Muestra conforme"},
            user=self.lab,
        )

    def test_save_automatically_validates_and_reports_use_actual_milk_liters(self):
        record = self.draft()
        self.assertEqual(record.actual_liters, Decimal("1000.00"))
        self.assertEqual(record.variance_liters, Decimal("50.00"))
        self.assertEqual(record.result, WeighbridgeRecord.Result.GAIN)
        self.assertEqual(record.revisions.count(), 1)
        self.assertEqual(record.revisions.get().density_kg_l, Decimal("1.0300"))
        validate_weighbridge(record=record, user=self.lab)
        self.assertEqual(record.revisions.count(), 1)
        data = report_data({"start": timezone.localdate(), "end": timezone.localdate()})
        self.assertEqual(data["total_liters"], Decimal("1000.00"))
        self.assertEqual(data["operational_liters"], Decimal("950"))
        self.assertEqual(data["producer_rank"][0]["liters"], Decimal("1000.00"))
        self.assertEqual(data["weighbridge_count"], 1)
        self.client.force_login(self.lab)
        page = self.client.get(reverse("operations:weighbridge_record", kwargs={"trip_id": self.trip.pk}))
        self.assertContains(page, "Litros reales")
        self.assertContains(page, "1000,00")
        self.assertContains(page, "Ficha técnica del recorrido")
        self.assertContains(page, "Leche recolectada")
        self.assertContains(page, "Sobrante informativo")
        self.assertContains(page, "no bloquea la aprobación")
        self.assertContains(page, "1.0300")
        self.assertNotContains(page, "Peso bruto")
        self.assertNotContains(page, "Tara")

    def test_form_save_incorporates_liters_without_separate_validation(self):
        self.client.force_login(self.lab)
        response = self.client.post(
            reverse("operations:weighbridge_record", kwargs={"trip_id": self.trip.pk}),
            {
                "measured_liters": "1000.00",
                "density_kg_l": "1.0300",
                "weighed_at": timezone.localtime().strftime("%Y-%m-%dT%H:%M"),
                "scale_ticket": "BAS-002",
                "tolerance_percent": "0.500",
                "laboratory_notes": "Muestra conforme",
            },
        )
        self.assertEqual(response.status_code, 302)
        record = WeighbridgeRecord.objects.get(trip=self.trip)
        self.assertEqual(record.status, WeighbridgeRecord.Status.VALIDATED)
        self.assertEqual(record.actual_liters, Decimal("1000.00"))
        self.assertEqual(record.density_kg_l, Decimal("1.0300"))
        validation_response = self.client.post(reverse("operations:weighbridge_validate", kwargs={"pk": record.pk}))
        self.assertEqual(validation_response.status_code, 302)
        self.assertEqual(record.revisions.count(), 1)
        page = self.client.get(reverse("operations:weighbridge_record", kwargs={"trip_id": self.trip.pk}))
        self.assertContains(page, "Motivo de corrección")
        correction = self.client.post(
            reverse("operations:weighbridge_record", kwargs={"trip_id": self.trip.pk}),
            {
                "measured_liters": "980.00",
                "weighed_at": timezone.localtime().strftime("%Y-%m-%dT%H:%M"),
                "scale_ticket": "BAS-002",
                "tolerance_percent": "0.500",
                "laboratory_notes": "Muestra corregida",
                "correction_reason": "Error digitado",
            },
        )
        self.assertEqual(correction.status_code, 302)
        record.refresh_from_db()
        self.assertEqual(record.actual_liters, Decimal("980.00"))
        self.assertEqual(record.revisions.get(revision_number=2).correction_reason, "Error digitado")

    def test_correction_requires_reason_and_preserves_revision(self):
        record = self.draft()
        with self.assertRaises(PermissionDenied):
            reopen_weighbridge(record=record, user=self.lab, reason="Error del tiquete")
        with self.assertRaisesMessage(ValidationError, "motivo de corrección"):
            save_weighbridge_draft(
                trip=self.trip,
                values={"measured_liters": Decimal("950.00"), "weighed_at": timezone.now(), "scale_ticket": "BAS-001", "tolerance_percent": Decimal("0.500"), "laboratory_notes": "Muestra conforme"},
                user=self.lab,
            )
        record = save_weighbridge_draft(
            trip=self.trip,
            values={"measured_liters": Decimal("950.00"), "weighed_at": timezone.now(), "scale_ticket": "BAS-001", "tolerance_percent": Decimal("0.500"), "laboratory_notes": "Muestra conforme", "correction_reason": "Error de digitación"},
            user=self.lab,
        )
        record.refresh_from_db()
        self.assertEqual(record.actual_liters, Decimal("950.00"))
        self.assertEqual(record.status, WeighbridgeRecord.Status.VALIDATED)
        self.assertEqual(record.revisions.count(), 2)
        self.assertEqual(record.revisions.get(revision_number=1).actual_liters, Decimal("1000.00"))
        self.assertEqual(record.revisions.get(revision_number=2).correction_reason, "Error de digitación")

    def test_whey_is_not_adjusted_by_milk_weighbridge_and_dashboard_uses_real_total(self):
        whey = CollectionProduct.objects.get(code="suero")
        self.producer.products.add(whey)
        create_receipt(
            user=self.driver, producer=self.producer, vehicle=self.vehicle, product=whey,
            collected_at=self.trip.started_at + timedelta(minutes=10), liters="20.00",
        )
        self.draft()
        data = report_data({"start": timezone.localdate(), "end": timezone.localdate()})
        self.assertEqual(data["total_liters"], Decimal("1020.00"))
        self.assertEqual(data["operational_liters"], Decimal("970.00"))
        self.client.force_login(self.lab)
        dashboard = self.client.get(reverse("dashboard:index"))
        self.assertEqual(dashboard.context["month_liters"].quantize(Decimal("0.01")), Decimal("1020.00"))

    def test_permissions_and_open_trip_are_rejected(self):
        self.client.force_login(self.driver)
        self.assertEqual(self.client.get(reverse("operations:weighbridge_list")).status_code, 403)
        self.client.force_login(self.lab)
        self.assertEqual(self.client.get(reverse("operations:weighbridge_list")).status_code, 200)
        self.trip.ended_at = None
        self.trip.save(update_fields=["ended_at", "updated_at"])
        with self.assertRaises(ValidationError):
            self.draft()

    def test_duplicate_receipts_must_be_resolved_before_validation(self):
        create_receipt(user=self.driver, producer=self.producer, vehicle=self.vehicle, collected_at=self.trip.started_at + timedelta(minutes=5), liters="10.00")
        with self.assertRaisesMessage(ValidationError, "recibidos repetidos"):
            self.draft()

    def test_new_receipt_cannot_change_a_validated_trip(self):
        self.draft()
        with self.assertRaisesMessage(ValidationError, "ya validó"):
            create_receipt(user=self.driver, producer=self.producer, vehicle=self.vehicle, collected_at=self.trip.started_at + timedelta(minutes=1), liters="5.00")
