import json
import os

import pytest
import yaml

from dashboard.checks import inspect_setup


@pytest.fixture
def inputs(tmp_path, monkeypatch):
    for key in (
        "SMTP_USERNAME",
        "SMTP_PASSWORD",
        "RESEND_API_KEY",
        "UPSTASH_REDIS_REST_URL",
        "UPSTASH_REDIS_REST_TOKEN",
    ):
        monkeypatch.delenv(key, raising=False)
    (tmp_path / ".env").write_text(
        "SMTP_USERNAME=user.private\nSMTP_PASSWORD=password.private\n"
        "RESEND_API_KEY=api.private\nUPSTASH_REDIS_REST_URL=url.private\n"
        "UPSTASH_REDIS_REST_TOKEN=token.private\n",
        encoding="utf-8",
    )
    (tmp_path / "catchall_credentials.yaml").write_text(
        "a.test:\n  imap_password: catchall.private\n", encoding="utf-8"
    )
    return {
        "domains": [
            {"name": "a.test", "imap_host": "imap.private", "imap_port": 993},
            {"name": "b.test", "source": "resend"},
        ],
        "smtp": {"host": "smtp.private", "port": "587"},
        "warmup": {
            "send_window_start_hour": 7,
            "send_window_end_hour": 19,
            "min_send_delay_seconds": 120,
            "max_send_delay_seconds": 480,
            "reply_min_delay_minutes": 30,
            "reply_max_delay_minutes": 240,
            "imap_poll_interval_minutes": 15,
            "max_sends_per_inbox_per_day": None,
        },
    }


def report(root, config, *, db_ready=True):
    (root / "config.yaml").write_text(yaml.safe_dump(config), encoding="utf-8")
    inboxes = (
        [{"domain": name, "day": 1} for name in ("a.test", "b.test")]
        if db_ready
        else []
    )
    result = inspect_setup(root, inboxes, db_ready=db_ready)
    assert ".private" not in json.dumps(result)
    return result


def failed(result):
    return {row["title"] for row in result["checks"] if not row["ok"]}


def test_offline_report_is_redacted_and_does_not_load_environment(tmp_path, inputs):
    inputs["wave_cohorts"] = [{"domains": ["a.test"], "cap": 7}]
    result = report(tmp_path, inputs)
    assert not failed(result)
    assert result["domains"] == [
        {"name": "a.test", "source": "IMAP"},
        {"name": "b.test", "source": "Resend"},
    ]
    assert result["plan"] == dict(
        start=7, end=19, poll=15, min_reply=30, max_reply=240, cap=18
    )
    assert "SMTP_USERNAME" not in os.environ


def test_checks_follow_configured_routes_and_environment_precedence(
    tmp_path, inputs, monkeypatch
):
    monkeypatch.setenv("SMTP_USERNAME", "")
    monkeypatch.setenv("RESEND_API_KEY", "")
    (tmp_path / "catchall_credentials.yaml").unlink()
    assert failed(report(tmp_path, inputs)) == {
        "SMTP transport",
        "IMAP catch-alls",
        "Resend queue",
    }
    inputs["domains"][0] = {"name": "a.test", "source": "Resend"}
    inputs["warmup"]["max_sends_per_inbox_per_day"] = "12"
    result = report(tmp_path, inputs, db_ready=False)
    assert result["plan"]["cap"] == 12
    assert failed(result) == {"SMTP transport", "Resend queue", "Local database"}
    assert "IMAP catch-alls" not in {row["title"] for row in result["checks"]}


def test_placeholder_inputs_and_database_mismatch(tmp_path, inputs, monkeypatch):
    inputs["domains"][1]["name"] = "example-b.com"
    monkeypatch.setenv("SMTP_PASSWORD", "your-smtp-password")
    (tmp_path / "catchall_credentials.yaml").write_text(
        "a.test:\n  imap_password: REPLACE_WITH_CATCHALL_MAILBOX_PASSWORD\n",
        encoding="utf-8",
    )
    assert failed(report(tmp_path, inputs)) == {
        "Configuration",
        "Domain inventory",
        "SMTP transport",
        "IMAP catch-alls",
    }


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("send_window_start_hour", 19),
        ("send_window_end_hour", 24),
        ("imap_poll_interval_minutes", 60),
        ("min_send_delay_seconds", 500),
        ("reply_max_delay_minutes", 27),
        ("max_sends_per_inbox_per_day", "no.private"),
    ],
)
def test_invalid_timing(tmp_path, inputs, key, value):
    inputs["warmup"][key] = value
    assert failed(report(tmp_path, inputs)) == {"Warmup schedule"}


def test_invalid_shapes_do_not_reveal_details(tmp_path, inputs):
    inputs.update(
        domains=[False, {"name": "user@secret.private"}],
        smtp=False,
        warmup={"send_window_start_hour": ["malformed.private"]},
    )
    result = report(tmp_path, inputs)
    assert result["domains"] == []
    assert result["plan"]["start"] is None
    assert failed(result) == {
        "Configuration",
        "Domain inventory",
        "Warmup schedule",
        "SMTP transport",
    }


@pytest.mark.parametrize(
    "cohorts", [[{"domains": ["example-a.com"]}], ["wrong"], "wrong"]
)
def test_unlisted_or_missing_expansion_domains(tmp_path, inputs, cohorts):
    inputs["wave_cohorts"] = cohorts
    assert failed(report(tmp_path, inputs)) == {"Expansion domains"}


def test_missing_and_unreadable_inputs_never_create_files(tmp_path):
    result = inspect_setup(tmp_path, [], db_ready=False)
    assert failed(result) == {"Configuration", "Local database"}
    assert not list(tmp_path.iterdir())
    (tmp_path / "config.yaml").write_text("broken: [secret.private", encoding="utf-8")
    assert inspect_setup(tmp_path, [], db_ready=False) == result
