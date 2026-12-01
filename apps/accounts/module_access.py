"""Central catalogue for effective UBALAC permissions, independent of Django Admin access."""
from dataclasses import dataclass

from django.urls import reverse

HIDDEN, VIEW, EDIT = "HIDDEN", "VIEW", "EDIT"
LEVEL = {HIDDEN: 0, VIEW: 1, EDIT: 2}
STAFF = {"ADMIN", "SUPERVISOR"}
DRIVERS = {"DRIVER", "COLLECTOR"}
READ = "GET HEAD OPTIONS".split()


@dataclass(frozen=True)
class Module:
    label: str
    destination: str
    icon: str
    readers: set | None = None
    editors: set | None = None

    def default(self, role):
        if self.editors and role in self.editors:
            return EDIT
        if self.readers is None and role != "SST" or self.readers and role in self.readers:
            return VIEW
        return HIDDEN


MODULES = {
    "dashboard": Module("Resumen", "dashboard:index", "dashboard"),
    "reports": Module("Informes", "dashboard:reports", "reports"),
    "planning": Module("Programaciones", "operations:schedule_list", "trips", STAFF | {"LABORATORY"}, STAFF),
    "trips": Module("Recorridos", "operations:trip_list", "trips", STAFF | DRIVERS, STAFF | DRIVERS),
    "receipts": Module("Recibidos", "operations:receipt_list", "receipts", None, STAFF | DRIVERS),
    "duplicates": Module("Alertas de duplicados", "operations:duplicate_alerts", "alerts", STAFF, STAFF),
    "weighbridge": Module("Báscula", "operations:weighbridge_list", "scale", STAFF | {"LABORATORY"}, STAFF | {"LABORATORY"}),
    "reopen": Module("Solicitudes de reapertura", "fleet:reopen_requests", "trips", STAFF, STAFF),
    "inspections": Module("Inspecciones vehiculares", "operations:inspection_list", "vehicles", STAFF | DRIVERS | {"LABORATORY", "SST"}, STAFF | DRIVERS),
    "fatigue": Module("Fatiga al cierre", "fleet:fatigue", "fatigue", STAFF | DRIVERS | {"ACCOUNTING", "LABORATORY", "SST"}, STAFF | DRIVERS),
    "fuel": Module("Tanqueo vehicular", "fleet:fuel", "fuel", STAFF | DRIVERS | {"ACCOUNTING", "LABORATORY"}, STAFF | DRIVERS),
    "producers": Module("Productores", "operations:producer_list", "producers", None, STAFF),
    "statements": Module("Liquidaciones", "operations:current_prices", "reports", STAFF | {"ACCOUNTING", "VIEWER"}, {"ADMIN"}),
    "producer_requests": Module("Solicitudes de productores", "operations:producer_requests", "producers", STAFF | DRIVERS | {"ACCOUNTING"}, STAFF | DRIVERS | {"ACCOUNTING"}),
    "routes": Module("Rutas", "operations:route_list", "routes", None, STAFF),
    "vehicles": Module("Vehículos", "operations:vehicle_list", "vehicles", None, STAFF),
    "drivers": Module("Conductores", "operations:driver_list", "drivers", {"ADMIN"}, {"ADMIN"}),
    "my_driver": Module("Mi configuración", "operations:driver_self", "settings", DRIVERS),
    "products": Module("Productos", "operations:product_list", "receipts", {"ADMIN"}, {"ADMIN"}),
    "fiscal": Module("Retenciones e impuestos", "operations:fiscal_list", "settings", {"ADMIN"}, {"ADMIN"}),
    "notifications": Module("Notificaciones", "operations:notification_list", "alerts", {"ADMIN"}),
}


def choices():
    return [(key, item.label) for key, item in MODULES.items()]


# GETs that render a write form also require Edit.
WEB = {}
def register(namespace, module, view_names="", edit_names=""):
    WEB.update({f"{namespace}:{name}": (module, VIEW) for name in view_names.split()})
    WEB.update({f"{namespace}:{name}": (module, EDIT) for name in edit_names.split()})


register("dashboard", "dashboard", "index")
register("dashboard", "reports", "reports report_export")
register("operations", "planning", "schedule_list schedule_detail schedule_pdf schedule_excel",
         "schedule_create schedule_update schedule_cancel schedule_email schedule_availability")
