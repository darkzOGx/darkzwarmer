from datetime import date
import scheduler

def test_cohort_cap_for_email():
    cohorts = [
        {"name":"core","domains":["example-a.com"],"maintenance_cap":6},
        {"name":"resend-pilot","domains":["example-d.com"],"cap":14},
    ]
    assert scheduler.cap_for_inbox("alice@example-a.com", cohorts, default=18) == 6
    assert scheduler.cap_for_inbox("bob@example-d.com", cohorts, default=18) == 14
    assert scheduler.cap_for_inbox("x@unknown.com", cohorts, default=18) == 18

def test_warmup_skips_weekend():
    assert scheduler.warmup_is_send_day(date(2026,6,13)) is False  # Sat
    assert scheduler.warmup_is_send_day(date(2026,6,8)) is True    # Mon
