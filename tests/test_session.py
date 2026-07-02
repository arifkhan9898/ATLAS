"""Session 1 tests — session clock + quality engine (pure, no network).

Covers window lookup (midpoints, boundaries, midnight wrap, full 24h coverage),
the deterministic downgrade pipeline (ATR / weekend / news), the binding-reason
headline, timezone coercion, and get_day_schedule status/quality.
"""
from datetime import date, datetime, timedelta, timezone

import pytest

from config import settings
from src.engine import session

# Fixed Dhaka offset (+06:00). Asia/Dhaka has no DST, so a fixed-offset tz builds
# deterministic test datetimes that match the module's pytz Asia/Dhaka exactly.
DHAKA = timezone(timedelta(hours=6))
UTC = timezone.utc

# Reference calendar days with asserted weekdays (guard against a wrong date).
# WINTER dates (outside the US-DST span Mar 8–Nov 1) so these window-mechanics tests
# exercise the BASE (EST) SESSION_WINDOWS table they assert against. The EDT/summer
# calibration (audit A2) is covered separately in tests/test_session_dst.py.
WEEKDAY = date(2026, 1, 7)    # Wednesday (winter — base EST calibration)
SATURDAY = date(2026, 1, 10)  # Saturday
SUNDAY = date(2026, 1, 11)    # Sunday


def test_reference_dates_have_expected_weekday():
    assert WEEKDAY.weekday() == 2   # Wed
    assert SATURDAY.weekday() == 5  # Sat
    assert SUNDAY.weekday() == 6    # Sun


