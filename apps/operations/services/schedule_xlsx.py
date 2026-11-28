from io import BytesIO
from textwrap import wrap

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table, TableStyleInfo

from ..models import RouteSchedule

XLSX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def schedules_for_day(day):
    return (
        RouteSchedule.objects.filter(scheduled_date=day)
        .select_related("driver", "route", "vehicle__route", "execution")
        .prefetch_related("producers")
        .order_by("shift", "route__name", "vehicle__plate", "pk")
    )


def schedule_filename(day):
    return f"programacion-{day.isoformat()}.xlsx"


def _formatted_table(sheet, name, title, summary, headers, widths, rows, *, status_column):
    last = get_column_letter(len(headers))
    for index, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    sheet.row_dimensions[1].height = 6
    title_cell = sheet.cell(2, 1, title)
    title_cell.font = Font(name="Arial", size=16, bold=True, color="173948")
    title_cell.alignment = Alignment(vertical="center")
    summary_cell = sheet.cell(3, 1, summary)
    summary_cell.font = Font(name="Arial", size=11, color="254956")
    summary_cell.alignment = Alignment(vertical="center")
    sheet.row_dimensions[2].height = 28
    sheet.row_dimensions[3].height = 22
    sheet.row_dimensions[4].height = 28
    for index, header in enumerate(headers, start=1):
        cell = sheet.cell(4, index, header)
        cell.font = Font(name="Arial", size=11, color="FFFFFF", bold=True)
        cell.fill = PatternFill("solid", fgColor="205666")
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = Border(right=Side(style="thin", color="FFFFFF"))
    for index, row in enumerate(rows, start=5):
        lines = 1
        for col, value in enumerate(row, start=1):
            cell = sheet.cell(index, col)
            if isinstance(value, str):
                # User-supplied names/notes are literal data, never formulas.
                text = ILLEGAL_CHARACTERS_RE.sub("", value)
                cell.value = text
                cell.data_type = "s"
                lines = max(lines, sum(max(1, len(wrap(line, max(10, widths[col - 1] - 4)))) for line in text.split("\n")))
            else:
                cell.value = value
            cell.font = Font(name="Arial", size=11, color="143441")
            centered = col in (2, 3, 4, 6, status_column)
            numerical = isinstance(value, int)
            cell.alignment = Alignment(
                horizontal="center" if centered else ("right" if numerical else "left"),
                vertical="center", wrap_text=True, indent=1 if numerical else 0,
            )
            if col == 2:
                cell.number_format = "dd/mm/yyyy"
        sheet.row_dimensions[index].height = min(300, max(23, 15 * lines + 8))
        status = sheet.cell(index, status_column)
        if status.value == RouteSchedule.Status.CANCELLED.label:
            status.fill = PatternFill("solid", fgColor="F9E9DB")
            status.font = Font(name="Arial", size=11, color="733B1E", bold=True)
    if rows:
        table = Table(displayName=name, ref=f"A4:{last}{4 + len(rows)}")
        table.tableStyleInfo = TableStyleInfo(name="TableStyleMedium2", showRowStripes=True)
        sheet.add_table(table)
    sheet.freeze_panes = "C5"
    sheet.sheet_view.showGridLines = False
    sheet.print_title_rows = "1:4"
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A4
    sheet.page_setup.fitToHeight = 0
    sheet.page_setup.fitToWidth = 1
    sheet.sheet_properties.pageSetUpPr.fitToPage = True


def schedule_xlsx(day, schedules) -> bytes:
    day_rows, producer_rows = [], []
    active_count = 0
    for number, schedule in enumerate(schedules, start=1):
        producers = list(schedule.producers.all())
        producer_names = [p.name for p in producers]
        preview = "; ".join(producer_names[:8])
        if len(producers) > 8:
            preview += f"\n+ {len(producers) - 8} en la hoja Productores"
        common = [
            number, day, schedule.get_shift_display(), schedule.get_collection_type_display(),
            schedule.driver.get_full_name() or schedule.driver.username,
            schedule.vehicle.plate, schedule.route_labels,
        ]
        warning = schedule.dispatch_warning
        status = "Revisar vínculos" if warning else schedule.get_status_display()
        day_rows.append([*common, len(producers), preview, status, " · ".join(
            filter(None, (warning, schedule.assignment_observation, schedule.notes)),
        )])
        route_names = {str(r.pk): r.name for r in schedule.scheduled_routes}
        producer_rows.extend([*common[:-1], route_names.get(schedule.producer_routes.get(str(p.pk)), schedule.route.name), p.name, p.farm_name, p.village, status] for p in producers)
        active_count += schedule.status != RouteSchedule.Status.CANCELLED

    workbook = Workbook()
    plan = workbook.active
    plan.title = "Programación"
    detail = workbook.create_sheet("Productores")
    plan.sheet_properties.tabColor = "205666"
    detail.sheet_properties.tabColor = "6C9EAD"
    first_columns = ["Asignación", "Fecha", "Turno", "Producto", "Conductor", "Placa", "Ruta(s)"]
    first_widths = [13, 13, 14, 12, 27, 12, 25]
    total = len(day_rows)
    summary = (
        f"Asignaciones: {total}. No canceladas: {active_count}. Canceladas: {total - active_count}."
        if total else "No hay asignaciones para esta fecha."
    )
    _formatted_table(
        plan, "PlanTurnos", f"Programación de recolección del {day:%d/%m/%Y}", summary,
        [*first_columns, "N.º productores", "Productores", "Estado", "Observaciones"],
        [*first_widths, 17, 40, 15, 30], day_rows, status_column=10,
    )
    _formatted_table(
        detail, "ProductoresPorAsignacion", f"Productores por asignación del {day:%d/%m/%Y}",
        f"Visitas en el listado: {len(producer_rows)}. Incluye asignaciones canceladas."
        if producer_rows else "No hay productores en las asignaciones de esta fecha.",
        [*first_columns, "Productor", "Finca", "Vereda", "Estado"],
        [*first_widths, 34, 28, 24, 15], producer_rows, status_column=11,
    )
    stream = BytesIO()
    workbook.save(stream)
    return stream.getvalue()
