import logging

from django.conf import settings
from django.core.mail import EmailMessage, send_mail
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from ..models import Notification
from .schedule_xlsx import XLSX_CONTENT_TYPE

logger = logging.getLogger(__name__)
SCHEDULE_MAIL_PREFIX = "schedule-mail:"


def schedule_email_recipients():
    return list(dict.fromkeys(settings.SCHEDULE_NOTIFICATION_EMAILS or settings.OPERATIONS_NOTIFICATION_EMAILS))


def deliver_notification(pk):
    try:
        with transaction.atomic():
            item = Notification.objects.select_for_update().get(pk=pk)
            if item.sent_at or item.superseded_at:
                return
            item.attempts = F("attempts") + 1
            try:
                is_schedule = item.key.startswith(SCHEDULE_MAIL_PREFIX)
                if is_schedule:
                    item.recipients = schedule_email_recipients()
                if not item.recipients:
                    raise ValueError("No hay destinatarios configurados.")
                if item.attachment_name and item.attachment_content is not None:
                    message = EmailMessage(
                        item.subject, item.body, settings.DEFAULT_FROM_EMAIL, item.recipients,
                        headers={"X-UBALAC-Notification": str(item.pk)},
                    )
                    message.attach(item.attachment_name, bytes(item.attachment_content), XLSX_CONTENT_TYPE)
                    sent = message.send(fail_silently=False)
                else:
                    sent = send_mail(item.subject, item.body, settings.DEFAULT_FROM_EMAIL, item.recipients, fail_silently=False)
                if sent != 1:
                    raise ValueError("El proveedor de correo no confirmó el envío.")
                item.sent_at, item.last_error = timezone.now(), ""
            except Exception as exc:
                item.last_error = type(exc).__name__
                logger.warning("Notificación %s pendiente: %s", item.pk, type(exc).__name__)
            if item.key.startswith("producer-request:"):
                from ..models import ProducerRequest
                ProducerRequest.objects.filter(external_id=item.key.split(":", 1)[1]).update(
                    email_status=ProducerRequest.EmailStatus.SENT if item.sent_at else ProducerRequest.EmailStatus.FAILED,
                    emailed_at=item.sent_at,
                )
            item.save(update_fields=["attempts", "recipients", "sent_at", "last_error", "updated_at"])
    except Exception:
        logger.exception("No se pudo procesar notificación %s", pk)


def enqueue_notification(*, key, subject, body, recipients=None, attachment=None):
    defaults = {
        "subject": subject, "body": body,
        "recipients": recipients if recipients is not None
        else settings.OPERATIONS_NOTIFICATION_EMAILS or settings.ACCOUNTING_NOTIFICATION_EMAILS,
    }
    if attachment:
        defaults["attachment_name"], defaults["attachment_content"] = attachment
    item, _ = Notification.objects.get_or_create(key=key, defaults=defaults)
    transaction.on_commit(lambda: deliver_notification(item.pk), robust=True)
    return item
