"""APScheduler wiring.

Three families of jobs:

  1. Daily midnight roll — each inbox advances its `current_day` and zeroes its counter.
  2. Per-inbox send planner — at the start of the daily window, plan today's N sends
     by scheduling one-off jobs at randomized timestamps spread across 7am–7pm with
     a 2–8 minute jitter between consecutive sends from the same inbox.
  3. IMAP poll — every N minutes, walk every inbox and schedule any needed replies.
"""
from __future__ import annotations

import logging
import random
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import yaml
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger

import content as content_module
import database
import fleet
import replier
import resend_source
import sender
from schedule_table import emails_for_day

CATCHALL_CREDS_PATH = Path(__file__).resolve().parent / "catchall_credentials.yaml"

log = logging.getLogger(__name__)


def cap_for_inbox(email: str, cohorts: list[dict], default: int) -> int:
    domain = email.split("@", 1)[1].lower()
    for c in cohorts:
        if domain in [d.lower() for d in c.get("domains", [])]:
            return int(c.get("maintenance_cap") or c.get("cap") or default)
    return default


def warmup_is_send_day(d=None) -> bool:
    from datetime import date as _date
    return (d or _date.today()).weekday() < 5


class Warmup:
    def __init__(self, config: dict[str, Any]) -> None:
        self.config = config
        self.smtp = sender.SmtpTransport(config["smtp"])
        self.scheduler = BackgroundScheduler(timezone="UTC")
        self._imap_host_by_domain = {}
        for d in config["domains"]:
            if str(d.get("source", "imap")).lower() == "resend":
                continue  # Resend-source domains receive via the queue, not IMAP
            host = d.get("imap_host")
            port = d.get("imap_port")
            if not host or not port:
                log.warning(
                    "[CONFIG] domain %r is not source:resend but is missing "
                    "imap_host/imap_port — it will NOT be IMAP-polled (replies "
                    "for it will stop). Check for a config typo.",
                    d.get("name"),
                )
                continue
            self._imap_host_by_domain[d["name"]] = replier.ImapHost(host, int(port))
        self._catchall_by_domain = _load_catchall_credentials()
        w = config["warmup"]
        self.window_start = int(w["send_window_start_hour"])
        self.window_end = int(w["send_window_end_hour"])
        self.min_gap = int(w["min_send_delay_seconds"])
        self.max_gap = int(w["max_send_delay_seconds"])
        self.reply_range = (int(w["reply_min_delay_minutes"]), int(w["reply_max_delay_minutes"]))
        self.poll_minutes = int(w["imap_poll_interval_minutes"])
        cap = w.get("max_sends_per_inbox_per_day")
        self.daily_cap = int(cap) if cap is not None else None

        # Automated expansion waves — per-domain-cohort schedules
        # (config.yaml `wave_cohorts:`; legacy single `waves:` still honored).
        # Parsing is fully defensive: a malformed cohort is skipped with an
        # error log, never raised — the warmup must not be crashable by config.
        self._wave_cohorts = self._parse_wave_cohorts(config)
        self._wave_cohorts_raw = config.get("wave_cohorts") or []

    # ---- jobs ----

    def midnight_roll(self) -> None:
        # Apply any due expansion wave first so new cohorts (Day 1) are part of
        # this same midnight's roll + send plan. roll_day_if_needed is a no-op
        # for inboxes inserted today (last_reset_date == today), so freshly
        # added Day-1 inboxes are not accidentally advanced.
        self.reconcile_waves()
        for state in database.all_states():
            database.roll_day_if_needed(state["inbox_email"])
        log.info("[ROLL] daily counters reset; planning sends for %s", date.today().isoformat())
        self.plan_today_sends()

    @staticmethod
    def _norm_date(v: object) -> "date":
        """Normalize a yaml date/datetime/ISO-string to a date. Raises on junk."""
        if isinstance(v, datetime):   # datetime is a subclass of date — check first
            return v.date()
        if isinstance(v, date):
            return v
        return date.fromisoformat(str(v)[:10])

    def _parse_wave_cohorts(self, config: dict) -> list[dict]:
        """Build the list of wave cohorts. Supports `wave_cohorts:` (preferred)
        and a legacy single `waves:` block (synthesized into one 'core' cohort
        over all domains). Every parse failure is contained: a malformed cohort
        (including a non-mapping entry) is logged and skipped; a catastrophic
        failure yields [] so the warmup still runs. Never raises — this runs in
        __init__, which has no surrounding try/except."""
        try:
            cfg_domains = {
                str(d["name"]) for d in (config.get("domains") or [])
                if isinstance(d, dict) and d.get("name")
            }
            raw = config.get("wave_cohorts")
            if not raw:
                wv = config.get("waves") or {}
                if not wv.get("enabled"):
                    return []
                base = int(config.get("warmup", {}).get("inboxes_per_domain", 5))
                raw = [{
                    "name": "core",
                    "domains": sorted(cfg_domains),
                    "base_per_domain": base,
                    "anchor_date": wv.get("anchor_date"),
                    "interval_days": wv.get("interval_days", 14),
                    "step_per_domain": wv.get("step_per_domain", 5),
                    "max_per_domain": wv.get("max_per_domain", base),
                }]
            if not isinstance(raw, list):
                log.error("[WAVE-CONFIG] wave_cohorts must be a list; got %s — waves disabled",
                          type(raw).__name__)
                return []
            cohorts: list[dict] = []
            for i, c in enumerate(raw):
                try:
                    if not isinstance(c, dict):
                        raise ValueError(
                            f"cohort entry {i} is not a mapping (got {type(c).__name__})"
                        )
                    name = str(c.get("name", f"cohort{i}"))
                    domains = [str(d) for d in (c.get("domains") or [])]
                    if not domains:
                        raise ValueError("cohort has no domains")
                    cohort = {
                        "name": name,
                        "domains": domains,
                        "base": int(c.get("base_per_domain", 0)),
                        "anchor": self._norm_date(c.get("anchor_date")),
                        "interval": max(int(c.get("interval_days", 14)), 1),
                        "step": int(c.get("step_per_domain", 0)),
                        "max": int(c.get("max_per_domain", 0)),
                    }
                    missing = [d for d in cohort["domains"] if d not in cfg_domains]
                    if missing:
                        log.warning(
                            "[WAVE-CONFIG] cohort %s: domains not under config `domains:` "
                            "(%s) — those inboxes would send but get no IMAP replies; add "
                            "them to `domains:` + catchall_credentials.yaml",
                            name, ", ".join(missing),
                        )
                    cohorts.append(cohort)
                except Exception as exc:  # noqa: BLE001 — skip the bad cohort, keep the rest
                    log.error("[WAVE-CONFIG] skipping cohort %d (%r): %s", i, c, exc)
            return cohorts
        except Exception as exc:  # noqa: BLE001 — never crash __init__ over waves
            log.error("[WAVE-CONFIG] could not parse wave cohorts: %s", exc)
            return []

    @staticmethod
    def _cohort_target(today: "date", c: dict) -> int:
        """Target inboxes/domain for `today` for cohort `c`: base until
        anchor, then +step every interval days, capped at max."""
        if today < c["anchor"]:
            elapsed = 0
        else:
            elapsed = (today - c["anchor"]).days // c["interval"] + 1
        return min(c["base"] + c["step"] * elapsed, c["max"])

    def reconcile_waves(self) -> None:
        """Grow each domain cohort to its scheduled target for today.
        Idempotent and restart/catch-up safe (state = live per-domain inbox
        count vs the declarative schedule). Per-cohort isolated: one cohort's
        failure cannot stop the others or the warmup."""
        if not self._wave_cohorts:
            return
        today = date.today()
        for c in self._wave_cohorts:
            try:
                target = self._cohort_target(today, c)
                added = fleet.ensure_fleet(c["domains"], target)
                total = sum(added.values())
                if total:
                    detail = ", ".join(f"{d}+{n}" for d, n in added.items() if n)
                    log.info("[WAVE] cohort %s -> %d inboxes/domain on %s; added %d (%s)",
                             c["name"], target, today.isoformat(), total, detail)
                else:
                    log.debug("[WAVE] cohort %s at target %d/domain — no change",
                              c["name"], target)
            except Exception as exc:  # noqa: BLE001 — wave errors must not kill the warmup
                log.error("[WAVE-FAIL] cohort %s: %s", c.get("name", "?"), exc)

    def plan_today_sends(self) -> None:
        """Schedule one DateTrigger send per email this inbox owes today, with random
        timestamps inside the [window_start, window_end] band on the local clock."""
        if not warmup_is_send_day():
            log.info("[PLAN] weekend — warmup paused")
            return
        now = datetime.now()
        window_open = now.replace(hour=self.window_start, minute=0, second=0, microsecond=0)
        window_close = now.replace(hour=self.window_end, minute=0, second=0, microsecond=0)
        if now > window_close:
            log.info("[PLAN] past today's window, skipping")
            return
        if now > window_open:
            window_open = now + timedelta(seconds=10)

        for inbox in database.all_inboxes():
            state = database.get_state(inbox["email"])
            if not state:
                continue
            cap = cap_for_inbox(inbox["email"], self._wave_cohorts_raw, self.daily_cap or 18)
            quota = emails_for_day(state["current_day"], cap=cap)
            remaining = quota - state["emails_sent_today"]
            if remaining <= 0:
                continue

            # Spread `remaining` sends across the remaining window with random spacing.
            slots = _spread_slots(window_open, window_close, remaining, self.min_gap, self.max_gap)
            for run_at in slots:
                self.scheduler.add_job(
                    self._send_for, trigger=DateTrigger(run_date=run_at),
                    args=[inbox["email"]], misfire_grace_time=300,
                    coalesce=True,
                )
            log.info("[PLAN] %s: %d sends scheduled (day %d, quota %d)",
                     inbox["email"], len(slots), state["current_day"], quota)

    def _send_for(self, inbox_email: str) -> None:
        with database.connect() as conn:
            row = conn.execute("SELECT * FROM inboxes WHERE email = ?", (inbox_email,)).fetchone()
        if not row:
            return
        sender.send_one(self.smtp, row, content_module, daily_cap=self.daily_cap)

    def poll_all(self) -> None:
        for domain, host in self._imap_host_by_domain.items():
            creds = self._catchall_by_domain.get(domain)
            if not creds:
                continue  # no catch-all creds configured for this domain — skip silently
            try:
                replier.poll_domain(
                    domain, host, creds, self.smtp, self.reply_range, content_module
                )
            except Exception as exc:  # noqa: BLE001
                log.error("[POLL-FAIL] %s: %s", domain, exc)
        try:
            resend_source.drain(
                smtp=self.smtp,
                reply_delay_minutes=self.reply_range,
                content_module=content_module,
            )
        except Exception as exc:  # noqa: BLE001 — resend errors must not kill the poll
            log.error("[RESEND-DRAIN-FAIL] %s", exc)

    # ---- lifecycle ----

    def start(self) -> None:
        self.scheduler.add_job(
            self.midnight_roll, trigger=CronTrigger(hour=0, minute=0),
            id="midnight_roll", replace_existing=True,
        )
        self.scheduler.add_job(
            self.poll_all, trigger=CronTrigger(minute=f"*/{self.poll_minutes}"),
            id="imap_poll", replace_existing=True,
        )
        self.scheduler.start()
        # Recover any replies that were in flight when the previous run died.
        self.recover_orphan_replies()
        # Apply any due expansion wave before planning, so new cohorts are
        # included in today's plan (catch-up if we were down on a wave date).
        self.reconcile_waves()
        # Plan today's sends immediately on boot rather than waiting for midnight.
        self.plan_today_sends()
        log.info("scheduler started (window %02d:00–%02d:00, poll every %dmin)",
                 self.window_start, self.window_end, self.poll_minutes)

    def recover_orphan_replies(self) -> None:
        """Re-arm replies for sends in the last 24h with no logged reply yet.
        Idempotent — reply_log's unique index on original_message_id stops any
        race between recovery and the IMAP poll from sending a double reply."""
        orphans = database.sends_without_replies(within_hours=24)
        scheduled = 0
        for row in orphans:
            if replier.schedule_recovery_reply(
                self.smtp, row, self.reply_range, content_module
            ):
                scheduled += 1
        if scheduled:
            log.info("[RECOVER] re-scheduled %d orphan replies from previous run", scheduled)

    def shutdown(self) -> None:
        self.scheduler.shutdown(wait=False)


