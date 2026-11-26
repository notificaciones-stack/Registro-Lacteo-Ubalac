"""Presentation of permitted modules in the web portal."""
from django.urls import reverse


SECTIONS = (
    ("Principal", ("dashboard", "reports")),
    ("Operación", ("planning", "trips", "receipts", "duplicates", "reopen", "weighbridge", "fuel", "fatigue")),
    ("Maestros", ("producers", "routes", "vehicles")),
    ("Administración", ("products", "fiscal", "notifications", "inspections", "drivers", "my_driver")),
)

SST_MODULES = ("inspections", "fatigue")

DESCRIPTIONS = {
    "dashboard": "Estado general",
    "reports": "Análisis y Excel",
    "planning": "Rutas, turnos y placas",
    "trips": "Apertura y cierre",
    "receipts": "Leche y suero",
    "duplicates": "Registros repetidos",
    "reopen": "Cierres accidentales",
    "weighbridge": "Validación de litros reales",
    "fuel": "Gasto y rendimiento",
    "fatigue": "Encuesta al final del turno",
    "producers": "Proveedores",
    "routes": "Zonas de recolección",
    "vehicles": "Placas y capacidad",
    "products": "Leche, suero y otros",
    "fiscal": "Parámetros de compra",
    "notifications": "Cola de correos",
    "inspections": "Control al inicio del turno",
    "drivers": "Acceso móvil",
    "my_driver": "Equipo y asignaciones",
}


def grouped_navigation(modules, levels, *, current_module, current_view):
    visible = {key for key, module in modules.items() if module.destination and levels[key] != "HIDDEN"}
    sections = (("SST / Recursos Humanos", SST_MODULES),) if visible and visible.issubset(SST_MODULES) else SECTIONS
    groups = []
    for label, members in sections:
        entries = []
        for member in members:
            if member not in visible:
                continue
            module = modules[member]
            entries.append({
                "label": module.label,
                "description": DESCRIPTIONS[member],
                "url": reverse(module.destination),
                "icon": module.icon,
                "current": ("page" if current_view == module.destination else "location") if member == current_module else "",
                "alert": member == "duplicates",
            })
        if entries:
            groups.append({"label": label, "items": entries})
    return groups
