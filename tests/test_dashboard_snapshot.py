import sqlite3
from contextlib import closing
from datetime import UTC, date, datetime, timedelta

import pytest

import database
from dashboard.snapshot import read_snapshot, snapshot_from_connection


TODAY = date(2026, 3, 9)
A = "alex@a.test"
B = "beck@b.test"
C = "casey@c.test"


def utc_stamp(local):
    return local.astimezone(UTC).replace(tzinfo=None).isoformat(" ")


def add_send(conn, when, message_id, sender=A):
    conn.execute(
        """INSERT INTO send_log (from_email, to_email, subject, message_id, sent_at, day_number)
           VALUES (?, ?, 'private subject', ?, ?, 1)""",
        (sender, B, message_id, utc_stamp(when)),
    )


def add_reply(conn, when, original):
    conn.execute(
        """INSERT INTO reply_log (from_email, to_email, original_message_id, reply_message_id, replied_at)
           VALUES (?, ?, ?, ?, ?)""",
        (B, A, original, f"reply-{original}", utc_stamp(when)),
    )


def test_missing_and_invalid_databases(tmp_path):
    path = tmp_path / "empty #1.db"
    with pytest.raises(FileNotFoundError):
        read_snapshot(path)
    assert not path.exists()
    path.write_bytes(b"unreadable")
    with pytest.raises(sqlite3.Error):
        read_snapshot(path)
    assert path.read_bytes() == b"unreadable"


def test_empty_window(temp_db):
    snapshot = read_snapshot(temp_db.DB_PATH, today=TODAY)
    assert len(snapshot["series"]) == 14
    assert snapshot["series"][0]["date"] == "2026-02-24"
    assert snapshot["series"][-1] == {
        "date": "2026-03-09",
        "sent": 0,
        "replies": 0,
        "matched": 0,
        "active": 0,
    }
    assert snapshot["previous"] == {"sent": 0, "replies": 0, "matched": 0, "active": 0}
    assert snapshot["inboxes"] == snapshot["activity"] == []
    assert snapshot["counts"] == {}
    with pytest.raises(ValueError):
        read_snapshot(temp_db.DB_PATH, days=0)


def test_in_memory_snapshot_preserves_caller_transaction_and_row_factory():
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.executescript(database._SCHEMA)
        add_send(conn, datetime(2026, 3, 9), "in-memory")
        snapshot = snapshot_from_connection(conn, today=TODAY)
        assert snapshot["series"][-1]["sent"] == 1
        assert conn.in_transaction
        assert conn.row_factory is None
        conn.rollback()
        assert snapshot_from_connection(conn, today=TODAY)["activity"] == []


def test_local_days_reply_attribution_and_partial_inventory(temp_db):
    temp_db.insert_inbox(A, "a.test", "Alex", "A")
    temp_db.insert_inbox(B, "b.test", "Beck", "B")
    with temp_db.connect() as conn:
        conn.execute(
            "UPDATE inboxes SET created_at = ?", (utc_stamp(datetime(2026, 3, 1, 23)),)
        )
        conn.execute("DELETE FROM warmup_state WHERE inbox_email = ?", (B,))
        conn.execute(
            "UPDATE warmup_state SET current_day=3, last_reset_date='2026-03-03', emails_sent_today=99"
        )
        add_send(conn, datetime(2026, 3, 3, 23, 59, 59), "too-early")
        add_send(conn, datetime(2026, 3, 4), "past")
        add_send(conn, datetime(2026, 3, 5), "unmatched")
        add_reply(conn, datetime(2026, 3, 6), "too-early")
        add_send(conn, datetime(2026, 3, 7), "one")
        add_send(conn, datetime(2026, 3, 7, 1), "two")
        add_send(conn, datetime(2026, 3, 7, 2), "three", sender=C)
        add_reply(conn, datetime(2026, 3, 7, 3), "past")
        add_reply(conn, datetime(2026, 3, 8, 23, 59, 59), "one")
        add_reply(conn, datetime(2026, 3, 10), "two")
        add_send(conn, datetime(2026, 3, 10), "too-late")

    snapshot = read_snapshot(temp_db.DB_PATH, today=TODAY, days=3)
    assert snapshot["inboxes"] == [
        {
            "email": A,
            "domain": "a.test",
            "day": 3,
            "reset": "2026-03-03",
            "created": "2026-03-01",
        },
        {
            "email": B,
            "domain": "b.test",
            "day": None,
            "reset": None,
            "created": "2026-03-01",
        },
    ]
    assert snapshot["previous"] == {"sent": 2, "replies": 1, "matched": 1, "active": 1}
    assert snapshot["series"] == [
        {"date": "2026-03-07", "sent": 3, "replies": 1, "matched": 2, "active": 2},
        {"date": "2026-03-08", "sent": 0, "replies": 1, "matched": 0, "active": 0},
        {"date": "2026-03-09", "sent": 0, "replies": 0, "matched": 0, "active": 0},
    ]
    assert snapshot["counts"] == {
        A: {"sent": 2, "replies": 0, "matched": 2},
        B: {"sent": 0, "replies": 2, "matched": 0},
        C: {"sent": 1, "replies": 0, "matched": 0},
    }
    assert len(snapshot["activity"]) == 5
    assert snapshot["activity"][0] == {
        "kind": "reply",
        "from": B,
        "to": A,
        "at": datetime(2026, 3, 8, 23, 59, 59).astimezone().isoformat(),
    }


def test_recent_activity_limit_does_not_truncate_totals(temp_db):
    start = datetime(2026, 3, 9)
    with temp_db.connect() as conn:
        for i in reversed(range(205)):
            add_send(conn, start + timedelta(minutes=i), str(i))
        add_reply(conn, start + timedelta(minutes=206), "17")

    snapshot = read_snapshot(temp_db.DB_PATH, today=TODAY, days=1)
    assert snapshot["counts"][A] == {"sent": 205, "replies": 0, "matched": 1}
    events = snapshot["activity"]
    assert len(events) == 200
    assert events[0]["kind"] == "reply"
    assert events[-1] == {
        "kind": "send",
        "from": A,
        "to": B,
        "at": (start + timedelta(minutes=6)).astimezone().isoformat(),
    }


def test_consistent_read_only_snapshot_during_concurrent_wal_write(
    temp_db, monkeypatch
):
    original = sqlite3.connect
    with temp_db.connect() as writer:

        def connect(*args, **kwargs):
            reader = original(*args, **kwargs)
            with pytest.raises(sqlite3.OperationalError, match="readonly"):
                reader.execute("DELETE FROM inboxes")

            def write_during_read(sql):
                if "FROM send_log" in sql:
                    add_send(writer, datetime(2026, 3, 9), "concurrent")

            reader.set_trace_callback(write_during_read)
            return reader

        with monkeypatch.context() as patch:
            patch.setattr(sqlite3, "connect", connect)
            assert read_snapshot(temp_db.DB_PATH, today=TODAY)["activity"] == []
        assert len(read_snapshot(temp_db.DB_PATH, today=TODAY)["activity"]) == 1
