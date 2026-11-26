from uuid import uuid4

from django.utils import timezone

from apps.auditlog.models import AuditEvent
from apps.auditlog.services import record_event

from ..models import Notification, RouteSchedule
from .notifications import SCHEDULE_MAIL_PREFIX, enqueue_notification, schedule_email_recipients
from .schedule_xlsx import schedule_filename, schedule_xlsx, schedules_for_day


def _day_prefix(day):
    return f"{SCHEDULE_MAIL_PREFIX}{day.isoformat()}:"


def latest_schedule_email(day):
    return (
        Notification.objects.filter(key__startswith=_day_prefix(day))
        .defer("attachment_content").order_by("-created_at").first()
    )


def supersede_schedule_email(day):
    """Stop retrying a snapshot that no longer represents the plan for this date."""
    previous = Notification.objects.filter(key__startswith=_day_prefix(day), superseded_at__isnull=True)
    now = timezone.now()
    previous.filter(sent_at__isnull=True).update(superseded_at=now, attachment_content=None)
    previous.filter(sent_at__isnull=False).update(superseded_at=now)


def queue_schedule_email(day, user, *, request=None):
    """Freeze the consolidated XLSX at publication time, under the planning day lock."""
    schedules = list(schedules_for_day(day))
    if not schedules:
        supersede_schedule_email(day)
        return None
    workbook = schedule_xlsx(day, schedules)
    active_count = sum(row.status != RouteSchedule.Status.CANCELLED for row in schedules)
    supersede_schedule_email(day)
    item = enqueue_notification(
        key=f"{_day_prefix(day)}{uuid4()}",
        subject=f"UBALAC · Programación de recolección {day:%d/%m/%Y}",
        body=(
            f"Se adjunta la programación consolidada de recolección para el {day:%d/%m/%Y}.\n\n"
            f"Asignaciones no canceladas: {active_count}. Canceladas: {len(schedules) - active_count}.\n"
            "La hoja Programación muestra los turnos y la hoja Productores detalla las visitas de cada asignación.\n"
            "Revise la columna Estado antes de operar."
        ),
        recipients=schedule_email_recipients(),
        attachment=(schedule_filename(day), workbook),
    )
    record_event(
        actor=user, action=AuditEvent.Action.CREATE, instance=item,
        changes={"schedule_date": day.isoformat(), "assignments": len(schedules)}, request=request,
    )
    return item