# ── Helpers ──────────────────────────────────────────────────────────────────
def at(minute_of_day: int, day: date = WEEKDAY, tz=DHAKA) -> datetime:
    """Build an aware datetime at a given minute-of-day on `day`."""
    return datetime(day.year, day.month, day.day, minute_of_day // 60, minute_of_day % 60, tzinfo=tz)


def _bounds(start: str, end: str) -> tuple[int, int]:
    s = int(start[:2]) * 60 + int(start[3:])
    e = int(end[:2]) * 60 + int(end[3:])
    return s, (1440 if e == 0 else e)


def _midpoint(start: str, end: str) -> int:
    s, e = _bounds(start, end)
    return (s + e) // 2


# ── Window lookup: midpoints ─────────────────────────────────────────────────
def test_each_window_resolves_at_its_midpoint():
    for name, (start, end, _q) in settings.SESSION_WINDOWS.items():
        mid = _midpoint(start, end)
        state = session.get_session_state(at(mid))
        assert state["session_name"] == name, f"{name}: midpoint {mid} resolved to {state['session_name']}"
        assert state["base_quality"] == _q


def test_base_quality_matches_config_at_midpoint():
    for name, (start, end, quality) in settings.SESSION_WINDOWS.items():
        state = session.get_session_state(at(_midpoint(start, end)))
        # No downgrades on a plain weekday with no news/ATR → quality == base.
        assert state["session_quality"] == quality
        assert state["downgrades_applied"] == []


# ── Window lookup: boundaries (inclusive start, exclusive end) ───────────────
@pytest.mark.parametrize(
    "hhmm, expected",
    [
        ("11:00", "Asia Close"),         # not "Asia Momentum" which ends here
        ("13:00", "Pre-London"),
        ("15:00", "London Open"),
        ("17:30", "London Core"),
        ("19:30", "London/NY Overlap"),
        ("21:30", "NY Core"),
        ("23:00", "NY Close"),
    ],
)
def test_boundary_minute_belongs_to_later_window(hhmm, expected):
    minute = int(hhmm[:2]) * 60 + int(hhmm[3:])
    assert session.get_session_state(at(minute))["session_name"] == expected


def test_midnight_and_last_minute():
    assert session.get_session_state(at(0))["session_name"] == "Dead Zone"        # 00:00
    assert session.get_session_state(at(23 * 60 + 59))["session_name"] == "NY Close"  # 23:59


# ── Full 24h coverage: no gaps, no overlaps ──────────────────────────────────
def test_full_day_coverage_exactly_one_window_per_minute():
    windows = [(_bounds(s, e)) for (s, e, _q) in settings.SESSION_WINDOWS.values()]
    for minute in range(1440):
        covering = [b for b in windows if b[0] <= minute < b[1]]
        assert len(covering) == 1, f"minute {minute} covered by {len(covering)} windows"


def test_get_session_state_maps_every_minute_to_a_known_window():
    valid = set(settings.SESSION_WINDOWS)
    for minute in range(0, 1440, 7):  # stride keeps it fast yet broad
        assert session.get_session_state(at(minute))["session_name"] in valid


# ── Weekend cap ──────────────────────────────────────────────────────────────
def test_weekend_caps_green_to_yellow():
    state = session.get_session_state(at(18 * 60, day=SATURDAY))  # London Core (GREEN)
    assert state["base_quality"] == "GREEN"
    assert state["session_quality"] == "YELLOW"
    assert state["is_weekend"] is True
    assert any("Weekend" in d for d in state["downgrades_applied"])
    assert "Weekend" in state["session_quality_reason"]


def test_weekend_leaves_yellow_unchanged():
    state = session.get_session_state(at(12 * 60, day=SATURDAY))  # Asia Close (YELLOW)
    assert state["base_quality"] == "YELLOW"
    assert state["session_quality"] == "YELLOW"
    assert state["downgrades_applied"] == []  # cap had no effect → not recorded


def test_weekend_leaves_red_unchanged():
    state = session.get_session_state(at(3 * 60, day=SUNDAY))  # Dead Zone (RED)
    assert state["base_quality"] == "RED"
    assert state["session_quality"] == "RED"
    assert state["downgrades_applied"] == []


# ── News floor ───────────────────────────────────────────────────────────────
def test_news_at_exactly_red_minutes_forces_red():
    minutes = settings.SESSION_RED_MINUTES  # 45
    state = session.get_session_state(at(18 * 60), next_tier1_minutes=minutes)  # London Core GREEN
    assert state["session_quality"] == "RED"
    assert state["session_quality_reason"].startswith(f"Tier 1 event in {minutes} min")
    assert any("Tier 1 news" in d for d in state["downgrades_applied"])


def test_news_one_minute_past_window_does_not_force_red():
    state = session.get_session_state(at(18 * 60), next_tier1_minutes=settings.SESSION_RED_MINUTES + 1)
    assert state["session_quality"] == "GREEN"
    assert state["downgrades_applied"] == []


def test_news_none_skips_downgrade():
    state = session.get_session_state(at(18 * 60), next_tier1_minutes=None)
    assert state["session_quality"] == "GREEN"


# ── ATR spike ────────────────────────────────────────────────────────────────
def test_atr_spike_drops_one_level():
    state = session.get_session_state(at(18 * 60), atr_percentile=85)  # London Core GREEN
    assert state["session_quality"] == "YELLOW"
    assert state["session_quality_reason"].startswith("ATR spike, 85th pct")
    assert any("ATR spike" in d for d in state["downgrades_applied"])


def test_atr_spike_on_red_window_stays_red_no_underflow():
    state = session.get_session_state(at(3 * 60), atr_percentile=99)  # Dead Zone RED
    assert state["session_quality"] == "RED"
    assert state["downgrades_applied"] == []  # no effective drop → not recorded


def test_atr_exactly_at_threshold_does_not_drop():
    # ATR downgrade requires strictly greater than the threshold.
    state = session.get_session_state(at(18 * 60), atr_percentile=settings.ATR_SPIKE_PERCENTILE)
    assert state["session_quality"] == "GREEN"
    assert state["downgrades_applied"] == []


def test_atr_drops_yellow_to_red():
    state = session.get_session_state(at(12 * 60), atr_percentile=90)  # Asia Close YELLOW
    assert state["base_quality"] == "YELLOW"
    assert state["session_quality"] == "RED"


# ── Combined modifiers + binding-reason precedence ───────────────────────────
def test_weekend_plus_imminent_news_is_red_and_reason_leads_with_news():
    state = session.get_session_state(at(18 * 60, day=SATURDAY), next_tier1_minutes=20)
    assert state["session_quality"] == "RED"
    assert state["session_quality_reason"].startswith("Tier 1 event in 20 min")
    # Both effective modifiers are visible in the audit trail.
    assert any("Weekend" in d for d in state["downgrades_applied"])
    assert any("Tier 1 news" in d for d in state["downgrades_applied"])


def test_news_outranks_atr_in_reason():
    state = session.get_session_state(at(18 * 60), next_tier1_minutes=10, atr_percentile=95)
    assert state["session_quality"] == "RED"
    assert state["session_quality_reason"].startswith("Tier 1 event in 10 min")


def test_atr_outranks_weekend_in_reason():
    # Saturday GREEN window with an ATR spike. GREEN(2) -ATR-> YELLOW(1)
    # -weekend cap min(1,1)-> YELLOW(1). ATR is the binding drop from base, so the
    # reason leads with ATR even though the weekend condition is also present.
    state = session.get_session_state(at(18 * 60, day=SATURDAY), atr_percentile=88)
    assert state["session_quality"] == "YELLOW"
    assert state["session_quality_reason"].startswith("ATR spike, 88th pct")
    # The ATR drop is recorded; the weekend cap was a no-op here (YELLOW already).
    assert any("ATR spike" in d for d in state["downgrades_applied"])
    assert not any("Weekend" in d for d in state["downgrades_applied"])


def test_base_reason_when_no_downgrade():
    state = session.get_session_state(at(18 * 60))  # London Core, weekday, no news/ATR
    assert state["session_quality"] == "GREEN"
    assert state["session_quality_reason"] == session._WINDOW_REASONS["London Core"]


# ── Timezone coercion ────────────────────────────────────────────────────────
def test_naive_input_treated_as_dhaka_local():
    naive = datetime(2026, 6, 24, 18, 0)  # assumed Dhaka-local
    state = session.get_session_state(naive)
    assert state["session_name"] == "London Core"
    assert state["dhaka_time"].endswith("+06:00")


def test_utc_input_converted_to_dhaka():
    # 18:00 Dhaka == 12:00 UTC → must resolve to London Core.
    utc_noon = datetime(2026, 6, 24, 12, 0, tzinfo=UTC)
    state = session.get_session_state(utc_noon)
    assert state["session_name"] == "London Core"
    assert state["dhaka_time"].endswith("+06:00")
    assert state["dhaka_time"].startswith("2026-06-24T18:00")


def test_naive_and_utc_agree():
    naive = session.get_session_state(datetime(2026, 6, 24, 18, 0))
    utc = session.get_session_state(datetime(2026, 6, 24, 12, 0, tzinfo=UTC))
    assert naive["session_name"] == utc["session_name"]
    assert naive["dhaka_time"] == utc["dhaka_time"]


# ── Transparency fields ──────────────────────────────────────────────────────
def test_minutes_remaining_and_next_window():
    state = session.get_session_state(at(18 * 60))  # London Core 17:30–19:30
    assert state["minutes_remaining_in_window"] == 90  # 19:30 - 18:00
    assert state["next_window_name"] == "London/NY Overlap"
    assert state["next_window_start"] == "19:30"


def test_next_window_wraps_past_midnight():
    state = session.get_session_state(at(23 * 60 + 30))  # NY Close 23:00–00:00
    assert state["session_name"] == "NY Close"
    assert state["minutes_remaining_in_window"] == 30
    assert state["next_window_name"] == "Dead Zone"
    assert state["next_window_start"] == "00:00"


# ── get_day_schedule ─────────────────────────────────────────────────────────
def test_day_schedule_has_ten_windows_one_active():
    schedule = session.get_day_schedule(at(18 * 60))  # 18:00 → London Core active
    assert len(schedule) == 10
    actives = [w for w in schedule if w["status"] == "active"]
    assert len(actives) == 1
    assert actives[0]["name"] == "London Core"


def test_day_schedule_done_and_upcoming_flags():
    schedule = session.get_day_schedule(at(18 * 60))  # 18:00
    by_name = {w["name"]: w for w in schedule}
    assert by_name["London Open"]["status"] == "done"      # ends 17:30
    assert by_name["London Core"]["status"] == "active"    # 17:30–19:30
    assert by_name["NY Core"]["status"] == "upcoming"      # starts 21:30
    assert by_name["NY Close"]["status"] == "upcoming"
    done = sum(w["status"] == "done" for w in schedule)
    upcoming = sum(w["status"] == "upcoming" for w in schedule)
    assert (done, upcoming) == (6, 3)


def test_day_schedule_is_chronological_and_preserves_config_strings():
    schedule = session.get_day_schedule(at(0))
    assert [w["name"] for w in schedule] == list(settings.SESSION_WINDOWS)
    for w in schedule:
        start, end, base = settings.SESSION_WINDOWS[w["name"]]
        assert (w["start"], w["end"], w["base_quality"]) == (start, end, base)


def test_day_schedule_weekend_caps_display_quality():
    schedule = session.get_day_schedule(at(18 * 60, day=SATURDAY))
    by_name = {w["name"]: w for w in schedule}
    # GREEN windows display as YELLOW on the weekend...
    assert by_name["London Core"]["base_quality"] == "GREEN"
    assert by_name["London Core"]["display_quality"] == "YELLOW"
    # ...while YELLOW/RED windows are unchanged.
    assert by_name["Asia Close"]["display_quality"] == "YELLOW"
    assert by_name["Dead Zone"]["display_quality"] == "RED"


def test_day_schedule_weekend_unaware_keeps_base_quality():
    schedule = session.get_day_schedule(at(18 * 60, day=SATURDAY), is_weekend_aware=False)
    london_core = next(w for w in schedule if w["name"] == "London Core")
    assert london_core["display_quality"] == "GREEN"  # cap ignored


def test_day_schedule_exactly_one_active_across_the_day():
    for minute in range(0, 1440, 13):
        schedule = session.get_day_schedule(at(minute))
        assert sum(w["status"] == "active" for w in schedule) == 1


# ── current_window_name — the lightweight CVD-anchor primitive ───────────────
def test_current_window_name_samples():
    # One minute inside each window maps to that window's name.
    cases = {
        3 * 60: "Dead Zone",
        7 * 60: "Asia Open",
        10 * 60: "Asia Momentum",
        12 * 60: "Asia Close",
        14 * 60: "Pre-London",
        16 * 60: "London Open",
        18 * 60: "London Core",
        20 * 60: "London/NY Overlap",
        22 * 60: "NY Core",
        23 * 60 + 30: "NY Close",
    }
    for minute, expected in cases.items():
        assert session.current_window_name(at(minute)) == expected


def test_current_window_name_agrees_with_get_session_state_all_day():
    # The primitive must equal the full session slice's session_name everywhere.
    for minute in range(0, 1440, 7):
        t = at(minute)
        assert session.current_window_name(t) == session.get_session_state(t)["session_name"]


def test_current_window_name_coerces_naive_and_utc():
    # Naive == Dhaka-local; an aware UTC instant converts to Dhaka first (CLAUDE.md §2).
    assert session.current_window_name(datetime(2026, 6, 24, 18, 0)) == "London Core"
    # 12:00 UTC == 18:00 Dhaka → London Core.
    assert session.current_window_name(datetime(2026, 6, 24, 12, 0, tzinfo=UTC)) == "London Core"


@pytest.mark.parametrize(
    "hhmm, expected",
    [
        ("00:00", "Dead Zone"),
        ("06:00", "Asia Open"),
        ("09:00", "Asia Momentum"),       # not "Asia Open" which ends here
        ("11:00", "Asia Close"),
        ("13:00", "Pre-London"),
        ("15:00", "London Open"),
        ("17:30", "London Core"),
        ("19:30", "London/NY Overlap"),
        ("21:30", "NY Core"),
        ("23:00", "NY Close"),
    ],
)
def test_current_window_name_boundary_belongs_to_later_window(hhmm, expected):
    # CVD session-anchors exactly when current_window_name changes, so the primitive
    # must apply the same inclusive-start/exclusive-end rule at an EXACT boundary
    # minute: the window that STARTS there owns it (a trade printing at 09:00 belongs
    # to "Asia Momentum", not the "Asia Open" that ends there). Mirrors
    # test_boundary_minute_belongs_to_later_window, but directly on the primitive.
    minute = int(hhmm[:2]) * 60 + int(hhmm[3:])
    assert session.current_window_name(at(minute)) == expected


# ── current_window_open — the CVD session anchor (Option C) ───────────────────
@pytest.mark.parametrize(
    "hhmm, expected_open",
    [
        ("03:00", "00:00"),   # Dead Zone opened 00:00
        ("10:00", "09:00"),   # Asia Momentum
        ("18:00", "17:30"),   # London Core
        ("23:30", "23:00"),   # NY Close
    ],
)
def test_current_window_open_matches_window_start(hhmm, expected_open):
    minute = int(hhmm[:2]) * 60 + int(hhmm[3:])
    open_dt = session.current_window_open(at(minute))
    assert f"{open_dt.hour:02d}:{open_dt.minute:02d}" == expected_open
    assert open_dt.date() == at(minute).date()
    assert open_dt.second == 0 and open_dt.microsecond == 0


def test_current_window_open_at_exact_boundary_is_that_window():
    # A candle opening exactly at 17:30 is in the window that STARTS there → open 17:30.
    open_dt = session.current_window_open(at(17 * 60 + 30))
    assert (open_dt.hour, open_dt.minute) == (17, 30)
