"""SMTP delivery with TLS by default and credentials from settings (never logged)."""

from __future__ import annotations

import logging
import smtplib
import ssl
from email.message import EmailMessage

from nauto.server.settings import SmtpSettings

__all__ = ["send"]

logger = logging.getLogger("nauto.server.mail")


def send(message: EmailMessage, smtp: SmtpSettings) -> bool:
    """Send ``message``; returns False (and logs) when mail is not configured."""
    if smtp.host is None:
        logger.warning("NAUTO_SMTP_HOST is not set; report for %s not emailed", message["To"])
        return False
    context = ssl.create_default_context()
    client: smtplib.SMTP
    if smtp.ssl:
        client = smtplib.SMTP_SSL(smtp.host, smtp.port, timeout=smtp.timeout, context=context)
    else:
        client = smtplib.SMTP(smtp.host, smtp.port, timeout=smtp.timeout)
    with client:
        if smtp.starttls and not smtp.ssl:
            client.starttls(context=context)
        if smtp.username and smtp.password is not None:
            client.login(smtp.username, smtp.password.get_secret_value())
        client.send_message(message)
    return True