def _load_catchall_credentials() -> dict[str, replier.CatchallCredential]:
    """Read catchall_credentials.yaml — one entry per domain.

    Missing file or missing entry = no polling for that domain (warning logged once).
    Each entry must supply imap_password; imap_user defaults to warmup@<domain>.
    """
    if not CATCHALL_CREDS_PATH.exists():
        log.warning(
            "catchall_credentials.yaml not found — no IMAP polling will happen. "
            "Sends will still go out via your SMTP provider, but auto-replies need this file."
        )
        return {}
    with open(CATCHALL_CREDS_PATH, encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    out: dict[str, replier.CatchallCredential] = {}
    for domain, entry in data.items():
        if not isinstance(entry, dict):
            continue
        password = entry.get("imap_password")
        if not password:
            continue
        user = entry.get("imap_user") or f"warmup@{domain}"
        out[str(domain).strip().lower()] = replier.CatchallCredential(str(user), str(password))
    return out


def _spread_slots(start: datetime, end: datetime, count: int, min_gap: int, max_gap: int) -> list[datetime]:
    """Lay `count` send timestamps between [start, end].

    Strategy: anchor the FIRST slot uniformly at random across the window
    (reserving worst-case tail space for the remaining sends at max_gap each),
    then space subsequent slots min_gap..max_gap after the previous one.

    At fleet level this gives a roughly uniform send distribution across the
    whole 07:00–19:00 window — important so a provider's rolling-24h quota
    releases capacity at the same rate we consume it next day. The earlier algorithm
    bunched every inbox's first send 2–8 min after boot, which left the rest
    of the window starved AND collided with the next day's quota at SES.

    If the window is too tight for full max-gap spacing, falls back to the
    compressed-sequential layout."""
    if count <= 0 or end <= start:
        return []
    span = (end - start).total_seconds()
    tail = (count - 1) * max_gap

    if tail >= span:
        # Window too short for ideal max spacing — keep all sends, compress gaps.
        gaps = [random.randint(min_gap, max_gap) for _ in range(count)]
        total = sum(gaps)
        if total > span:
            scale = span / total
            gaps = [max(int(g * scale), 5) for g in gaps]
        t = start
        slots: list[datetime] = []
        for g in gaps:
            t = t + timedelta(seconds=g)
            if t > end:
                break
            slots.append(t)
        return slots

    # Normal: first slot anywhere in [start, end - tail].
    first_offset = random.uniform(0, span - tail)
    t = start + timedelta(seconds=first_offset)
    slots = [t]
    for _ in range(count - 1):
        gap = random.randint(min_gap, max_gap)
        t = t + timedelta(seconds=gap)
        if t > end:
            break
        slots.append(t)
    return slots
