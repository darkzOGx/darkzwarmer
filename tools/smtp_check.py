"""Generic SMTP connectivity + auth probe.

Reads the smtp: block from config.yaml and SMTP_USERNAME/SMTP_PASSWORD from
.env, then attempts a real auth handshake against the configured server.

  python tools/smtp_check.py                       # auth only (raw smtplib)
  python tools/smtp_check.py --send addr@x.com     # auth + send a test email
  python tools/smtp_check.py --via-transport       # construct sender.SmtpTransport
  python tools/smtp_check.py --via-transport --send addr@x.com  # send via transport
"""
from __future__ import annotations

import argparse
import os
import smtplib
import sys
from email.message import EmailMessage
from pathlib import Path

import yaml
from dotenv import load_dotenv

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))
load_dotenv(PROJECT / ".env")


def _smtp_cfg() -> dict:
    with open(PROJECT / "config.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)["smtp"]


def _from_addr() -> str:
    """Probe sends FROM a real fleet inbox. Those are verified sending
    identities (and real owned mailboxes on any provider); a fabricated
    address may be rejected by some providers as an unverified sender."""
    import database
    inboxes = database.all_inboxes()
    if not inboxes:
        raise RuntimeError("no fleet inboxes in DB to send the probe from")
    return inboxes[0]["email"]


def _raw_probe(cfg: dict, send_to: str | None) -> int:
    host, port = cfg["host"], int(cfg["port"])
    mode = str(cfg.get("tls_mode", "starttls")).lower()
    user, pwd = os.environ.get("SMTP_USERNAME"), os.environ.get("SMTP_PASSWORD")
    if not user or not pwd:
        print("FAIL  SMTP_USERNAME / SMTP_PASSWORD not set in env")
        return 2
    try:
        if mode == "ssl":
            smtp = smtplib.SMTP_SSL(host, port, timeout=15)
        else:
            smtp = smtplib.SMTP(host, port, timeout=15)
            smtp.ehlo()
            if mode == "starttls":
                smtp.starttls()
                smtp.ehlo()
        with smtp:
            smtp.login(user, pwd)
            print(f"OK    auth succeeded  {host}:{port} ({mode})")
            if send_to:
                msg = EmailMessage()
                msg["From"] = _from_addr()
                msg["To"] = send_to
                msg["Subject"] = "smtp_check probe"
                msg.set_content("smtp_check.py connectivity probe - ignore.")
                smtp.send_message(msg)
                print(f"OK    test message sent to {send_to}")
        return 0
    except Exception as exc:  # noqa: BLE001
        print(f"FAIL  {type(exc).__name__}: {exc}")
        return 1


def _transport_probe(cfg: dict, send_to: str | None) -> int:
    import sender
    try:
        t = sender.SmtpTransport(cfg)
    except Exception as exc:  # noqa: BLE001
        print(f"FAIL  SmtpTransport construction: {type(exc).__name__}: {exc}")
        return 1
    if not send_to:
        print("OK    SmtpTransport constructed (add --send <addr> to test a real send)")
        return 0
    msg = EmailMessage()
    msg["From"] = _from_addr()
    msg["To"] = send_to
    msg["Subject"] = "smtp_check via transport"
    msg.set_content("smtp_check.py --via-transport probe - ignore.")
    try:
        t.send(msg)
        print(f"OK    SmtpTransport.send delivered to {send_to}")
        return 0
    except Exception as exc:  # noqa: BLE001
        print(f"FAIL  SmtpTransport.send: {type(exc).__name__}: {exc}")
        return 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--send", metavar="ADDR", default=None)
    ap.add_argument("--via-transport", action="store_true")
    args = ap.parse_args()
    cfg = _smtp_cfg()
    if args.via_transport:
        return _transport_probe(cfg, args.send)
    return _raw_probe(cfg, args.send)


if __name__ == "__main__":
    sys.exit(main())
