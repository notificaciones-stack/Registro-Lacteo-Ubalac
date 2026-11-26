from io import StringIO

from django.contrib.auth.models import Group
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from .models import ModuleRule, User


class ProvisioningTests(TestCase):
    def install_profiles(self, *args):
        output = StringIO()
        call_command("crear_perfiles", *args, stdout=output)
        return output.getvalue()

    def test_simulation_does_not_create_groups(self):
        self.assertIn("9 grupos por crear", self.install_profiles("--simular"))
        self.assertFalse(Group.objects.exists())
        self.assertFalse(ModuleRule.objects.exists())

    def test_install_is_safe_to_repeat_after_customizing_a_profile(self):
        member = User.objects.create_user(username="auxiliar", role=User.Role.VIEWER)
        self.assertIn("9 grupos creados", self.install_profiles())
        group = Group.objects.get(name="UBALAC · Laboratorio")
        self.assertEqual(group.ubalac_access.get(module="weighbridge").level, "EDIT")
        group.ubalac_access.filter(module="weighbridge").update(level="VIEW")
        group.ubalac_access.filter(module="planning").delete()
        self.assertFalse(member.groups.exists())
        self.assertIn("0 grupos creados; 9 conservados", self.install_profiles())
        self.assertEqual(group.ubalac_access.get(module="weighbridge").level, "VIEW")
        self.assertFalse(group.ubalac_access.filter(module="planning").exists())
        self.assertFalse(member.groups.exists())

    def test_sst_group_can_consult_but_cannot_write(self):
        self.install_profiles()
        member = User.objects.create_user(username="seguridad")
        member.groups.add(Group.objects.get(name="UBALAC · SST / Recursos Humanos"))
        self.client.force_login(member)
        inspections = reverse("operations:inspection_list")
        self.assertRedirects(self.client.get(reverse("dashboard:index")), inspections)
        response = self.client.get(inspections)
        self.assertContains(response, '<h2 class="nav-group-title">SST / Recursos Humanos</h2>')
        self.assertContains(response, "Control al inicio del turno")
        self.assertContains(response, "Encuesta al final del turno")
        self.assertNotContains(response, reverse("operations:schedule_list"))
        self.assertEqual(self.client.post(reverse("operations:inspection_create")).status_code, 403)
        self.assertEqual(self.client.get(reverse("operations:vehicle_list")).status_code, 403)

    def test_adding_driver_group_preserves_current_mobile_permissions(self):
        self.install_profiles()
        driver = User.objects.create_user(username="conductor", role=User.Role.DRIVER)
        api = APIClient()
        url = reverse("api-v1:driver-configuration")
        api.force_authenticate(driver)
        before = api.get(url)
        self.assertEqual(before.status_code, 200)
        driver.groups.add(Group.objects.get(name="UBALAC · Conductor"))
        api.force_authenticate(User.objects.get(pk=driver.pk))
        after = api.get(url)
        self.assertEqual(after.status_code, 200)
        self.assertEqual(after.json()["module_access"], before.json()["module_access"])


class WebNavigationTests(TestCase):
    def test_classic_group_headers_and_descriptions_on_a_child_page(self):
        member = User.objects.create_user(username="adminportal", role=User.Role.ADMIN)
        self.client.force_login(member)
        response = self.client.get(reverse("operations:schedule_create"))
        self.assertContains(response, '<h2 class="nav-group-title">Principal</h2>', count=2)
        self.assertContains(response, '<h2 class="nav-group-title">Operación</h2>', count=2)
        self.assertContains(response, '<h2 class="nav-group-title">Maestros</h2>', count=2)
        self.assertContains(response, '<h2 class="nav-group-title">Administración</h2>', count=2)
        self.assertContains(response, "<small>Rutas, turnos y placas</small>", count=2)
        self.assertContains(response, f'href="{reverse("operations:schedule_list")}" aria-current="location"', count=2)
