"""Print a read-only domain report. Exit 2 if no usable database is available."""

from __future__ import annotations

import sqlite3
import sys
from collections import defaultdict
from contextlib import closing
from datetime import date, timedelta

import database

_INVENTORY = """
    SELECT i.domain, w.current_day, count(*)
      FROM inboxes i LEFT JOIN warmup_state w ON i.email = w.inbox_email
     GROUP BY i.domain, w.current_day
     ORDER BY i.domain, w.current_day
"""

# Log timestamps are UTC. Use local calendar dates, including today, even if
# the scheduler has not reset yesterday's counter or a DST change intervened.
_SENDS = """
    SELECT substr(from_email, instr(from_email, '@') + 1) AS domain,
           count(*) FILTER (WHERE date(sent_at, 'localtime') = :today),
           count(*) FILTER (WHERE date(sent_at, 'localtime') BETWEEN :first AND :today),
           count(*)
      FROM send_log GROUP BY domain
"""

_REPLIES = """
    SELECT substr(to_email, instr(to_email, '@') + 1) AS domain, count(*)
      FROM reply_log GROUP BY domain
"""


def report(today: date) -> str:
    """Group by domain, retaining historical addresses and inboxes without state."""
    if not database.DB_PATH.exists():
        raise FileNotFoundError(database.DB_PATH)
    bounds = {
        "today": today.isoformat(),
        "first": (today - timedelta(days=6)).isoformat(),
    }
    inventory = defaultdict(dict)
    uri = database.DB_PATH.resolve().as_uri() + "?mode=ro"
    with closing(
        sqlite3.connect(uri, uri=True, timeout=2, isolation_level=None)
    ) as conn:
        conn.execute("BEGIN")
        for domain, day, number in conn.execute(_INVENTORY):
            inventory[domain][day] = number
        sends = {domain: counts for domain, *counts in conn.execute(_SENDS, bounds)}
        replies = dict(conn.execute(_REPLIES))

    domains = sorted(inventory.keys() | sends.keys() | replies.keys())
    if not domains:
        return "No inboxes or activity yet. Configure your domains and run python setup.py."

    rows = [
        (
            "Domain",
            "Inboxes",
            "Day range",
            "Sent today",
            "Sent 7d",
            "All sent",
            "Replies",
        )
    ]
    breakdown = []
    for domain in domains:
        counts = inventory.get(domain, {})
        days = [day for day in counts if day is not None]
        span = str(days[0]) if days else "-"
        if len(days) > 1:
            span += f"-{days[-1]}"
        numbers = [*sends.get(domain, (0, 0, 0)), replies.get(domain, 0)]
        rows.append(
            (domain, str(sum(counts.values())), span, *(f"{n:,}" for n in numbers))
        )
        if counts:
            groups = [f"Day {day} ({counts[day]})" for day in days]
            if None in counts:
                groups.append(f"Unknown ({counts[None]})")
            breakdown.append((domain, ", ".join(groups)))

    widths = [max(map(len, column)) for column in zip(*rows)]
    lines = [f"darkzwarmer  /  {today} local", ""]
    for i, row in enumerate(rows):
        cells = [row[0].ljust(widths[0])]
        cells.extend(value.rjust(width) for value, width in zip(row[1:], widths[1:]))
        lines.append("  ".join(cells))
        if i == 0:
            lines.append("  ".join("-" * width for width in widths))
    lines.extend(
        ["", "7d includes today. Replies are lifetime totals by recipient domain."]
    )
    if breakdown:
        lines.extend(["", "Inboxes by warmup day"])
        lines.extend(f"{domain:<{widths[0]}}  {groups}" for domain, groups in breakdown)
    return "\n".join(lines)


def main() -> int:
    try:
        print(report(date.today()))
    except FileNotFoundError:
        print(
            "No warmup database. Run python setup.py after configuration or preview with "
            "python -m dashboard.",
            file=sys.stderr,
        )
        return 2
    except (sqlite3.Error, OSError):
        print(
            "Cannot read the warmup database. Check file access and schema or open "
            "python -m dashboard for setup checks.",
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
