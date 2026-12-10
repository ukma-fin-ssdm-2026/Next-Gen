"""Надсилання email через SMTP; помилки лише логуються, запит не блокується."""

import logging
import smtplib
import ssl
from email.message import EmailMessage

from src.config import NotificationSettings

logger = logging.getLogger(__name__)

SMTP_TIMEOUT_SECONDS = 15


class SmtpSender:
    """Мінімальний SMTP-клієнт: STARTTLS (587) або неявний TLS (465)."""

    def __init__(self, settings: NotificationSettings) -> None:
        self._settings = settings

    def send(self, to_address: str, subject: str, body: str) -> bool:
        cfg = self._settings
        message = EmailMessage()
        message["From"] = cfg.smtp_from
        message["To"] = to_address
        message["Subject"] = subject
        message.set_content(body)
        try:
            context = ssl.create_default_context()
            if cfg.smtp_port == 465:
                client: smtplib.SMTP = smtplib.SMTP_SSL(
                    cfg.smtp_host,
                    cfg.smtp_port,
                    timeout=SMTP_TIMEOUT_SECONDS,
                    context=context,
                )
            else:
                client = smtplib.SMTP(
                    cfg.smtp_host, cfg.smtp_port, timeout=SMTP_TIMEOUT_SECONDS
                )
            with client:
                if cfg.smtp_port != 465 and cfg.smtp_starttls:
                    client.starttls(context=context)
                if cfg.smtp_user:
                    client.login(cfg.smtp_user, cfg.smtp_password)
                client.send_message(message)
            return True
        except (smtplib.SMTPException, OSError) as exc:
            logger.warning("SMTP-відправка не вдалася: %s", type(exc).__name__)
            return False
