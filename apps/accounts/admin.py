from io import BytesIO

from django.contrib import admin
from django.contrib.auth.admin import GroupAdmin, UserAdmin
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied
from django.http import FileResponse
from django.urls import path
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table, TableStyleInfo

from .models import ModuleRule, User
from .module_access import MODULES, access_for, choices


class ModuleInline(admin.TabularInline):
    model = ModuleRule
    fields = ("module", "level")
    extra = 1
    max_num = len(MODULES)

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        if db_field.name == "module":
            from django import forms
            return forms.ChoiceField(label="Módulo", choices=[("", "Seleccione un módulo"), *choices()])
        return super().formfield_for_dbfield(db_field, request, **kwargs)


class UserModuleInline(ModuleInline):
    fk_name = "user"


class GroupModuleInline(ModuleInline):
    fk_name = "group"


class SecurityAdminMixin:
    def has_add_permission(self, request):
        return request.user.is_superuser

    def has_change_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_view_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser


def write_table(sheet, title, headers, rows, widths):
    sheet.title = title
    sheet.append(headers)
    for values in rows:
        sheet.append(values)
        for cell in sheet[sheet.max_row]:
            if isinstance(cell.value, str):
                cell.data_type = "s"
    for i, width in enumerate(widths, 1):
        sheet.column_dimensions[get_column_letter(i)].width = width
        cell = sheet.cell(1, i)
        cell.font = Font(color="FFFFFF", bold=True)
        cell.fill = PatternFill("solid", fgColor="173948")
    if sheet.max_row > 1:
        table = Table(displayName=title.replace(" ", ""), ref=sheet.dimensions)
        table.tableStyleInfo = TableStyleInfo(name="TableStyleMedium2", showRowStripes=True)
        sheet.add_table(table)
    sheet.freeze_panes = "B2"
    sheet.sheet_view.showGridLines = False


@admin.register(User)
class CustomUserAdmin(SecurityAdminMixin, UserAdmin):
    fieldsets = UserAdmin.fieldsets + (
        ("Operación UBALAC", {"fields": ("role", "must_change_password", "module_only")}),
    )
    add_fieldsets = UserAdmin.add_fieldsets + (
        ("Operación UBALAC", {"fields": ("role", "email", "must_change_password", "module_only")}),
    )
    inlines = (UserModuleInline,)
    list_display = ("username", "email", "role", "module_only", "is_staff", "is_active")
    list_filter = ("role", "module_only", "is_staff", "is_active")
    change_list_template = "admin/accounts/user/change_list.html"

    def get_urls(self):
        return [
            path("permisos/excel/", self.admin_site.admin_view(self.export_access), name="ubalac_access_excel"),
        ] + super().get_urls()

    def export_access(self, request):
        if not request.user.is_superuser:
            raise PermissionDenied
        from django.db.models import Prefetch
        labels = dict(ModuleRule.Level.choices)
        groups = list(Group.objects.prefetch_related("ubalac_access").order_by("name"))
        group_by_pk = {group.pk: group for group in groups}
        users = User.objects.prefetch_related(Prefetch("groups", queryset=Group.objects.only("id", "name")), "ubalac_access")
        rows = []
        for user in users:
            members = list(user.groups.all())
            rules = [rule for group in members for rule in group_by_pk[group.pk].ubalac_access.all() if rule.module in MODULES]
            access = access_for(user, group_rules=rules)
            for key, module in MODULES.items():
                source = ("Superusuario" if user.is_superuser else "Regla individual" if key in access.personal
                          else "Grupo" if key in access.group_levels else "Sin permiso" if access.restricted else "Rol base")
                rows.append([user.username, user.get_role_display(), "Sí" if user.is_active else "No",
                             ", ".join(g.name for g in members), module.label, labels[access.get(key)], source])
        wb = Workbook()
        write_table(wb.active, "Acceso por usuario",
                    ["Usuario", "Rol operativo", "Usuario activo", "Grupos", "Módulo", "Acceso efectivo", "Origen"],
                    rows, [24, 24, 16, 36, 32, 29, 23])
        write_table(wb.create_sheet(), "Reglas por grupo", ["Grupo", "Módulo", "Acceso"],
                    [[g.name, MODULES[r.module].label, labels[r.level]] for g in groups
                     for r in g.ubalac_access.all() if r.module in MODULES], [30, 37, 30])
        out = BytesIO()
        wb.save(out)
        out.seek(0)
        return FileResponse(out, as_attachment=True, filename="permisos-ubalac.xlsx")


admin.site.unregister(Group)


@admin.register(Group)
class ModuleGroupAdmin(SecurityAdminMixin, GroupAdmin):
    inlines = (GroupModuleInline,)
