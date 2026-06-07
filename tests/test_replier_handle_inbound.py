"""Behavior contract for replier.handle_inbound_message.

These pin the exact decision sequence currently inlined in poll_domain so the
extraction cannot regress the live IMAP path.
"""
from __future__ import annotations

from email.message import EmailMessage

import database
import replier


def _inbox(temp_db, email, domain, first="Emma", last="Jones"):
    database.insert_inbox(email, domain, first, last)
    return database.inbox_by_email(email)


def _msg(from_addr, to_addr, subject, message_id):
    m = EmailMessage()
    m["From"] = from_addr
    m["To"] = to_addr
    m["Subject"] = subject
    m["Message-ID"] = message_id
    m.set_content("hi")
    return m


class _FakeSmtp:
    def __init__(self):
        self.sent = []

    def send(self, msg):
        self.sent.append(msg)


class _Content:
    @staticmethod
    def generate_reply(email, first_name, original_subject):
        return ("Re: " + original_subject, "body", "tplkey")


def test_not_our_mail_is_marked_processed_no_reply(temp_db):
    target = _inbox(temp_db, "emma.jones@example-a.com", "example-a.com")
    msg = _msg("outsider@elsewhere.com", "emma.jones@example-a.com",
               "Hello", "<not-ours@elsewhere.com>")
    status = replier.handle_inbound_message(
        msg, "src", "uid-1",
        {"emma.jones@example-a.com": target},
        _FakeSmtp(), (30, 240), _Content(),
    )
    assert status == replier.STATUS_NOT_OURS
    assert database.is_processed("src", "uid-1") is True


def test_duplicate_uid_short_circuits(temp_db):
    target = _inbox(temp_db, "emma.jones@example-a.com", "example-a.com")
    database.mark_processed("src", "uid-dup", "<x@y>")
    status = replier.handle_inbound_message(
        _msg("a@b.com", "emma.jones@example-a.com", "S", "<x@y>"),
        "src", "uid-dup", {"emma.jones@example-a.com": target},
        _FakeSmtp(), (30, 240), _Content(),
    )
    assert status == replier.STATUS_DUPLICATE


def test_our_mail_schedules_reply(temp_db, monkeypatch):
    target = _inbox(temp_db, "emma.jones@example-a.com", "example-a.com")
    database.log_send("emma.jones@example-a.com", "x@example-b.com",
                      "Subject A", "<ours-123@example-a.com>", 4)
    captured = {}

    def fake_delay(smtp, from_inbox, to_email, to_first, subj, mid, rng, cm):
        captured.update(to_email=to_email, mid=mid, from_email=from_inbox["email"])

    monkeypatch.setattr(replier, "_schedule_delayed_reply", fake_delay)
    status = replier.handle_inbound_message(
        _msg("x@example-b.com", "emma.jones@example-a.com", "Subject A",
             "<ours-123@example-a.com>"),
        "src", "uid-2", {"emma.jones@example-a.com": target},
        _FakeSmtp(), (30, 240), _Content(),
    )
    assert status == replier.STATUS_SCHEDULED
    assert captured["to_email"] == "x@example-b.com"
    assert captured["mid"] == "<ours-123@example-a.com>"
    assert database.is_processed("src", "uid-2") is True


def test_sender_equals_target_is_skipped(temp_db, monkeypatch):
    target = _inbox(temp_db, "emma.jones@example-a.com", "example-a.com")
    database.log_send("emma.jones@example-a.com", "z@x.com",
                      "S", "<ours-9@example-a.com>", 3)
    monkeypatch.setattr(replier, "_schedule_delayed_reply",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("no reply")))
    status = replier.handle_inbound_message(
        _msg("emma.jones@example-a.com", "emma.jones@example-a.com",
             "S", "<ours-9@example-a.com>"),
        "src", "uid-3", {"emma.jones@example-a.com": target},
        _FakeSmtp(), (30, 240), _Content(),
    )
    assert status == replier.STATUS_SELF


def test_already_replied_is_skipped(temp_db, monkeypatch):
    target = _inbox(temp_db, "emma.jones@example-a.com", "example-a.com")
    database.log_send("emma.jones@example-a.com", "p@q.com",
                      "S", "<ours-r@example-a.com>", 2)
    database.log_reply("<ours-r@example-a.com>", "<reply@example-a.com>",
                       "emma.jones@example-a.com", "p@q.com")
    monkeypatch.setattr(replier, "_schedule_delayed_reply",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("no reply")))
    status = replier.handle_inbound_message(
        _msg("p@q.com", "emma.jones@example-a.com", "S", "<ours-r@example-a.com>"),
        "src", "uid-4", {"emma.jones@example-a.com": target},
        _FakeSmtp(), (30, 240), _Content(),
    )
    assert status == replier.STATUS_ALREADY_REPLIED


def test_no_matching_fleet_inbox_returns_no_target(temp_db):
    target = _inbox(temp_db, "emma.jones@example-a.com", "example-a.com")
    database.log_send("emma.jones@example-a.com", "q@example-b.com",
                      "S", "<ours-nt@example-a.com>", 5)
    # Message-ID is ours (in send_log) but the To address is not a fleet inbox.
    msg = _msg("q@example-b.com", "nobody@example-a.com", "S",
               "<ours-nt@example-a.com>")
    status = replier.handle_inbound_message(
        msg, "src", "uid-nt",
        {"emma.jones@example-a.com": target},
        _FakeSmtp(), (30, 240), _Content(),
    )
    assert status == replier.STATUS_NO_TARGET
    assert database.is_processed("src", "uid-nt") is True
