"""Audit fix C3 — merge_calendars must not silently delete a current-week Tier-1.

AUDIT_REPORT.md C3: the merge keeps ALL live events + only hardcoded events dated
strictly AFTER the current week's end, so the moment ``source == "live"`` EVERY
hardcoded event within the current week is dropped. The sanity gate that flips
live/fallback counts TOTAL USD rows, not Tier-1 coverage — so a live feed that
returns ≥3 minor USD rows (PMI, jobless claims, confidence) but OMITS the week's
FOMC/CPI passes the gate, activates "live", and deletes the hardcoded Tier-1 that
would otherwise supply the standdown. Invisible: source reads "live", health "ok".

The fix makes the merge Tier-1-coverage-aware: a current-week hardcoded TIER-1 is
RETAINED on any day the live set contributes no Tier-1 (union of Tier-1s), so a
Tier-1-incomplete live feed can never silently drop a standdown. Non-Tier-1
current-week hardcoded rows are still dropped (live genuinely owns the minor
schedule for its week).
"""
from datetime import datetime, timedelta, timezone

from src.collectors import calendar as cal

DHAKA = timezone(timedelta(hours=6))
NOW = datetime(2026, 7, 15, 12, 0, tzinfo=DHAKA)   # Wed → week Mon 07-13 … Sun 07-19


def _ev(name, dt, tier, event_id=None) -> dict:
    return {
        "name": name, "datetime_dhaka": dt, "tier": tier,
        "event_id": event_id or f"{name.replace(' ', '_')}",
    }


# Live feed: three MINOR USD rows in the week, NO Tier-1 (the C3 trigger).
def _live_minor_only() -> list[dict]:
    return [
        _ev("US Flash PMI", "2026-07-14T18:00:00+06:00", 3),
        _ev("US Jobless Claims", "2026-07-16T18:00:00+06:00", 3),
        _ev("US Consumer Confidence", "2026-07-17T20:00:00+06:00", 3),
    ]


# Hardcoded: a Tier-1 FOMC INSIDE the week + a Tier-2 inside + a future Tier-1.
def _hardcoded() -> list[dict]:
    return [
        _ev("US FOMC Rate Decision", "2026-07-15T00:00:00+06:00", 1, "FOMC_JUL"),
        _ev("US Retail Sales", "2026-07-16T18:30:00+06:00", 2, "RETAIL_JUL"),
        _ev("US CPI (Aug)", "2026-08-12T18:30:00+06:00", 1, "CPI_AUG"),
    ]


def _names(merged) -> set[str]:
    return {e["name"] for e in merged}


def test_merge_retains_current_week_tier1_when_live_lacks_it():
    merged = cal.merge_calendars(_live_minor_only(), _hardcoded(), NOW)
    names = _names(merged)
    # THE fix: the FOMC the live feed omitted is preserved (standdown survives).
    assert "US FOMC Rate Decision" in names
    fomc = next(e for e in merged if e["name"] == "US FOMC Rate Decision")
    assert fomc["tier"] == 1
    # Live minor rows all present; future hardcoded Tier-1 kept as before.
    assert "US Flash PMI" in names
    assert "US CPI (Aug)" in names


def test_merge_still_drops_current_week_non_tier1_hardcoded():
    merged = cal.merge_calendars(_live_minor_only(), _hardcoded(), NOW)
    # The Tier-2 retail-sales row is inside the week → still dropped (live owns minors).
    assert "US Retail Sales" not in _names(merged)


def test_merge_drops_current_week_tier1_when_live_covers_same_day():
    # Live now DOES carry a Tier-1 on 07-15 → the hardcoded FOMC is redundant → dropped,
    # so there is no duplicate Tier-1 for that day.
    live = _live_minor_only() + [_ev("US FOMC (live)", "2026-07-15T00:00:00+06:00", 1,
                                      "FOMC_LIVE")]
    merged = cal.merge_calendars(live, _hardcoded(), NOW)
    names = _names(merged)
    assert "US FOMC (live)" in names            # live Tier-1 present
    assert "US FOMC Rate Decision" not in names  # hardcoded duplicate NOT retained
    tier1_on_0715 = [
        e for e in merged
        if e["tier"] == 1 and e["datetime_dhaka"].startswith("2026-07-15")
    ]
    assert len(tier1_on_0715) == 1              # exactly one Tier-1 that day, no dup


def test_merge_result_still_sorted_with_retained_tier1():
    merged = cal.merge_calendars(_live_minor_only(), _hardcoded(), NOW)
    times = [datetime.fromisoformat(e["datetime_dhaka"]) for e in merged]
    assert times == sorted(times)
