"""Turning a rendered issue into email: .eml files always, SMTP when configured.

SMTP settings come from the environment so no credentials live in the
workspace: FRIDAY_SMTP_HOST, FRIDAY_SMTP_PORT (default 587; 465 = implicit
TLS), FRIDAY_SMTP_USER, FRIDAY_SMTP_PASS.
"""

from __future__ import annotations

import os
import smtplib
from email.message import EmailMessage
from pathlib import Path

from . import UserError


def build_email(
    *, subject: str, text: str, html: str, from_addr: str, to: list[str]
) -> EmailMessage:
    if not from_addr:
        raise UserError('no sender — set [newsletter] from = "Name <you@example.com>"')
    if not to:
        raise UserError("no recipients — pass --to or set [newsletter] to = [...]")
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = from_addr
    msg["To"] = ", ".join(to)
    msg.set_content(text)
    msg.add_alternative(html, subtype="html")
    return msg


def write_eml(msg: EmailMessage, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(msg.as_bytes())
    return path


def send_smtp(msg: EmailMessage) -> str:
    host = os.environ.get("FRIDAY_SMTP_HOST", "")
    if not host:
        raise UserError(
            "SMTP not configured — export FRIDAY_SMTP_HOST/PORT/USER/PASS, "
            "or use `newsletter eml` and send from your mail client"
        )
    port = int(os.environ.get("FRIDAY_SMTP_PORT", "587"))
    user = os.environ.get("FRIDAY_SMTP_USER", "")
    password = os.environ.get("FRIDAY_SMTP_PASS", "")
    try:
        if port == 465:
            server: smtplib.SMTP = smtplib.SMTP_SSL(host, port, timeout=30)
        else:
            server = smtplib.SMTP(host, port, timeout=30)
            server.starttls()
        with server:
            if user:
                server.login(user, password)
            server.send_message(msg)
    except (smtplib.SMTPException, OSError) as exc:
        raise UserError(f"SMTP send failed: {exc}") from exc
    return f"sent via {host}:{port} to {msg['To']}"
