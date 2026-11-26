"""Install the default UBALAC access groups without modifying existing users."""
from django.contrib.auth.models import Group
from django.core.management.base import BaseCommand
from django.db import transaction

from apps.accounts.models import ModuleRule, User
from apps.accounts.module_access import DRIVERS, EDIT, HIDDEN, MODULES, VIEW


def profile_templates():
    for role in User.Role:
        # A group with explicit rules would replace the mobile role's inherited access.
        rules = None if role in DRIVERS else {key: module.default(role) for key, module in MODULES.items()}
        yield f"UBALAC · {role.label}", rules
    yield "UBALAC · Inspecciones", {key: VIEW if key == "inspections" else HIDDEN for key in MODULES}


class Command(BaseCommand):
    help = "Crea los grupos de permisos de UBALAC. Conserva los grupos ya existentes."
    requires_migrations_checks = True

    def add_arguments(self, parser):
        parser.add_argument("--simular", action="store_true", help="Muestra el resultado sin guardar grupos ni permisos.")

    def handle(self, *args, **options):
        preview = options["simular"]
        if preview:
            self.stdout.write("Simulación: no se guardarán cambios.")

        templates = tuple(profile_templates())
        created = 0
        with transaction.atomic():
            for name, rules in templates:
                if preview:
                    is_new = not Group.objects.filter(name=name).exists()
                else:
                    group, is_new = Group.objects.get_or_create(name=name)
                    if is_new and rules:
                        ModuleRule.objects.bulk_create([
                            ModuleRule(group=group, module=key, level=level)
                            for key, level in rules.items()
                        ])
                if not is_new:
                    self.stdout.write(f"Conservado: {name}")
                    continue
                created += 1
                detail = (
                    f"{sum(level == EDIT for level in rules.values())} de edición, "
                    f"{sum(level == VIEW for level in rules.values())} de consulta"
                ) if rules is not None else "hereda el rol operativo del conductor o recolector"
                self.stdout.write(f"{'Se crearía' if preview else 'Creado'}: {name} ({detail})")
        verb = "por crear" if preview else "creados"
        self.stdout.write(self.style.SUCCESS(
            f"{created} grupos {verb}; {len(templates) - created} conservados. No se asignaron usuarios."
        ))
