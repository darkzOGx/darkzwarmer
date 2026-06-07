"""SQLite layer for the warmup system.

Schema:
  inboxes        — one row per generated mailbox
  send_log       — every outbound warmup email
  reply_log      — every auto-reply we sent in response to an inbound message
  warmup_state   — per-inbox daily counter + ramp-up day
  processed_msgs — IMAP UIDs we've already seen, so we never reply twice
"""
from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Iterable, Iterator, Optional

DB_PATH = Path(__file__).resolve().parent / "warmup.db"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS inboxes (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    email       TEXT NOT NULL UNIQUE,
    domain      TEXT NOT NULL,
    first_name  TEXT NOT NULL,
    last_name   TEXT NOT NULL,
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS send_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    from_email  TEXT NOT NULL,
    to_email    TEXT NOT NULL,
    subject     TEXT NOT NULL,
    message_id  TEXT NOT NULL,
    sent_at     TEXT NOT NULL DEFAULT (datetime('now')),
    day_number  INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_send_log_from ON send_log(from_email);
CREATE INDEX IF NOT EXISTS idx_send_log_msgid ON send_log(message_id);

CREATE TABLE IF NOT EXISTS reply_log (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    original_message_id TEXT NOT NULL,
    reply_message_id    TEXT NOT NULL,
    from_email          TEXT NOT NULL,
    to_email            TEXT NOT NULL,
    replied_at          TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_reply_log_orig ON reply_log(original_message_id);

CREATE TABLE IF NOT EXISTS warmup_state (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    inbox_email         TEXT NOT NULL UNIQUE,
    current_day         INTEGER NOT NULL DEFAULT 1,
    emails_sent_today   INTEGER NOT NULL DEFAULT 0,
    last_reset_date     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS processed_msgs (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    inbox_email   TEXT NOT NULL,
    imap_uid      TEXT NOT NULL,
    message_id    TEXT,
    processed_at  TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(inbox_email, imap_uid)
);

CREATE TABLE IF NOT EXISTS template_history (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    inbox_email   TEXT NOT NULL,
    kind          TEXT NOT NULL,           -- 'send' or 'reply'
    template_key  TEXT NOT NULL,
    used_at       TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_template_history ON template_history(inbox_email, kind);
"""

_lock = threading.Lock()


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    """Single-writer SQLite handle. APScheduler may fire jobs from multiple threads;
    a process-wide lock keeps writes serialized without bringing in an ORM."""
    with _lock:
        conn = sqlite3.connect(DB_PATH, timeout=30, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            yield conn
        finally:
            conn.close()


def init_db() -> None:
    with connect() as conn:
        conn.executescript(_SCHEMA)


# ----- inboxes -----

def insert_inbox(email: str, domain: str, first_name: str, last_name: str) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO inboxes (email, domain, first_name, last_name) VALUES (?,?,?,?)",
            (email, domain, first_name, last_name),
        )
        conn.execute(
            "INSERT OR IGNORE INTO warmup_state (inbox_email, current_day, last_reset_date) VALUES (?, 1, ?)",
            (email, date.today().isoformat()),
        )


def all_inboxes() -> list[sqlite3.Row]:
    with connect() as conn:
        return list(conn.execute("SELECT * FROM inboxes ORDER BY domain, email"))


def inboxes_for_domain(domain: str) -> list[sqlite3.Row]:
    with connect() as conn:
        return list(conn.execute("SELECT * FROM inboxes WHERE domain = ?", (domain,)))


def inboxes_not_in_domain(domain: str) -> list[sqlite3.Row]:
    with connect() as conn:
        return list(conn.execute("SELECT * FROM inboxes WHERE domain != ?", (domain,)))


# ----- send / reply logs -----

def log_send(from_email: str, to_email: str, subject: str, message_id: str, day_number: int) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO send_log (from_email, to_email, subject, message_id, day_number) VALUES (?,?,?,?,?)",
            (from_email, to_email, subject, message_id, day_number),
        )


def log_reply(original_message_id: str, reply_message_id: str, from_email: str, to_email: str) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO reply_log (original_message_id, reply_message_id, from_email, to_email) "
            "VALUES (?,?,?,?)",
            (original_message_id, reply_message_id, from_email, to_email),
        )


def already_replied(original_message_id: str) -> bool:
    with connect() as conn:
        row = conn.execute(
            "SELECT 1 FROM reply_log WHERE original_message_id = ? LIMIT 1",
            (original_message_id,),
        ).fetchone()
        return row is not None


def find_send_by_message_id(message_id: str) -> Optional[sqlite3.Row]:
    with connect() as conn:
        return conn.execute(
            "SELECT * FROM send_log WHERE message_id = ? LIMIT 1", (message_id,)
        ).fetchone()


def sends_without_replies(within_hours: int = 24) -> list[sqlite3.Row]:
    """Sends in the last N hours that have no matching reply_log row yet.

    Used on startup to re-schedule replies for messages whose reply threads were
    killed by a crash/restart. Older sends are intentionally excluded — by the
    time the warmup network is more than a day past a message, replying late
    looks weirder than not replying at all.
    """
    with connect() as conn:
        return list(conn.execute(
            "SELECT s.* FROM send_log s "
            "LEFT JOIN reply_log r ON s.message_id = r.original_message_id "
            "WHERE r.original_message_id IS NULL "
            "  AND s.sent_at > datetime('now', ?) ",
            (f"-{int(within_hours)} hours",),
        ))


def inbox_by_email(email: str) -> Optional[sqlite3.Row]:
    with connect() as conn:
        return conn.execute("SELECT * FROM inboxes WHERE email = ? LIMIT 1", (email,)).fetchone()


# ----- warmup state -----

def get_state(inbox_email: str) -> Optional[sqlite3.Row]:
    with connect() as conn:
        return conn.execute(
            "SELECT * FROM warmup_state WHERE inbox_email = ?", (inbox_email,)
        ).fetchone()


def all_states() -> list[sqlite3.Row]:
    with connect() as conn:
        return list(conn.execute("SELECT * FROM warmup_state"))


def increment_sent(inbox_email: str) -> None:
    with connect() as conn:
        conn.execute(
            "UPDATE warmup_state SET emails_sent_today = emails_sent_today + 1 WHERE inbox_email = ?",
            (inbox_email,),
        )


def roll_day_if_needed(inbox_email: str) -> None:
    """If the last_reset_date isn't today, advance day_number by 1 and zero the counter."""
    today_iso = date.today().isoformat()
    with connect() as conn:
        row = conn.execute(
            "SELECT current_day, last_reset_date FROM warmup_state WHERE inbox_email = ?",
            (inbox_email,),
        ).fetchone()
        if not row:
            return
        if row["last_reset_date"] != today_iso:
            # Compute how many days elapsed so we don't lose ground if the process was stopped.
            last = datetime.fromisoformat(row["last_reset_date"]).date()
            days_elapsed = (date.today() - last).days
            new_day = max(row["current_day"] + days_elapsed, 1)
            conn.execute(
                "UPDATE warmup_state SET current_day = ?, emails_sent_today = 0, last_reset_date = ? "
                "WHERE inbox_email = ?",
                (new_day, today_iso, inbox_email),
            )


# ----- IMAP dedup -----

def mark_processed(inbox_email: str, imap_uid: str, message_id: Optional[str]) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO processed_msgs (inbox_email, imap_uid, message_id) VALUES (?,?,?)",
            (inbox_email, imap_uid, message_id),
        )


def is_processed(inbox_email: str, imap_uid: str) -> bool:
    with connect() as conn:
        row = conn.execute(
            "SELECT 1 FROM processed_msgs WHERE inbox_email = ? AND imap_uid = ? LIMIT 1",
            (inbox_email, imap_uid),
        ).fetchone()
        return row is not None


# ----- template history (avoid same template twice in a row) -----

def last_template(inbox_email: str, kind: str) -> Optional[str]:
    with connect() as conn:
        row = conn.execute(
            "SELECT template_key FROM template_history WHERE inbox_email = ? AND kind = ? "
            "ORDER BY id DESC LIMIT 1",
            (inbox_email, kind),
        ).fetchone()
        return row["template_key"] if row else None


def record_template(inbox_email: str, kind: str, template_key: str) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO template_history (inbox_email, kind, template_key) VALUES (?,?,?)",
            (inbox_email, kind, template_key),
        )
