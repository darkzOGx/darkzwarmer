"""One read-only view of the scheduler's SQLite inventory and event logs."""

from __future__ import annotations

import heapq
import sqlite3
from contextlib import closing
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path


_ACTIVITY_LIMIT = 200

_INBOXES = """
    SELECT i.email, i.domain, w.current_day AS day, w.last_reset_date AS reset,
           date(i.created_at, 'localtime') AS created
      FROM inboxes i LEFT JOIN warmup_state w ON w.inbox_email = i.email
     ORDER BY i.domain, i.email
"""

# Count matches on the original send's date, even if the reply came later.
# reply_log.original_message_id is unique, so the join cannot inflate sends.
_EVENTS = """
    SELECT s.sent_at, s.id, 'send', s.from_email, s.to_email,
           r.id IS NOT NULL, date(s.sent_at, 'localtime')
      FROM send_log s LEFT JOIN reply_log r ON r.original_message_id = s.message_id
     WHERE s.sent_at >= :start AND s.sent_at < :end
    UNION ALL
    SELECT replied_at, id, 'reply', from_email, to_email,
           0, date(replied_at, 'localtime')
      FROM reply_log
     WHERE replied_at >= :start AND replied_at < :end
"""


def _local_midnight_utc(day: date) -> str:
    # Convert each local midnight separately. A DST day can be 23 or 25 hours.
    utc = datetime.combine(day, time.min).astimezone(UTC)
    return utc.replace(tzinfo=None).isoformat(" ")


def _totals() -> dict[str, int]:
    return {"sent": 0, "replies": 0, "matched": 0}


def read_snapshot(path: Path, *, today: date | None = None, days: int = 14) -> dict:
    """Read a consistent snapshot without changing the runtime database."""
    if not path.is_file():
        raise FileNotFoundError(path)
    # database.connect() would create a missing database and change journal mode.
    # Keep WAL visibility and a single consistent read transaction across queries.
    uri = path.resolve().as_uri() + "?mode=ro"
    with closing(
        sqlite3.connect(uri, uri=True, timeout=2, isolation_level=None)
    ) as conn:
        conn.execute("BEGIN")
        return snapshot_from_connection(conn, today=today, days=days)


def snapshot_from_connection(
    conn: sqlite3.Connection, *, today: date | None = None, days: int = 14
) -> dict:
    """Summarize local calendar days ending today and the preceding equal period.

    The inventory reflects stored state. Calendar totals come exclusively from
    timestamped events since the scheduler's daily counters may be stale. The
    caller owns the connection and transaction.
    """
    if days < 1:
        raise ValueError("days must be positive")

    span = timedelta(days=days)
    end = (today or date.today()) + timedelta(days=1)
    start = end - span
    bounds = {
        "start": _local_midnight_utc(start - span),
        "end": _local_midnight_utc(end),
    }
    daily = {}
    for i in range(days):
        key = (start + timedelta(days=i)).isoformat()
        daily[key] = {"date": key, **_totals(), "active": 0}
    previous = _totals()
    previous_senders = set()
    daily_senders = set()
    recent = []

    with closing(conn.cursor()) as cursor:
        cursor.row_factory = sqlite3.Row
        inboxes = [dict(row) for row in cursor.execute(_INBOXES)]
        counts = {row["email"]: _totals() for row in inboxes}
        cursor.row_factory = None
        for at, event_id, kind, sender, recipient, matched, day in cursor.execute(
            _EVENTS, bounds
        ):
            metric = "sent" if kind == "send" else "replies"
            if day not in daily:
                previous[metric] += 1
                previous["matched"] += matched
                if kind == "send":
                    previous_senders.add(sender)
                continue

            if sender not in counts:
                counts[sender] = _totals()
            for bucket in (daily[day], counts[sender]):
                bucket[metric] += 1
                bucket["matched"] += matched
            if kind == "send" and (day, sender) not in daily_senders:
                daily_senders.add((day, sender))
                daily[day]["active"] += 1

            # Stream both logs once. Keep only the newest events, ordered by
            # UTC timestamp even when insertion order differs or DST ends.
            event = (at, event_id, kind, sender, recipient)
            if len(recent) < _ACTIVITY_LIMIT:
                heapq.heappush(recent, event)
            else:
                heapq.heappushpop(recent, event)

    previous["active"] = len(previous_senders)
    activity = [
        {
            "kind": kind,
            "from": sender,
            "to": recipient,
            "at": datetime.fromisoformat(at)
            .replace(tzinfo=UTC)
            .astimezone()
            .isoformat(),
        }
        for at, _, kind, sender, recipient in sorted(recent, reverse=True)
    ]
    return {
        "inboxes": inboxes,
        "series": list(daily.values()),
        "counts": counts,
        "previous": previous,
        "activity": activity,
    }
