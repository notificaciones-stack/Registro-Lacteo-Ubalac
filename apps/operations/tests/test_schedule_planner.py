import json
from base64 import b64decode
from datetime import timedelta
from io import BytesIO
from unittest.mock import patch

from django.core import mail
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from openpyxl import load_workbook

from apps.accounts.models import ModuleRule, User
from apps.auditlog.models import AuditEvent
from apps.operations.email_backend import ResendEmailBackend
from apps.operations.models import (
    CollectionProduct, DriverProfile, Notification, Producer, ProducerProduct, Route, RouteSchedule, RouteTrip, Vehicle,
)
from apps.operations.services.planning import tomorrow
from apps.operations.services.schedule_xlsx import XLSX_CONTENT_TYPE
from apps.operations.tests.factories import make_user


@override_settings(
    EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
    OPERATIONS_NOTIFICATION_EMAILS=["operations@example.test"],
    SCHEDULE_NOTIFICATION_EMAILS=["planning@example.test"],
    ACCOUNTING_NOTIFICATION_EMAILS=["accounting@example.test"],
)
class PlanningWorkflowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.supervisor = make_user(username="supervisor-planning", role=User.Role.SUPERVISOR)
        cls.lab = make_user(username="lab-planning", role=User.Role.LABORATORY)
        cls.drivers = [
            make_user(username=f"conductor-{i}", role=User.Role.DRIVER) for i in range(3)
        ]
        cls.routes = [Route.objects.create(name=f"Ruta {i}") for i in range(3)]
        cls.vehicles = [
            Vehicle.objects.create(plate=f"PLN10{i}", driver=driver, route=route)
            for i, (driver, route) in enumerate(zip(cls.drivers, cls.routes))
        ]
        cls.producers = [
            Producer.objects.create(
                name=f"Productor {i}", farm_name=f"Finca {i}", village="Vereda de prueba",
                fiscal_category=Producer.FiscalCategory.SMALL, assigned_driver=driver, assigned_route=route,
            )
            for i, (driver, route) in enumerate(zip(cls.drivers, cls.routes))
        ]
        for producer in cls.producers:
            for product in CollectionProduct.objects.filter(code__in=("leche", "suero")):
                ProducerProduct.objects.create(producer=producer, product=product)
        profile = DriverProfile.objects.create(user=cls.drivers[0])
        profile.routes.add(cls.routes[0])
        profile.producers.add(cls.producers[0])

    def setUp(self):
        self.day = tomorrow()
        self.client.force_login(self.supervisor)

    def row(self, index=0, **changes):
        return {
            "shift": "DAY", "collection_type": "MILK", "driver": str(self.drivers[index].pk),
            "vehicle": str(self.vehicles[index].pk), "route": str(self.routes[index].pk),
            "producers": [str(self.producers[index].pk)], "notes": "", **changes,
        }

    def post_plan(self, *rows, send=False, day=None):
        values = {"date": (day or self.day).isoformat(), "assignments": json.dumps(rows)}
        if send:
            values["send_email"] = "on"
        return self.client.post(reverse("operations:schedule_create"), values)

    def test_planner_starts_tomorrow_and_loads_related_choices(self):
        response = self.client.get(reverse("operations:schedule_create"), {"driver": self.drivers[0].pk})
        self.assertContains(response, "schedule-planner.js")
        self.assertContains(response, f'value="{self.day.isoformat()}"')
        self.assertContains(response, "Agregar otra asignación")
        choice = next(row for row in response.context["catalog"]["drivers"] if row["id"] == str(self.drivers[0].pk))
        self.assertNotIn("routes", choice)
        self.assertNotIn("producers", choice)
        self.assertNotIn("email", choice)

    def test_whey_plan_requires_a_whey_supplier_even_among_other_producers(self):
        ProducerProduct.objects.filter(producer=self.producers[0], product__code="suero").delete()
        invalid = self.post_plan(self.row(0, collection_type="WHEY"))
        self.assertContains(invalid, "Hay productores inactivos o sin el producto programado")
        self.assertFalse(RouteSchedule.objects.exists())
        self.assertEqual(self.post_plan(self.row(0)).status_code, 302)

    def test_vehicle_without_master_route_is_available_and_assignment_does_not_modify_it(self):
        plate = self.vehicles[0]
        Vehicle.objects.filter(pk=plate.pk).update(route=None, driver=None)
        view = self.client.get(reverse("operations:schedule_create"))
        self.assertIn(str(plate.pk), {item["id"] for item in view.context["catalog"]["vehicles"]})
        self.assertEqual(self.post_plan(self.row()).status_code, 302)
        plate.refresh_from_db()
        self.assertIsNone(plate.route_id)
        self.assertIsNone(plate.driver_id)
        self.assertEqual(RouteSchedule.objects.get().vehicle_id, plate.pk)

    def test_producer_without_master_route_can_be_searched_and_assigned(self):
        producer = Producer.objects.create(
            name="Productor sin ruta", farm_name="Finca independiente",
            fiscal_category=Producer.FiscalCategory.SMALL,
        )
        milk = CollectionProduct.objects.get(code="leche")
        ProducerProduct.objects.create(producer=producer, product=milk)

        page = self.client.get(reverse("operations:schedule_create"))
        catalog_producer = next(
            item for item in page.context["catalog"]["producers"] if item["id"] == str(producer.pk)
        )
        self.assertEqual(catalog_producer["route"], "")
        self.assertEqual(catalog_producer["route_label"], "Sin ruta")
        self.assertIn("MILK", catalog_producer["products"])
        self.assertContains(page, "sin ruta en su ficha")

        routes = [str(self.routes[0].pk), str(self.routes[1].pk)]
        response = self.post_plan(self.row(0, routes=routes, producers=[str(producer.pk)]))
        self.assertEqual(response.status_code, 302)
        schedule = RouteSchedule.objects.get()
        self.assertEqual(list(schedule.producers.all()), [producer])
        self.assertEqual(schedule.producer_routes[str(producer.pk)], routes[0])
        producer.refresh_from_db()
        self.assertIsNone(producer.assigned_route_id)

    def test_producer_assigned_to_multiple_routes_can_be_scheduled_on_either(self):
        producer = self.producers[0]
        producer.additional_routes.add(self.routes[1])
        page = self.client.get(reverse("operations:schedule_create"))
        catalog_producer = next(
            item for item in page.context["catalog"]["producers"] if item["id"] == str(producer.pk)
        )
        self.assertEqual(catalog_producer["routes"], [str(self.routes[0].pk), str(self.routes[1].pk)])

        row = self.row(0, route=str(self.routes[1].pk), routes=[str(self.routes[1].pk)])
        self.assertEqual(self.post_plan(row).status_code, 302)
        schedule = RouteSchedule.objects.get()
        self.assertEqual(schedule.producer_routes[str(producer.pk)], str(self.routes[1].pk))

    def test_create_and_edit_list_producers_by_route_independently_of_driver(self):
        same_route = Producer.objects.create(name="Productor sin conductor", assigned_route=self.routes[0])
        no_route = Producer.objects.create(name="Productor sin ruta", assigned_driver=self.drivers[2])
        inactive = Producer.objects.create(name="Productor inactivo", active=False, assigned_route=self.routes[0])
        self.assertEqual(self.post_plan(self.row(producers=[
            str(self.producers[0].pk), str(same_route.pk), str(no_route.pk),
        ])).status_code, 302)
        schedule = RouteSchedule.objects.get()
        create = self.client.get(reverse("operations:schedule_create"))
        edit = self.client.get(reverse("operations:schedule_update", args=[schedule.pk]))
        for catalog in (create.context["catalog"]["producers"], edit.context["edit_producers"]):
            producers = {item["id"]: item for item in catalog}
            self.assertEqual(producers[str(same_route.pk)]["route_label"], self.routes[0].name)
            self.assertEqual(producers[str(self.producers[0].pk)]["route"], str(self.routes[0].pk))
            self.assertEqual(producers[str(self.producers[1].pk)]["route"], str(self.routes[1].pk))
            self.assertEqual(producers[str(no_route.pk)]["route_label"], "Sin ruta")
            self.assertFalse(producers[str(inactive.pk)]["active"])
            self.assertEqual(producers[str(inactive.pk)]["products"], [])

    def test_schedule_editor_can_add_unrouted_producer_to_multiroute_plan(self):
        self.assertEqual(self.post_plan(self.row()).status_code, 302)
        schedule = RouteSchedule.objects.get()
        producer = Producer.objects.create(
            name="Productor independiente", farm_name="Finca sin ruta",
            fiscal_category=Producer.FiscalCategory.SMALL,
        )
        milk = CollectionProduct.objects.get(code="leche")
        ProducerProduct.objects.create(producer=producer, product=milk)

        response = self.client.post(
            reverse("operations:schedule_update", args=[schedule.pk]),
            {
                **self.row(0, routes=[str(self.routes[0].pk), str(self.routes[1].pk)],
                           producers=[str(self.producers[0].pk), str(producer.pk)]),
                "scheduled_date": self.day.isoformat(),
                "status": "PLANNED",
                "change_reason": "Se agrega productor sin ruta.",
            },
        )
        self.assertEqual(response.status_code, 302)
        schedule.refresh_from_db()
        self.assertEqual(set(schedule.producers.values_list("pk", flat=True)), {self.producers[0].pk, producer.pk})
        self.assertEqual(schedule.producer_routes[str(producer.pk)], str(self.routes[0].pk))
        producer.refresh_from_db()
        self.assertIsNone(producer.assigned_route_id)

    def test_programming_editor_needs_no_fleet_write_to_plan_vehicle(self):
        ModuleRule.objects.create(user=self.supervisor, module="vehicles", level="VIEW")
        plate = self.vehicles[0]
        Vehicle.objects.filter(pk=plate.pk).update(route=None)
        self.assertEqual(self.post_plan(self.row()).status_code, 302)
        plate.refresh_from_db()
        self.assertIsNone(plate.route_id)

    def test_multiroute_plan_rejects_a_producer_from_an_unselected_route(self):
        result = self.post_plan(self.row(routes=[str(r.pk) for r in self.routes[1:]]))
        self.assertContains(result, "los productores con ruta asignada deben pertenecer")
        self.assertFalse(RouteSchedule.objects.exists())

    def test_batch_email_contains_whole_date_and_exports_typed_tables(self):
        self.assertEqual(self.post_plan(self.row(2, collection_type="WHEY")).status_code, 302)
        self.assertEqual(self.post_plan(self.row(0), day=self.day - timedelta(days=1)).status_code, 302)
        with self.captureOnCommitCallbacks(execute=True):
            response = self.post_plan(
                self.row(0, routes=[str(self.routes[0].pk), str(self.routes[2].pk)], notes="=1+1", producers=[str(self.producers[0].pk), str(self.producers[2].pk)]),
                self.row(1, collection_type="WHEY", shift="NIGHT"), send=True,
            )
        self.assertRedirects(response, f'{reverse("operations:schedule_list")}?date={self.day}')
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["planning@example.test"])
        attachment = mail.outbox[0].attachments[0]
        self.assertEqual(attachment.filename, f"programacion-{self.day.isoformat()}.xlsx")
        self.assertEqual(attachment.mimetype, XLSX_CONTENT_TYPE)

        # It includes previously saved assignments and both shifts; another date is excluded.
        workbook = load_workbook(BytesIO(attachment.content))
        sheet, detail = workbook["Programación"], workbook["Productores"]
        self.assertEqual(sheet.tables["PlanTurnos"].ref, "A4:K7")
        self.assertEqual(detail.tables["ProductoresPorAsignacion"].ref, "A4:K8")
        self.assertEqual(sheet["B5"].value.date(), self.day)
        self.assertEqual(sheet["H5"].value, 2)
        self.assertEqual(sheet["K5"].value, "=1+1")
        self.assertEqual(sheet["K5"].data_type, "s")
        self.assertEqual({sheet[f"C{r}"].value for r in range(5, 8)}, {"Turno AM", "Turno PM"})
        self.assertEqual([detail[f"H{r}"].value for r in (5, 6)], ["Productor 0", "Productor 2"])
        item = Notification.objects.get()
        self.assertEqual(bytes(item.attachment_content), attachment.content)
        self.assertIsNotNone(item.sent_at)
        self.assertEqual(RouteSchedule.objects.filter(scheduled_date=self.day, history__version=1).count(), 3)
        self.assertEqual(AuditEvent.objects.filter(entity_type="operations.RouteSchedule", action="CREATE").count(), 4)

        response = self.client.get(reverse("operations:schedule_excel"))
        self.assertEqual(response["Content-Type"], XLSX_CONTENT_TYPE)
        downloaded = load_workbook(BytesIO(response.content))
        self.assertEqual(list(downloaded["Programación"].values), list(sheet.values))

    def test_client_cannot_double_book_resources_or_save_partial_batch(self):
        first = self.row()
        for resource in ("driver", "vehicle"):
            with self.subTest(resource=resource):
                response = self.post_plan(first, self.row(1, **{resource: first[resource]}), send=True)
                self.assertContains(response, "Asignación 2")
                self.assertContains(response, "Ya está reservado")
                self.assertEqual(RouteSchedule.objects.count(), 0)
                self.assertEqual(Notification.objects.count(), 0)

        self.assertEqual(self.post_plan(first).status_code, 302)
        response = self.post_plan(self.row(1), self.row(2, driver=first["driver"]))
        self.assertContains(response, "Ya está reservado")
        self.assertEqual(RouteSchedule.objects.count(), 1)
        # Cancelled rows release the reservation; night is independent from day.
        self.assertEqual(self.post_plan(self.row(shift="NIGHT")).status_code, 302)
        RouteSchedule.objects.filter(shift="DAY").update(status="CANCELLED")
        self.assertEqual(self.post_plan(first).status_code, 302)

    def test_product_specific_visits_and_alternatives_do_not_change_driver_profile(self):
        self.assertEqual(
            self.post_plan(
                self.row(0),
                self.row(1, route=str(self.routes[0].pk), collection_type="WHEY", producers=[str(self.producers[0].pk)]),
            ).status_code, 302,
        )
        route = RouteSchedule.objects.get(collection_type="WHEY")
        self.assertEqual(route.driver, self.drivers[1])
        self.assertEqual(list(route.producers.all()), [self.producers[0]])
        self.producers[0].refresh_from_db()
        self.assertEqual(self.producers[0].assigned_driver, self.drivers[0])
        response = self.client.get(reverse("operations:schedule_availability"), {"date": self.day})
        self.assertCountEqual([item["collection_type"] for item in response.json()["bookings"]], ["MILK", "WHEY"])

    def test_same_producer_can_be_visited_twice_in_the_same_shift(self):
        first = self.row()
        second = self.row(1, route=first["route"], producers=first["producers"])
        next_day = self.day + timedelta(days=1)

        self.assertEqual(self.post_plan(first, second).status_code, 302)
        self.assertEqual(self.post_plan(first, day=next_day).status_code, 302)
        self.assertEqual(self.post_plan(second, day=next_day).status_code, 302)

        for day in (self.day, next_day):
            visits = RouteSchedule.objects.filter(
                scheduled_date=day, shift="DAY", collection_type="MILK",
                route=self.routes[0], producers=self.producers[0],
            )
            self.assertCountEqual(
                visits.values_list("driver_id", flat=True), [self.drivers[0].pk, self.drivers[1].pk],
            )

    def test_malformed_and_inactive_choices_are_rejected(self):
        self.vehicles[1].active = False
        self.vehicles[1].save(update_fields=["active"])
        response = self.post_plan(self.row(0), self.row(1), send=True)
        self.assertContains(response, "inactiva o no disponible")
        self.assertContains(response, "Asignación 2")
        response = self.post_plan(self.row(0, producers={"bad": []}))
        self.assertContains(response, "revise los campos de la selección")
        self.assertFalse(RouteSchedule.objects.exists())
        self.assertFalse(Notification.objects.exists())
        response = self.client.get(reverse("operations:schedule_excel"), {"date": "no-es-fecha"})
        self.assertEqual(response.status_code, 400)

    def test_permissions_for_excel_and_publishing(self):
        excel = reverse("operations:schedule_excel")
        send = reverse("operations:schedule_email")
        availability = reverse("operations:schedule_availability")
        self.assertEqual(self.client.get(send, {"date": self.day}).status_code, 405)
        self.client.force_login(self.lab)
        self.assertEqual(self.client.get(excel).status_code, 200)
        self.assertEqual(self.client.post(send, {"date": self.day}).status_code, 403)
        self.assertEqual(self.client.get(availability, {"date": self.day}).status_code, 403)
        self.client.force_login(self.drivers[0])
        self.assertEqual(self.client.get(excel).status_code, 403)
        self.assertEqual(self.post_plan(self.row(0), send=True).status_code, 403)

    def test_failed_attachment_is_retried_and_old_snapshot_is_not_sent(self):
        with patch(
            "apps.operations.services.notifications.EmailMessage.send", side_effect=RuntimeError("correo no disponible")
        ), self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.post_plan(self.row(0), send=True).status_code, 302)
            self.assertEqual(self.post_plan(self.row(1), send=True).status_code, 302)
        old, current = Notification.objects.order_by("created_at")
        self.assertIsNotNone(old.superseded_at)
        self.assertIsNone(old.attachment_content)
        self.assertIsNone(current.sent_at)
        self.assertEqual(current.attempts, 1)

        call_command("process_notifications", verbosity=0)
        current.refresh_from_db()
        self.assertIsNotNone(current.sent_at)
        self.assertEqual(len(mail.outbox), 1)
        payload = mail.outbox[0].attachments[0].content
        self.assertEqual(load_workbook(BytesIO(payload))["Programación"].tables["PlanTurnos"].ref, "A4:K6")

    @override_settings(SCHEDULE_NOTIFICATION_EMAILS=[], OPERATIONS_NOTIFICATION_EMAILS=[])
    def test_missing_recipients_do_not_fall_back_to_accounting(self):
        with self.captureOnCommitCallbacks(execute=True):
            response = self.post_plan(self.row(0), send=True)
        self.assertEqual(response.status_code, 302)
        item = Notification.objects.get()
        self.assertIsNone(item.sent_at)
        self.assertEqual(item.recipients, [])
        self.assertFalse(mail.outbox)
        with self.settings(OPERATIONS_NOTIFICATION_EMAILS=["operations@example.test"]):
            call_command("process_notifications", verbosity=0)
        item.refresh_from_db()
        self.assertIsNotNone(item.sent_at)
        self.assertEqual(mail.outbox[0].to, ["operations@example.test"])

    def test_edit_checks_reservations_and_supports_cancellation_and_republication(self):
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.post_plan(self.row(0), self.row(1), send=True).status_code, 302)
        first = RouteSchedule.objects.get(driver=self.drivers[0])
        url = reverse("operations:schedule_update", args=[first.pk])
        data = {
            **self.row(), "scheduled_date": self.day.isoformat(), "status": "PLANNED",
            "change_reason": "Ajuste de asignación por operación",
        }
        invalid = self.client.post(url, {**data, "vehicle": str(self.vehicles[1].pk)})
        self.assertContains(invalid, "Ya está reservado")
        first.refresh_from_db()
        self.assertEqual(first.vehicle, self.vehicles[0])
        self.assertEqual(first.history.count(), 1)

        self.vehicles[0].active = False
        self.vehicles[0].save(update_fields=["active"])
        self.assertEqual(self.client.post(url, {**data, "status": "CANCELLED"}).status_code, 302)
        first.refresh_from_db()
        self.assertEqual(first.status, "CANCELLED")
        self.assertEqual(first.history.count(), 2)
        self.assertIsNotNone(Notification.objects.get().superseded_at)
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("operations:schedule_email"), {"date": self.day.isoformat()})
        worksheet = load_workbook(BytesIO(mail.outbox[-1].attachments[0].content))["Programación"]
        self.assertEqual(worksheet["J5"].value, "Cancelada")

    def test_web_edit_records_the_reason_and_changes_once(self):
        self.assertEqual(self.post_plan(self.row()).status_code, 302)
        item = RouteSchedule.objects.get()
        url = reverse("operations:schedule_update", args=[item.pk])
        post = {**self.row(shift="NIGHT"), "scheduled_date": self.day.isoformat(), "status": "PLANNED"}
        self.assertContains(self.client.post(url, post), "Indique el motivo")
        self.assertEqual(item.history.count(), 1)
        post["change_reason"] = "Se reorganizó el despacho."
        self.assertEqual(self.client.post(url, post).status_code, 302)
        version = item.history.first()
        self.assertEqual(version.reason, post["change_reason"])
        self.assertIn({"label": "Turno", "before": "Turno AM", "after": "Turno PM"}, version.snapshot["changes"])
        self.assertContains(self.client.get(reverse("operations:schedule_detail", args=[item.pk])), "Turno AM → Turno PM")
        self.assertEqual(self.client.post(url, post).status_code, 302)
        self.assertEqual(item.history.count(), 2)

    def test_day_overview_offers_actions_for_the_reserved_turn(self):
        self.assertEqual(self.post_plan(self.row(), self.row(1, shift="NIGHT")).status_code, 302)
        morning = RouteSchedule.objects.get(shift="DAY")
        edit_url = reverse("operations:schedule_update", args=[morning.pk])
        cancel_url = reverse("operations:schedule_cancel", args=[morning.pk])
        page = self.client.get(reverse("operations:schedule_create"), {"date": self.day.isoformat()})
        self.assertContains(page, "Asignaciones guardadas para la fecha")
        self.assertContains(page, 'popovertarget="planner-drivers"')
        self.assertContains(page, "Agregar todos los de las rutas")
        self.assertContains(page, edit_url)
        self.assertContains(page, cancel_url)
        fetched = self.client.get(reverse("operations:schedule_availability"), {"date": self.day.isoformat()}).json()
        self.assertIn(edit_url, fetched["overview"])
        self.assertIn(cancel_url, fetched["overview"])
        self.assertIn("Turno PM", fetched["overview"])
        booking = next(item for item in fetched["bookings"] if item["id"] == str(morning.pk))
        self.assertEqual(booking["driver_label"], morning.driver.get_full_name() or morning.driver.username)
        self.assertContains(self.client.get(reverse("operations:schedule_list")), edit_url)
        edit = self.client.get(edit_url)
        self.assertContains(edit, "Agregar todos los de las rutas")
        self.assertNotIn(str(morning.pk), [entry["id"] for entry in edit.context["edit_bookings"]])

    def test_cancel_releases_the_turn_and_keeps_history(self):
        self.assertEqual(self.post_plan(self.row(), self.row(1, shift="NIGHT"), send=True).status_code, 302)
        morning = RouteSchedule.objects.get(shift="DAY")
        url = reverse("operations:schedule_cancel", args=[morning.pk])
        page = self.client.get(url)
        self.assertContains(page, "Confirmar cancelación")
        data = {"version": page.context["form"]["version"].value(), "reason": "Se reorganizó la recolección"}
        self.assertEqual(self.client.post(url, data).status_code, 302)
        self.assertEqual(self.client.post(url, data).status_code, 302)
        morning.refresh_from_db()
        self.assertEqual(morning.status, RouteSchedule.Status.CANCELLED)
        self.assertEqual(morning.history.count(), 2)
        self.assertEqual(morning.history.first().reason, data["reason"])
        self.assertEqual(RouteSchedule.objects.get(shift="NIGHT").status, RouteSchedule.Status.PLANNED)
        self.assertIsNotNone(Notification.objects.get().superseded_at)
        self.assertEqual(self.post_plan(self.row()).status_code, 302)

    def test_cancel_rejects_stale_executed_and_read_only_requests(self):
        self.assertEqual(self.post_plan(self.row()).status_code, 302)
        schedule = RouteSchedule.objects.get()
        url = reverse("operations:schedule_cancel", args=[schedule.pk])
        data = {"version": schedule.updated_at.isoformat(), "reason": "Cancelar asignación duplicada"}
        self.client.force_login(self.lab)
        self.assertEqual(self.client.post(url, data).status_code, 403)
        self.client.force_login(self.supervisor)
        schedule.notes = "Cambio posterior"
        schedule.save(update_fields=["notes", "updated_at"])
        self.assertContains(self.client.post(url, data), "La asignación cambió")
        RouteTrip.objects.create(schedule=schedule, route=schedule.route, driver=schedule.driver, vehicle=schedule.vehicle)
        data["version"] = schedule.updated_at.isoformat()
        self.assertContains(self.client.post(url, data), "ya tiene un recorrido asociado")
        schedule.refresh_from_db()
        self.assertEqual(schedule.status, RouteSchedule.Status.PLANNED)

    def test_django_admin_uses_same_reservation_policy(self):
        self.assertEqual(self.post_plan(self.row(0)).status_code, 302)
        self.client.force_login(make_user(username="planning-root", is_superuser=True))
        url = reverse("admin:operations_routeschedule_add")
        post = {"scheduled_date": self.day.isoformat(), "status": "PLANNED", "_save": "Guardar"}
        response = self.client.post(url, {**post, **self.row(0)})
        self.assertContains(response, "Ya está reservado")
        self.assertEqual(RouteSchedule.objects.count(), 1)
        response = self.client.post(url, {**post, **self.row(1)})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(RouteSchedule.objects.get(driver=self.drivers[1]).history.count(), 1)


class ResendScheduleAttachmentTests(TestCase):
    @override_settings(RESEND_API_KEY="unit-test-only")
    def test_backend_serializes_workbook_without_changing_retry_key(self):
        message = mail.EmailMessage(
            "Publicación de pruebas", "Adjunto", "from@example.test", ["to@example.test"],
            headers={"X-UBALAC-Notification": "test-notification-01"},
        )
        message.attach("plan.xlsx", b"sample workbook bytes", XLSX_CONTENT_TYPE)
        with patch("apps.operations.email_backend.urlopen", side_effect=lambda *a, **kw: BytesIO(b'{"id": "test"}')) as provider:
            backend = ResendEmailBackend()
            self.assertEqual(backend.send_messages([message, message]), 2)
        first, second = [call.args[0] for call in provider.call_args_list]
        self.assertEqual(first.get_header("Idempotency-key"), second.get_header("Idempotency-key"))
        attachment = json.loads(first.data)["attachments"][0]
        self.assertEqual(attachment["filename"], "plan.xlsx")
        self.assertEqual(b64decode(attachment["content"]), b"sample workbook bytes")
