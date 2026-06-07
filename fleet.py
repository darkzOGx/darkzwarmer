"""Shared fleet helpers.

Inbox generation lives here so the random-name + INSERT OR IGNORE logic exists
in exactly one place, used by both the one-time bootstrap (setup.py) and the
automated expansion waves (scheduler.py).
"""
from __future__ import annotations

import random

import database

FEMALE_FIRST = [
    "Emma", "Olivia", "Sophia", "Ava", "Isabella", "Mia", "Charlotte", "Amelia",
    "Harper", "Evelyn", "Abigail", "Emily", "Ella", "Elizabeth", "Sofia",
    "Madison", "Scarlett", "Victoria", "Aria", "Grace", "Chloe", "Penelope",
    "Lily", "Hannah", "Nora",
]

SURNAMES = [
    "Johnson", "Williams", "Brown", "Davis", "Miller", "Wilson", "Moore",
    "Taylor", "Anderson", "Thomas", "Jackson", "White", "Harris", "Martin",
    "Thompson", "Garcia", "Martinez", "Robinson", "Clark", "Rodriguez",
]


def _generate_inbox_names(count: int) -> list[tuple[str, str]]:
    """Return `count` unique (first, last) pairs. Random pairing, no duplicates."""
    pairs: set[tuple[str, str]] = set()
    attempts = 0
    while len(pairs) < count and attempts < 500:
        pairs.add((random.choice(FEMALE_FIRST), random.choice(SURNAMES)))
        attempts += 1
    if len(pairs) < count:
        raise RuntimeError("Not enough unique name combinations available.")
    return list(pairs)


def ensure_inboxes_per_domain(domain: str, target: int) -> int:
    """Ensure `domain` has at least `target` inboxes.

    Adds randomized `first.last@domain` identities for any shortfall. Each new
    inbox enters warmup at Day 1 (via database.insert_inbox's INSERT OR IGNORE
    on warmup_state). Existing inboxes and their warmup_state are never touched,
    so this is safe to call repeatedly and on a fleet mid-warmup. Returns the
    number of inboxes added (0 if already at/above target).
    """
    existing = database.inboxes_for_domain(domain)
    if len(existing) >= target:
        return 0
    needed = target - len(existing)
    used_locals = {row["email"].split("@", 1)[0] for row in existing}
    added = 0
    attempts = 0
    while added < needed:
        attempts += 1
        if attempts > 20:
            raise RuntimeError(
                f"could not generate {needed} unique inboxes for {domain} "
                f"after {attempts} batches (name pool too small for the target?)"
            )
        for first, last in _generate_inbox_names(needed * 4):
            local = f"{first.lower()}.{last.lower()}"
            if local in used_locals:
                continue
            database.insert_inbox(f"{local}@{domain}", domain, first, last)
            used_locals.add(local)
            added += 1
            if added >= needed:
                break
    return added


def ensure_fleet(domain_names: list[str], target_per_domain: int) -> dict[str, int]:
    """Apply ensure_inboxes_per_domain across every domain.

    Returns {domain: number_added}.
    """
    return {d: ensure_inboxes_per_domain(d, target_per_domain) for d in domain_names}
