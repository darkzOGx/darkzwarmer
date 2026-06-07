from __future__ import annotations

import os

import database
import scheduler as sched


BASE_CFG = {
    "smtp": {"host": "h", "port": 587, "tls_mode": "starttls"},
    "warmup": {
        "inboxes_per_domain": 1,
        "send_window_start_hour": 7, "send_window_end_hour": 19,
        "min_send_delay_seconds": 120, "max_send_delay_seconds": 480,
        "reply_min_delay_minutes": 30, "reply_max_delay_minutes": 240,
        "imap_poll_interval_minutes": 15,
        "steady_state_emails_per_day": 35,
        "max_sends_per_inbox_per_day": 30,
    },
    "domains": [
        {"name": "example-a.com", "imap_host": "imap.example-net.com", "imap_port": 993},
        {"name": "newdomain.com", "source": "resend"},
    ],
}


def test_init_tolerates_resend_domain_without_imap(temp_db, monkeypatch):
    monkeypatch.setenv("SMTP_USERNAME", "u")
    monkeypatch.setenv("SMTP_PASSWORD", "p")
    w = sched.Warmup(BASE_CFG)  # must not raise
    assert "example-a.com" in w._imap_host_by_domain
    assert "newdomain.com" not in w._imap_host_by_domain


def test_poll_all_invokes_resend_drain(temp_db, monkeypatch):
    monkeypatch.setenv("SMTP_USERNAME", "u")
    monkeypatch.setenv("SMTP_PASSWORD", "p")
    w = sched.Warmup(BASE_CFG)
    captured = {}
    monkeypatch.setattr(
        sched.resend_source, "drain",
        lambda **kw: captured.update(kw) or 0,
    )
    # No catch-all creds configured -> IMAP loop is a no-op; drain still runs.
    w.poll_all()
    assert captured, "resend_source.drain was not called by poll_all"
    assert captured.get("smtp") is w.smtp
    assert captured.get("reply_delay_minutes") == w.reply_range
    assert captured.get("content_module") is sched.content_module
