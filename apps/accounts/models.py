import uuid

from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):
    class Role(models.TextChoices):
        ADMIN = "ADMIN", "Administrador"
        SUPERVISOR = "SUPERVISOR", "Supervisor"
        COLLECTOR = "COLLECTOR", "Recolector"
        DRIVER = "DRIVER", "Conductor"
        ACCOUNTING = "ACCOUNTING", "Contabilidad"
        LABORATORY = "LABORATORY", "Laboratorio"
        SST = "SST", "SST / Recursos Humanos"
        VIEWER = "VIEWER", "Consulta"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    role = models.CharField(max_length=20, choices=Role.choices, default=Role.VIEWER, db_index=True)
    must_change_password = models.BooleanField(default=False)
    module_only = models.BooleanField(
        "Usar solo permisos por módulos", default=False,
        help_text="Sin reglas explícitas, el módulo queda oculto. Un grupo con reglas también activa este modo.",
    )

    class Meta:
        ordering = ["username"]

    @property
    def can_manage_master_data(self) -> bool:
        return self.is_superuser or self.role in {self.Role.ADMIN, self.Role.SUPERVISOR}

    @property
    def can_manage_drivers(self) -> bool:
        return self.is_superuser or self.role == self.Role.ADMIN

    @property
    def can_record_receipts(self) -> bool:
        return self.is_superuser or self.role in {
            self.Role.ADMIN,
            self.Role.SUPERVISOR,
            self.Role.COLLECTOR,
            self.Role.DRIVER,
        }

    @property
    def can_manage_weighbridge(self) -> bool:
        return self.is_superuser or self.role in {
            self.Role.ADMIN,
            self.Role.SUPERVISOR,
            self.Role.LABORATORY,
        }


class ModuleRule(models.Model):
    class Level(models.TextChoices):
        HIDDEN = "HIDDEN", "Oculto / deshabilitado"
        VIEW = "VIEW", "Solo consulta"
        EDIT = "EDIT", "Consulta y edición"

    user = models.ForeignKey(User, null=True, blank=True, on_delete=models.CASCADE, related_name="ubalac_access")
    group = models.ForeignKey("auth.Group", null=True, blank=True, on_delete=models.CASCADE, related_name="ubalac_access")
    module = models.CharField("módulo", max_length=32)
    level = models.CharField("acceso", max_length=8, choices=Level.choices, default=Level.HIDDEN)

    class Meta:
        verbose_name = "permiso por módulo"
        verbose_name_plural = "permisos por módulos"
        constraints = [
            models.CheckConstraint(condition=models.Q(user__isnull=False, group__isnull=True) |
                                   models.Q(user__isnull=True, group__isnull=False), name="module_rule_one_owner"),
            models.UniqueConstraint(fields=["user", "module"], name="module_rule_unique_user"),
            models.UniqueConstraint(fields=["group", "module"], name="module_rule_unique_group"),
        ]
