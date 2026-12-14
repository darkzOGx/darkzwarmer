"""Synthetic history for the dashboard. All rows live in a private in-memory DB."""

from __future__ import annotations

import random
import sqlite3
from contextlib import closing
from datetime import UTC, date, datetime, time, timedelta
from functools import lru_cache

from database import _SCHEMA
from schedule_table import emails_for_day
from .snapshot import snapshot_from_connection

# A fixed reporting date keeps the tour and screenshots reproducible.
END = date(2026, 12, 11)
DOMAINS = [
    ("arcfield.test", 62, 8),
    ("brightline.test", 22, 6),
    ("cascade.test", 45, 7),
    ("daybreak.test", 16, 6),
    ("evergreen.test", 10, 5),
    ("folio.test", 6, 4),
]
NAMES = "alex.rivera maya.chen sam.patel nina.park luca.rossi jade.fox ben.owen ivy.hart".split()


def _utc(value: datetime) -> str:
    return value.astimezone(UTC).replace(tzinfo=None).isoformat(" ")


def _populate(db: sqlite3.Connection) -> None:
    rng = random.Random(42)
    ages = {}
    for domain, age, size in DOMAINS:
        for name in rng.sample(NAMES, size):
            address = f"{name}@{domain}"
            ages[address] = age
            created = datetime.combine(END - timedelta(days=age - 1), time(8))
            db.execute(
                "INSERT INTO inboxes(email,domain,first_name,last_name,created_at) VALUES(?,?,?,?,?)",
                (address, domain, *name.split("."), _utc(created)),
            )
            db.execute(
                "INSERT INTO warmup_state(inbox_email,current_day,last_reset_date) VALUES(?,?,?)",
                (address, age, END.isoformat()),
            )

    sends, replies = [], []
    for offset in range(59, -1, -1):
        day = END - timedelta(days=offset)
        if day.weekday() >= 5:
            continue
        volume = rng.uniform(0.52, 0.98)
        ratio = rng.uniform(0.55, 0.93)
        active = [email for email, age in ages.items() if age > offset]
        for sender in active:
            others = [a for a in active if a.split("@")[1] != sender.split("@")[1]]
            if not others or rng.random() < 0.06:
                continue
            count = round(
                emails_for_day(ages[sender] - offset) * volume * rng.uniform(0.75, 1)
            )
            for _ in range(count):
                at = datetime.combine(day, time(7)) + timedelta(
                    seconds=rng.randrange(43200)
                )
                to = rng.choice(others)
                mid = str(len(sends))
                sends.append((sender, to, "", mid, _utc(at), ages[sender] - offset))
                if rng.random() < ratio:
                    when = at + timedelta(minutes=rng.randint(30, 240))
                    replies.append((mid, "r" + mid, to, sender, _utc(when)))
    db.executemany("INSERT INTO send_log VALUES(NULL,?,?,?,?,?,?)", sends)
    db.executemany("INSERT INTO reply_log VALUES(NULL,?,?,?,?,?)", replies)


@lru_cache(maxsize=3)
def demo_snapshot(days: int) -> dict:
    with closing(sqlite3.connect(":memory:")) as db:
        db.row_factory = sqlite3.Row
        db.executescript(_SCHEMA)
        _populate(db)
        data = snapshot_from_connection(db, today=END, days=days)

    data["domains"] = [
        {"name": domain, "source": "Resend" if i in (1, 4) else "IMAP"}
        for i, (domain, _, _) in enumerate(DOMAINS)
    ]
    data["plan"] = {
        "start": 7,
        "end": 19,
        "poll": 15,
        "min_reply": 30,
        "max_reply": 240,
        "cap": 35,
    }
    data["checks"] = [
        {"title": title, "detail": detail, "ok": True}
        for title, detail in [
            ("Configuration", "Six sample domains use two receiving methods."),
            ("Local database", "The example database is held entirely in memory."),
            ("Domain inventory", "All 36 inboxes belong to configured domains."),
            ("Warmup schedule", "The example uses a 12-hour weekday send window."),
            ("SMTP transport", "The example uses STARTTLS on port 587."),
            (
                "IMAP catch-alls",
                "Four sample domains use dedicated catch-all mailboxes.",
            ),
            ("Resend queue", "Two sample domains share a queue."),
        ]
    ]
    return data
