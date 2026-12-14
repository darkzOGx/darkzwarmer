"""Terminal report behavior against disposable SQLite databases."""

import sqlite3
from datetime import UTC, date, datetime, time, timedelta

import database
import status
from dashboard.snapshot import read_snapshot


def test_missing_database_is_not_created(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "missing.db")
    assert status.main() == 2
    assert "python -m dashboard" in capsys.readouterr().err
    assert not list(tmp_path.iterdir())


def test_unreadable_database_shows_guidance(tmp_path, monkeypatch, capsys):
    db = tmp_path / "bad.db"
    db.write_bytes(b"invalid database contents")
    monkeypatch.setattr(database, "DB_PATH", db)
    assert status.main() == 2
    message = capsys.readouterr().err
    assert (
        "python -m dashboard" in message and "invalid database contents" not in message
    )
    assert db.read_bytes() == b"invalid database contents"


def test_empty_database_offers_setup(temp_db, capsys):
    assert status.main() == 0
    assert "python setup.py" in capsys.readouterr().out


def test_log_counts_agree_with_dashboard_and_cover_incomplete_inventory(temp_db):
    # Includes the autumn DST transition on hosts in North America.
    today = date(2026, 11, 2)
    for local in ("a", "b", "c", "d"):
        temp_db.insert_inbox(f"{local}@alpha.test", "alpha.test", "First", "Last")
    temp_db.insert_inbox("e@quiet.test", "quiet.test", "First", "Last")
    with temp_db.connect() as conn:
        conn.execute("UPDATE warmup_state SET emails_sent_today = 900")
        conn.execute(
            "UPDATE warmup_state SET current_day = 12 WHERE inbox_email = 'c@alpha.test'"
        )
        conn.execute("DELETE FROM warmup_state WHERE inbox_email = 'd@alpha.test'")
        # The first and last fall outside the selected seven local days.
        for i, (days, clock) in enumerate(
            [
                (-7, time(23, 59, 59)),
                (-6, time.min),
                (-1, time(23, 59, 59)),
                (0, time.min),
                (0, time(23, 59, 59)),
                (1, time.min),
            ]
        ):
            local = datetime.combine(today + timedelta(days=days), clock)
            at = local.astimezone(UTC).replace(tzinfo=None).isoformat(" ")
            conn.execute(
                "INSERT INTO send_log (from_email, to_email, subject, message_id, day_number, sent_at) "
                "VALUES ('a@alpha.test', 'x@quiet.test', 'private subject', ?, 1, ?)",
                (f"id-{i}", at),
            )
    temp_db.log_reply("id-1", "reply1", "x@quiet.test", "a@alpha.test")
    temp_db.log_reply("id-2", "reply2", "x@quiet.test", "z@retired.test")
    result = status.report(today)
    rows = [line.split() for line in result.splitlines()]
    assert ["alpha.test", "4", "1-12", "2", "4", "6", "1"] in rows
    assert ["quiet.test", "1", "1", "0", "0", "0", "0"] in rows
    assert ["retired.test", "0", "-", "0", "0", "0", "1"] in rows
    assert "Day 1 (2), Day 12 (1), Unknown (1)" in result
    assert "private subject" not in result and "@" not in result
    snapshot = read_snapshot(temp_db.DB_PATH, days=7, today=today)
    assert snapshot["series"][-1]["sent"] == 2
    assert snapshot["counts"]["a@alpha.test"]["sent"] == 4


def test_log_only_domain_single_read_transaction(temp_db, monkeypatch):
    temp_db.log_send("a@old.test", "x@other.test", "Hello", "old", 1)
    connect = sqlite3.connect
    statements = []

    def traced(path, **kwargs):
        assert path.endswith("?mode=ro") and kwargs["uri"]
        conn = connect(path, **kwargs)
        conn.set_trace_callback(statements.append)
        return conn

    monkeypatch.setattr(sqlite3, "connect", traced)
    result = status.report(date.today())
    assert "old.test" in result and "Inboxes by warmup day" not in result
    assert statements[0] == "BEGIN"
    assert all(sql.strip().startswith("SELECT") for sql in statements[1:])
