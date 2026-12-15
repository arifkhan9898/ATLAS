"""Audit fix M4 — standing tripwire so the hardcoded calendar is extended in time.

AUDIT_REPORT.md M4 (the root cause of C2): config/events_2026.py is a hand-authored
list whose newest event is 2026-12-23; it is never regenerated. C2's runtime fix makes
horizon EXHAUSTION safe (an exhausted calendar can no longer produce a falsely-optimistic
AGGRESSIVE), but the list still needs a human to extend it before it runs out. This CI
guard fails once the newest hardcoded event is within HORIZON_WARN_DAYS of *today*, so
the maintainer is told to top up the calendar well before production would ever hit the
(now-safe) exhaustion path. Intentionally time-dependent — it is a tripwire, not a fixture.
"""
from datetime import datetime, timedelta, timezone

from src.collectors import calendar as cal

DHAKA = timezone(timedelta(hours=6))
HORIZON_WARN_DAYS = 30


def test_hardcoded_calendar_has_runway():
    latest = max(
        datetime.fromisoformat(e["datetime_dhaka"]) for e in cal._HARDCODED_EVENTS
    )
    now = datetime.now(DHAKA)
    runway_days = (latest - now).days
    assert runway_days > HORIZON_WARN_DAYS, (
        f"The hardcoded calendar runs out in {runway_days} days (newest event "
        f"{latest.date()}). Extend EVENTS_2026 with the next FOMC/CPI/NFP/PCE dates — "
        "C2 keeps exhaustion SAFE at runtime, but the fallback calendar must not lapse."
    )
