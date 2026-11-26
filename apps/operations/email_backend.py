"""Optional HTTPS email transport for Railway plans without SMTP access."""
from base64 import b64encode
import hashlib
import json
from urllib.request import Request, urlopen

from django.conf import settings
from django.core.mail.backends.base import BaseEmailBackend


class ResendEmailBackend(BaseEmailBackend):
    def send_messages(self, email_messages):
        if not settings.RESEND_API_KEY:
            raise ValueError("Falta RESEND_API_KEY")
        sent = 0
        for message in email_messages:
            data = {"from": message.from_email, "to": message.to, "subject": message.subject, "text": message.body}
            if message.attachments:
                data["attachments"] = [
                    {
                        "filename": filename,
                        "content": b64encode(content.encode("utf-8") if isinstance(content, str) else content).decode("ascii"),
                    }
                    for filename, content, _ in message.attachments
                ]
            payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
            # Reuse a key on retries, but permit a deliberate new publication.
            notification_id = message.extra_headers.get("X-UBALAC-Notification")
            idempotency_key = hashlib.sha256((notification_id or "").encode() + payload).hexdigest()
            req = Request(
                "https://api.resend.com/emails", data=payload, method="POST",
                headers={"Authorization": f"Bearer {settings.RESEND_API_KEY}", "Content-Type": "application/json",
                         "Idempotency-Key": idempotency_key},
            )
            try:
                with urlopen(req, timeout=settings.EMAIL_TIMEOUT) as response:
                    if not json.load(response).get("id"):
                        raise ValueError("El proveedor no confirmó el correo")
                sent += 1
            except Exception:
                if not self.fail_silently:
                    raise
        return sent
