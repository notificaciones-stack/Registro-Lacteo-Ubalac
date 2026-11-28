from datetime import timedelta
from io import BytesIO
import json

from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook
from rest_framework.test import APIClient

from apps.accounts.models import ModuleRule, User
from apps.operations.models import Route, RouteSchedule, RouteTrip, Vehicle, Producer, default_product
from .factories import make_inspection, make_producer, make_schedule, make_user


class DailyDispatchTests(TestCase):
    def setUp(self):
        self.driver = make_user(username="driver-plan", role=User.Role.DRIVER)
        self.other = make_user(username="driver-second", role=User.Role.DRIVER)
        self.admin = make_user(username="plan-root", is_superuser=True)
        self.route = Route.objects.create(name="Circuito Norte")
        self.vehicle = Vehicle.objects.create(plate="PLN341", route=self.route, driver=self.driver)
        self.other_vehicle = Vehicle.objects.create(plate="PLN342", route=self.route, driver=self.other)
        self.producer = make_producer()
        self.today = timezone.localdate()
        self.inspection = make_inspection(self.driver, self.vehicle)
        self.api = APIClient()
        self.api.force_authenticate(self.driver)

    def payload(self, plan=None):
        return {"route": str(self.route.pk), "vehicle": str(self.vehicle.pk), "inspection": str(self.inspection.pk),
                "product": str(default_product()), **({"schedule": str(plan.pk)} if plan else {})}

    def test_catalog_master_has_no_mobile_operational_access_without_plan(self):
        cfg = self.api.get(reverse("api-v1:driver-configuration")).data
        for key in ("schedules", "routes", "producers", "vehicles", "today_inspections", "products"):
            self.assertEqual(cfg[key], [], key)
        self.assertEqual(self.api.post(reverse("api-v1:route-trip-list"), self.payload()).status_code, 400)
        tomorrow = make_schedule(self.driver, self.route, self.vehicle, self.producer, day=self.today + timedelta(days=1))
        cfg = self.api.get(reverse("api-v1:driver-configuration")).data
        self.assertEqual(len(cfg["schedules"]), 1)
        self.assertEqual(cfg["routes"], [])
        self.assertEqual(self.api.post(reverse("api-v1:route-trip-list"), self.payload(tomorrow)).status_code, 400)
        self.assertFalse(RouteTrip.objects.exists())

    def test_temporary_plate_and_route_use_the_existing_mobile_workflow(self):
        planned_route = Route.objects.create(name="Ruta de apoyo")
        self.client.force_login(self.admin)
        response = self.client.post(reverse("operations:schedule_create"), {
            "date": self.today.isoformat(),
            "assignments": json.dumps([{
                "driver": str(self.driver.pk), "vehicle": str(self.other_vehicle.pk), "route": str(planned_route.pk),
                "producers": [str(self.producer.pk)], "shift": "DAY", "collection_type": "MILK",
                "override_reason": "La placa titular está en mantenimiento.",
            }]),
        })
        self.assertEqual(response.status_code, 302)
        schedule = RouteSchedule.objects.get()
        config_url = reverse("api-v1:driver-configuration")
        plan = self.api.get(config_url).data["schedules"][0]
        self.assertEqual(str(plan["route"]), str(planned_route.pk))
        self.assertEqual(str(plan["vehicle"]), str(self.other_vehicle.pk))
        other_api = APIClient()
        other_api.force_authenticate(self.other)
        self.assertEqual(other_api.get(config_url).data["schedules"], [])
        checks = {key: "OK" for key in ("brakes", "tires", "lights", "fluids", "tank_hygiene", "documents", "safety_kit")}
        from uuid import uuid4
        inspection = self.api.post(reverse("api-v1:vehicle-inspection-list"), {
            "external_id": str(uuid4()), "vehicle": str(self.other_vehicle.pk),
            "odometer_km": "12000", "safe_to_operate": True, **checks,
        }, format="json")
        self.assertEqual(inspection.status_code, 201, inspection.data)
        trip = self.api.post(reverse("api-v1:route-trip-list"), {
            "route": str(planned_route.pk), "vehicle": str(self.other_vehicle.pk),
            "inspection": inspection.data["id"], "product": str(default_product()), "schedule": str(schedule.pk),
        }, format="json")
        self.assertEqual(trip.status_code, 201, trip.data)
        self.other_vehicle.refresh_from_db()
        self.assertEqual((self.other_vehicle.driver_id, self.other_vehicle.route_id), (self.other.pk, self.route.pk))

    def test_today_plan_consumed_and_receipts_follow_its_product_and_producers(self):
        outside = Producer.objects.create(name="Productor fuera de ficha", fiscal_category="SMALL")
        # The master assignment is deliberately different from the plan.
        outside.assigned_driver = self.other
        outside.save()
        plan = make_schedule(self.driver, self.route, self.vehicle, outside)
        other_plan = make_schedule(self.other, self.route, self.other_vehicle, self.producer)
        endpoint = reverse("api-v1:route-trip-list")
        self.assertEqual(self.api.post(endpoint, self.payload(other_plan)).status_code, 400)
        opened = self.api.post(endpoint, self.payload(plan))
        self.assertEqual(opened.status_code, 201, opened.data)
        cfg = self.api.get(reverse("api-v1:driver-configuration")).data
        self.assertEqual(cfg["active_schedule"]["id"], str(plan.pk))
        self.assertEqual({p["id"] for p in cfg["producers"]}, {str(outside.pk)})
        receipt_url = reverse("api-v1:receipt-list")
        base = {"route": str(self.route.pk), "vehicle": str(self.vehicle.pk), "product": str(default_product()),
                "collected_at": timezone.now().isoformat(), "liters": 10}
        self.assertEqual(self.api.post(receipt_url, {**base, "producer": str(self.producer.pk)}).status_code, 400)
        receipt = self.api.post(receipt_url, {**base, "producer": str(outside.pk)})
        self.assertEqual(receipt.status_code, 201, receipt.data)
        self.assertEqual(receipt.data["collection_shift"], "DAY")
        self.assertEqual(self.api.post(reverse("api-v1:route-trip-close", args=[opened.data["id"]])).status_code, 200)
        plan.refresh_from_db()
        self.assertEqual(plan.status, "COMPLETED")
        self.assertEqual(self.api.post(endpoint, self.payload(plan)).status_code, 400)

    def test_same_route_accepts_two_trucks_independently_of_master_relationship(self):
        second = Producer.objects.create(name="Productor segundo", fiscal_category="SMALL")
        self.client.force_login(self.admin)
        endpoint = reverse("operations:schedule_create")

        def row(driver, vehicle, producer):
            return {"driver": str(driver.pk), "vehicle": str(vehicle.pk), "route": str(self.route.pk),
                    "producers": [str(producer.pk)], "shift": "DAY", "collection_type": "MILK", "notes": ""}

        response = self.client.post(endpoint, {"date": self.today.isoformat(),
            "assignments": json.dumps([row(self.driver, self.other_vehicle, self.producer)])})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(RouteSchedule.objects.get().vehicle_id, self.other_vehicle.pk)
        RouteSchedule.objects.all().update(status="CANCELLED")
        response = self.client.post(endpoint, {"date": self.today.isoformat(),
            "assignments": json.dumps([row(self.driver, self.vehicle, self.producer), row(self.other, self.other_vehicle, second)])})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(RouteSchedule.objects.filter(route=self.route, status="PLANNED").count(), 2)


