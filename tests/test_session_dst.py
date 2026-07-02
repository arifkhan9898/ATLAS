"""Audit fix A2 — session windows track the London/NY DST shift.

AUDIT_REPORT.md A2: the session-quality bands were fixed Dhaka clock bands that did
NOT track London/NY DST, so the GREEN windows drifted ~1h vs the real sessions for
~half the year (a US 09:30 NY open is 18:30 Dhaka in summer / EDT but 19:30 in winter
/ EST). Fix: session.py selects a DST-shifted table (SESSION_WINDOWS_US_DST, London/NY
block 1h earlier) for dates inside the US-DST span (2nd Sun Mar → 1st Sun Nov).
"""
from datetime import date, datetime, timedelta, timezone

import pytest

from config import settings
from src.engine import session

DHAKA = timezone(timedelta(hours=6))


def _at(day: date, minute: int) -> datetime:
    return datetime(day.year, day.month, day.day, minute // 60, minute % 60, tzinfo=DHAKA)


# ═════════════════════════════════════════════════════════════════════════════
# _is_us_dst — the 2nd-Sun-Mar → 1st-Sun-Nov span (2026: Mar 8 – Nov 1)
# ═════════════════════════════════════════════════════════════════════════════
@pytest.mark.parametrize("d,expected", [
    (date(2026, 1, 15), False),   # deep winter (EST)
    (date(2026, 3, 7), False),    # day before DST begins
    (date(2026, 3, 8), True),     # DST begins (2nd Sunday of March 2026)
    (date(2026, 6, 24), True),    # summer (EDT)
    (date(2026, 10, 31), True),   # day before DST ends
    (date(2026, 11, 1), False),   # DST ends (1st Sunday of November 2026)
    (date(2026, 12, 20), False),  # deep winter again
])
def test_is_us_dst_boundaries(d, expected):
    assert session._is_us_dst(_at(d, 12 * 60)) is expected


# ═════════════════════════════════════════════════════════════════════════════
# The DST table shifts the London/NY windows 1h earlier in Dhaka
# ═════════════════════════════════════════════════════════════════════════════
def test_overlap_window_is_one_hour_earlier_in_summer():
    summer = date(2026, 6, 24)   # EDT
    winter = date(2026, 1, 7)    # EST
    # 18:30 Dhaka: in EDT this is the start of London/NY Overlap; in EST it's London Core.
    assert session.current_window_name(_at(summer, 18 * 60 + 30)) == "London/NY Overlap"
    assert session.current_window_name(_at(winter, 18 * 60 + 30)) == "London Core"
    # 21:00 Dhaka: EDT is already NY Core (past the overlap); EST is still Overlap (GREEN).
    assert session.current_window_name(_at(summer, 21 * 60)) == "NY Core"
    assert session.current_window_name(_at(winter, 21 * 60)) == "London/NY Overlap"


def test_summer_overlap_green_reaches_earlier():
    # The genuine EDT overlap ~18:30–20:30 Dhaka reads GREEN in summer…
    summer = date(2026, 6, 24)
    assert session.get_session_state(_at(summer, 19 * 60))["session_quality"] == "GREEN"
    # …and 21:00, which is peak-GREEN in the winter config, is now the calmer NY Core.
    assert session.get_session_state(_at(summer, 21 * 60))["session_quality"] == "YELLOW"


# ═════════════════════════════════════════════════════════════════════════════
# The DST table still tiles the full day (no gaps / overlaps) and preserves strings
# ═════════════════════════════════════════════════════════════════════════════
def test_dst_table_tiles_the_full_day():
    summer = date(2026, 6, 24)
    for minute in range(0, 1440):
        # Every minute resolves to exactly one window (raises if there's a gap).
        assert session.current_window_name(_at(summer, minute)) in settings.SESSION_WINDOWS_US_DST


def test_day_schedule_uses_dst_strings_in_summer():
    schedule = session.get_day_schedule(_at(date(2026, 6, 24), 0))
    by_name = {w["name"]: w for w in schedule}
    # The Overlap row shows the shifted 18:30–20:30 band, not the winter 19:30–21:30.
    assert (by_name["London/NY Overlap"]["start"], by_name["London/NY Overlap"]["end"]) == ("18:30", "20:30")
    # Chronological + complete.
    assert [w["name"] for w in schedule] == list(settings.SESSION_WINDOWS_US_DST)


def test_day_schedule_uses_est_strings_in_winter():
    schedule = session.get_day_schedule(_at(date(2026, 1, 7), 0))
    by_name = {w["name"]: w for w in schedule}
    assert (by_name["London/NY Overlap"]["start"], by_name["London/NY Overlap"]["end"]) == ("19:30", "21:30")
