"""Outbound warmup sender — configurable SMTP transport.

Each call to send_one() picks a random cross-domain recipient, generates content,
sends via the configured SMTP server, and logs the send. Caller (the scheduler)
is responsible for respecting daily quotas and spreading sends across the
7am–7pm local window.
"""
from __future__ import annotations

import logging
import os
import random
import smtplib
import time
from email.message import EmailMessage
from email.utils import make_msgid

import database
from schedule_table import emails_for_day

log = logging.getLogger(__name__)


class SmtpTransport:
    """Configurable SMTP sender. One fresh connection per send — most
    providers are fine with this, and a one-shot connection avoids the
    long-idle-timeout problems of holding a session open across hours of
    scheduler gaps. tls_mode: starttls | ssl | plain."""

    def __init__(self, smtp_cfg: dict) -> None:
        self.host = smtp_cfg["host"]
        self.port = int(smtp_cfg["port"])
        self.tls_mode = str(smtp_cfg.get("tls_mode", "starttls")).lower()
        if self.tls_mode not in ("starttls", "ssl", "plain"):
            raise ValueError(
                f"smtp.tls_mode must be starttls|ssl|plain, got {self.tls_mode!r}"
            )
        self.username = os.environ["SMTP_USERNAME"]
        self.password = os.environ["SMTP_PASSWORD"]

    def send(self, msg: EmailMessage) -> None:
        if self.tls_mode == "ssl":
            with smtplib.SMTP_SSL(self.host, self.port, timeout=30) as smtp:
                smtp.login(self.username, self.password)
                smtp.send_message(msg)
            return
        with smtplib.SMTP(self.host, self.port, timeout=30) as smtp:
            smtp.ehlo()
            if self.tls_mode == "starttls":
                smtp.starttls()
                smtp.ehlo()
            smtp.login(self.username, self.password)
            smtp.send_message(msg)


def _pick_recipient(from_domain: str):
    """Random inbox from any domain other than the sender's."""
    pool = database.inboxes_not_in_domain(from_domain)
    return random.choice(pool) if pool else None


def build_message(
    from_email: str,
    from_first: str,
    to_email: str,
    to_first: str,
    subject: str,
    body: str,
) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = f"{from_first} <{from_email}>"
    msg["To"] = f"{to_first} <{to_email}>"
    msg["Subject"] = subject
    # The domain part of the message-id matters for some receivers — use the sender's domain.
    sender_domain = from_email.split("@", 1)[1]
    msg["Message-ID"] = make_msgid(domain=sender_domain)
    msg.set_content(body)
    return msg


def send_one(smtp: SmtpTransport, sender_row, content_module, daily_cap: int | None = None) -> bool:
    """Send a single warmup email from `sender_row` to a random cross-domain inbox.

    `daily_cap` clamps the ramp (e.g. while a new SMTP account has a low daily limit).
    Returns True on success, False if there's nothing to do or send failed after retry.
    """
    database.roll_day_if_needed(sender_row["email"])
    state = database.get_state(sender_row["email"])
    if not state:
        return False

    quota = emails_for_day(state["current_day"], cap=daily_cap)
    if state["emails_sent_today"] >= quota:
        return False

    recipient = _pick_recipient(sender_row["domain"])
    if not recipient:
        log.warning("[SEND] no cross-domain recipient available for %s", sender_row["email"])
        return False

    subject, body, _tpl = content_module.generate_send(
        sender_row["email"], sender_row["first_name"], recipient["first_name"]
    )
    msg = build_message(
        sender_row["email"], sender_row["first_name"],
        recipient["email"], recipient["first_name"],
        subject, body,
    )

    for attempt in (1, 2):
        try:
            smtp.send(msg)
            database.increment_sent(sender_row["email"])
            database.log_send(
                sender_row["email"], recipient["email"], subject,
                msg["Message-ID"], state["current_day"],
            )
            log.info(
                "[SEND] %s -> %s | Subject: %s | Day %d | %d/%d today",
                sender_row["email"], recipient["email"], subject,
                state["current_day"], state["emails_sent_today"] + 1, quota,
            )
            return True
        except Exception as exc:  # noqa: BLE001 — we want to swallow per-send failures
            log.error("[SEND-FAIL attempt %d] %s -> %s: %s",
                      attempt, sender_row["email"], recipient["email"], exc)
            if attempt == 1:
                time.sleep(60)
    return False
