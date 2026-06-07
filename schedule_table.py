"""The 28-day warmup ramp (warmup-only — cold column disregarded per spec).

After day 28 we hold at the steady-state value indefinitely.
"""
from __future__ import annotations

# Index 0 == day 1. Values come straight from the user's schedule.
RAMP: list[int] = [
    5, 6, 8, 10, 12, 15, 18,        # days 1–7
    20, 23, 25, 27, 29, 30, 31,     # days 8–14
    32, 33, 33, 34, 34, 34, 34,     # days 15–21
    35, 35, 35, 35, 35, 35, 35,     # days 22–28
]


def emails_for_day(day_number: int, steady_state: int = 35, cap: int | None = None) -> int:
    """Return the per-inbox warmup send quota for the given 1-indexed day.

    `cap` is an optional ceiling — useful while your SMTP provider still has a
    low daily limit (e.g. a brand-new or sandboxed account), to clamp the ramp
    so total fleet volume (sends + replies) stays under that limit. Set
    cap=None once the limit is lifted to resume the full ramp.
    """
    if day_number < 1:
        return 0
    if day_number <= len(RAMP):
        value = RAMP[day_number - 1]
    else:
        value = steady_state
    if cap is not None:
        value = min(value, cap)
    return value