class ModulePermissionsTests(TestCase):
    def setUp(self):
        self.super = make_user(username="root-access", is_superuser=True)
        self.user = make_user(username="support-access", role=User.Role.SUPERVISOR)
        group = Group.objects.create(name="Inspectores UBALAC")
        ModuleRule.objects.create(group=group, module="inspections", level="VIEW")
        self.user.groups.add(group)
        self.client.force_login(self.user)

    def test_group_limits_module_menu_and_web_and_api_writes(self):
        inspections = reverse("operations:inspection_list")
        self.assertRedirects(self.client.get(reverse("dashboard:index")), inspections)
        visible = self.client.get(inspections)
        self.assertContains(visible, "Inspecciones vehiculares")
        self.assertNotContains(visible, reverse("operations:schedule_list"))
        self.assertNotContains(visible, reverse("operations:inspection_create"))
        self.assertEqual(self.client.get(reverse("operations:schedule_list")).status_code, 403)
        self.assertEqual(self.client.post(reverse("operations:inspection_create")).status_code, 403)
        api = APIClient()
        api.force_authenticate(self.user)
        self.assertEqual(api.get(reverse("api-v1:vehicle-inspection-list")).status_code, 200)
        self.assertEqual(api.post(reverse("api-v1:vehicle-inspection-list")).status_code, 403)
        self.assertEqual(api.get(reverse("api-v1:receipt-list")).status_code, 403)
        ModuleRule.objects.create(user=self.user, module="inspections", level="HIDDEN")
        self.assertEqual(self.client.get(inspections).status_code, 403)

    def test_individual_edit_grants_module_and_permissions_export_has_two_tables(self):
        ModuleRule.objects.create(user=self.user, module="planning", level="EDIT")
        self.assertContains(self.client.get(reverse("operations:schedule_create")), "Planificar turnos")
        export = reverse("admin:ubalac_access_excel")
        self.assertIn(self.client.get(export).status_code, (302, 403))
        self.client.force_login(self.super)
        self.assertContains(self.client.get(reverse("admin:accounts_user_changelist")), "Descargar permisos Excel")
        response = self.client.get(export)
        book = load_workbook(BytesIO(b"".join(response.streaming_content)))
        self.assertEqual(book.sheetnames, ["Acceso por usuario", "Reglas por grupo"])
        rows = [row for row in book["Acceso por usuario"].values if row[0] == self.user.username]
        self.assertIn(("Programaciones", "Consulta y edición", "Regla individual"), [row[4:] for row in rows])
        self.assertIn(("Inspecciones vehiculares", "Solo consulta", "Grupo"), [row[4:] for row in rows])