register("operations", "trips", "trip_list", "trip_start trip_close")
register("operations", "reopen", "", "trip_reopen")
register("operations", "receipts", "receipt_list receipt_detail receipt_voucher", "receipt_create receipt_update receipt_void")
register("operations", "duplicates", "duplicate_alerts", "duplicate_review duplicate_review_product")
register("operations", "weighbridge", "weighbridge_list weighbridge_record", "weighbridge_validate weighbridge_reopen")
register("operations", "inspections", "inspection_list inspection_detail inspection_excel", "inspection_create")
register("operations", "producers", "producer_list", "producer_create producer_update producer_toggle")
register("operations", "statements", "producer_statement finance_periods finance_period current_prices price_changes price_batch",
         "edit_price import_prices")
register("operations", "producer_requests", "producer_requests producer_request_detail")
register("operations", "trips", "", "trip_arrival")
register("operations", "routes", "route_list", "route_create route_update route_toggle")
register("operations", "vehicles", "vehicle_list", "vehicle_create vehicle_update vehicle_toggle")
register("operations", "drivers", "driver_list driver_detail driver_unlock driver_lock",
         "driver_create driver_configure driver_password_reset")
register("operations", "my_driver", "driver_self")
register("operations", "products", "product_list", "product_create product_update")
register("operations", "fiscal", "fiscal_list", "fiscal_create fiscal_update")
register("operations", "notifications", "notification_list")
register("fleet", "reopen", "reopen_requests")
register("fleet", "fatigue", "fatigue fatigue_detail fatigue_export", "fatigue_create")
register("fleet", "fuel", "fuel fuel_detail fuel_export photo", "fuel_create fuel_update")

API = {
    "driver-configuration": "planning", "driver-schedule": "planning", "product": "products",
    "vehicle-inspection": "inspections", "route-trip": "trips", "receipt": "receipts",
    "producer": "producers", "producer-request": "producer_requests", "vehicle": "vehicles",
    "route": "routes", "fatigue-survey": "fatigue", "fuel-entry": "fuel",
}
BULK = {"routes": "routes", "vehicles": "vehicles", "producers": "producers", "drivers": "drivers",
        "receipts": "receipts", "products": "products"}


class Access:
    def __init__(self, user, group_levels=None, personal=None, *, has_group=False):
        self.user = user
        self.group_levels = group_levels or {}
        self.personal = personal or {}
        self.restricted = bool(user.module_only or has_group)

    def explicit(self, module):
        return module in self.personal or self.restricted

    def get(self, module):
        if self.user.is_superuser:
            return EDIT
        if module in self.personal:
            return self.personal[module]
        if self.restricted:
            return self.group_levels.get(module, HIDDEN)
        return MODULES[module].default(self.user.role)

    def allows(self, module, level=VIEW):
        return LEVEL[self.get(module)] >= LEVEL[level]

    def first_destination(self, excluding=None):
        for key, module in MODULES.items():
            if key != excluding and module.destination and self.allows(key):
                return reverse(module.destination)
        return None


def access_for(user, *, group_rules=None):
    if not hasattr(user, "_ubalac_access"):
        data = {}
        personal = {}
        rules = ([(rule.module, rule.level) for rule in group_rules] if group_rules is not None
                 else list(user.groups.values_list("ubalac_access__module", "ubalac_access__level")))
        has_group = any(module in MODULES for module, _ in rules)
        for module, level in rules:
            if module in MODULES and LEVEL[level] > LEVEL[data.get(module, HIDDEN)]:
                data[module] = level
        personal.update((rule.module, rule.level) for rule in user.ubalac_access.all() if rule.module in MODULES)
        user._ubalac_access = Access(user, data, personal, has_group=has_group)
    return user._ubalac_access


def explicit_level(user, module, level=VIEW):
    policy = access_for(user)
    return policy.explicit(module) and policy.allows(module, level)


def request_rule(request):
    match = request.resolver_match
    if not match:
        return None
    if match.view_name in {"operations:bulk_export", "operations:bulk_import"}:
        module = BULK.get(match.kwargs.get("kind"))
        return (module, EDIT if match.url_name == "bulk_import" else VIEW) if module else None
    rule = WEB.get(match.view_name)
    if rule and request.method not in READ and match.url_name not in {"driver_unlock", "driver_lock"}:
        return rule[0], EDIT
    return rule


def explicitly_granted(request):
    rule = request_rule(request)
    return bool(rule and access_for(request.user).explicit(rule[0]) and access_for(request.user).allows(*rule))


def module_context(request):
    if not request.user.is_authenticated:
        return {}
    from .navigation import grouped_navigation

    access = access_for(request.user)
    levels = {key: access.get(key) for key in MODULES}
    rule = request_rule(request)
    return {
        "module_access": levels,
        "module_nav_groups": grouped_navigation(
            MODULES, levels, current_module=rule[0] if rule else None,
            current_view=getattr(request.resolver_match, "view_name", None),
        ),
    }
