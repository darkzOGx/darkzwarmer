"""Offline checks for the worker's local inputs. Never return raw configuration."""

from __future__ import annotations

import os
import re
from pathlib import Path

import yaml
from dotenv import dotenv_values


def _mapping(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def _read_yaml(path: Path) -> dict:
    try:
        return _mapping(yaml.safe_load(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, RecursionError, yaml.YAMLError):
        return {}


def _number(value: object, low: int = 0, high: int = 2**31 - 1) -> int | None:
    if type(value) not in (str, int):
        return None
    try:
        number = int(value)
    except ValueError:
        return None
    return number if low <= number <= high else None


def _present(value: object) -> bool:
    return (
        isinstance(value, str)
        and bool(value.strip())
        and value.strip().lower()
        not in {
            "smtp.your-provider.example",
            "imap.example-host.com",
            "your-smtp-username",
            "your-smtp-password",
            "replace_with_catchall_mailbox_password",
        }
    )


def _plan(warmup: dict) -> tuple[dict, str]:
    start = _number(warmup.get("send_window_start_hour"), 0, 23)
    end = _number(warmup.get("send_window_end_hour"), 0, 23)
    # APScheduler's minute field accepts */1 through */59.
    poll = _number(warmup.get("imap_poll_interval_minutes"), 1, 59)
    low = _number(warmup.get("reply_min_delay_minutes"))
    high = _number(warmup.get("reply_max_delay_minutes"))
    minimum = _number(warmup.get("min_send_delay_seconds"))
    maximum = _number(warmup.get("max_send_delay_seconds"))
    raw_cap = warmup.get("max_sends_per_inbox_per_day")
    cap = 18 if warmup and raw_cap is None else _number(raw_cap, 1)
    plan = dict(start=start, end=end, poll=poll, min_reply=low, max_reply=high, cap=cap)
    if start is None or end is None or start >= end:
        return plan, "Choose hours from 0 to 23 with the start before the end."
    if minimum is None or maximum is None or minimum > maximum:
        return plan, "Set nonnegative send delays in seconds, minimum first."
    if low is None or high is None or low > high:
        return plan, "Set nonnegative reply delays in minutes, minimum first."
    if poll is None:
        return plan, "Set the polling interval between 1 and 59 minutes."
    if cap is None:
        return (
            plan,
            "Use a positive daily cap or leave it null for the planner default.",
        )
    return plan, ""


def inspect_setup(root: Path, inboxes: list[dict], *, db_ready: bool) -> dict:
    """Report input presence and consistency without authenticating or importing the worker."""
    config = _read_yaml(root / "config.yaml")
    plan, timing_issue = _plan(_mapping(config.get("warmup")))
    domains = []
    checks = []

    def check(title: str, ok: bool, success: str, action: str) -> None:
        checks.append(
            {"title": title, "detail": success if ok else action, "ok": bool(ok)}
        )

    check(
        "Local database",
        db_ready,
        "The inbox and activity tables are readable.",
        "Check the database or run setup after configuring your domains.",
    )
    if not config:
        check(
            "Configuration",
            False,
            "",
            "Restore the configuration or correct the YAML syntax.",
        )
        return dict(domains=domains, checks=checks, plan=plan)

    entries = config.get("domains")
    entries = entries if isinstance(entries, list) else []
    names = set()
    imap = {}
    for item in entries:
        entry = _mapping(item)
        name = entry.get("name")
        source = str(entry.get("source", "imap")).lower()
        if (
            not isinstance(name, str)
            or len(name) > 253
            or "." not in name
            or not all(
                re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                for label in name.split(".")
            )
            or name in names
            or source not in {"imap", "resend"}
        ):
            continue
        names.add(name)
        domains.append(
            {"name": name, "source": "IMAP" if source == "imap" else "Resend"}
        )
        if source == "imap":
            imap[name] = entry
    samples = {f"example-{letter}.com" for letter in "abcde"}
    check(
        "Configuration",
        len(entries) == len(names) >= 2 and names.isdisjoint(samples),
        "Distinct domains and receiving methods are configured.",
        "Use at least two unique lowercase domains you own and select IMAP or Resend for each.",
    )
    cohorts = config.get("wave_cohorts")
    if cohorts:
        # Startup can create identities outside the configured receiving domains.
        valid = isinstance(cohorts, list) and all(
            isinstance(cohort, dict)
            and isinstance(cohort.get("domains"), list)
            and cohort["domains"]
            and all(
                isinstance(name, str) and name in names for name in cohort["domains"]
            )
            for cohort in cohorts
        )
        check(
            "Expansion domains",
            valid,
            "All expansion domains are listed in the receiving configuration.",
            "Remove unused wave cohorts or limit each cohort to configured domains.",
        )
    if db_ready:
        check(
            "Domain inventory",
            bool(inboxes) and {row["domain"] for row in inboxes} == names,
            "The stored inboxes cover exactly the configured domains.",
            "Compare stored domains with the configuration and run setup for missing inboxes.",
        )
    check(
        "Warmup schedule",
        not timing_issue,
        "The window, delays, polling interval and cap are valid.",
        timing_issue,
    )

    try:
        with (root / ".env").open(encoding="utf-8") as stream:
            env = dotenv_values(stream=stream, interpolate=False)
    except (OSError, ValueError):
        env = {}

    def supplied(*keys: str) -> bool:
        return all(_present(os.environ.get(key, env.get(key))) for key in keys)

    smtp = _mapping(config.get("smtp"))
    check(
        "SMTP transport",
        _present(smtp.get("host"))
        and _number(smtp.get("port"), 1, 65535) is not None
        and str(smtp.get("tls_mode", "starttls")).lower()
        in {"starttls", "ssl", "plain"}
        and supplied("SMTP_USERNAME", "SMTP_PASSWORD"),
        "SMTP settings and both credentials are present.",
        "Set the SMTP host, port, TLS mode, username and password.",
    )
    if imap:
        credentials = {
            str(k).strip().lower(): _mapping(v)
            for k, v in _read_yaml(root / "catchall_credentials.yaml").items()
        }
        check(
            "IMAP catch-alls",
            all(
                _present(entry.get("imap_host"))
                and _number(entry.get("imap_port"), 1, 65535) is not None
                and _present(credentials.get(name, {}).get("imap_password"))
                for name, entry in imap.items()
            ),
            "Each IMAP domain has a host, port and catch-all password.",
            "Set a host, port and catch-all password for each IMAP domain.",
        )
    if len(imap) < len(names):
        check(
            "Resend queue",
            supplied(
                "RESEND_API_KEY", "UPSTASH_REDIS_REST_URL", "UPSTASH_REDIS_REST_TOKEN"
            ),
            "The Resend key and Upstash settings are present.",
            "Set the Resend API key, Upstash REST URL and token.",
        )
    return dict(domains=domains, checks=checks, plan=plan)
