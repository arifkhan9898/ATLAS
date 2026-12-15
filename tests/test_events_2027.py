"""2027 hardcoded fallback calendar — integrity + DST-correct Dhaka times (M4 follow-up)."""
from datetime import datetime, timedelta

from config import events_2026, events_2027
from src.collectors import calendar as cal

REQUIRED = {"event_id", "name", "datetime_dhaka", "tier", "affects",
            "btc_dir_if_hot", "xau_dir_if_hot", "forecast", "previous"}


def _dt(e):
    return datetime.fromisoformat(e["datetime_dhaka"])


def test_2027_events_schema_and_unique_ids():
    ids = set()
    for e in events_2027.EVENTS_2027:
        assert REQUIRED <= set(e)
        assert _dt(e).utcoffset() == timedelta(hours=6)
        assert _dt(e).year == 2027
        assert e["event_id"] not in ids
        ids.add(e["event_id"])


def test_2027_has_monthly_cpi_nfp_pce_and_seven_fomc_decisions():
    by_type = {}
    for e in events_2027.EVENTS_2027:
        by_type.setdefault(e["event_id"].split("_")[0], []).append(e)
    for t in ("CPI", "NFP", "PCE"):
        assert {_dt(e).month for e in by_type[t]} == set(range(1, 13)), t
    # Oct 26-27 is strategy-only (no decision) → 7 decisions, none in Oct/Dec.
    assert len(by_type["FOMC"]) == 7
    assert not {_dt(e).month for e in by_type["FOMC"]} & {10, 12}
    assert len(by_type["GDP"]) == 4


def _is_us_dst_2027(d):
    return datetime(2027, 3, 14).date() <= d < datetime(2027, 11, 7).date()


def test_2027_dhaka_times_follow_us_dst():
    for e in events_2027.EVENTS_2027:
        dt = _dt(e)
        if e["event_id"].startswith("FOMC"):
            us_day = (dt - timedelta(days=1)).date()        # 2 PM ET = next Dhaka day
            expected = (0, 0) if _is_us_dst_2027(us_day) else (1, 0)
        else:
            expected = (18, 30) if _is_us_dst_2027(dt.date()) else (19, 30)
        assert (dt.hour, dt.minute) == expected, e["event_id"]


def test_calendar_seeds_both_years_sorted():
    hc = cal._HARDCODED_EVENTS
    assert len(hc) == len(events_2026.EVENTS_2026) + len(events_2027.EVENTS_2027)
    assert hc == sorted(hc, key=_dt)


def test_next_tier1_crosses_year_boundary():
    now = datetime.fromisoformat("2026-12-24T00:00:00+06:00")
    saved = list(cal._calendar_cache)
    try:
        cal._calendar_cache = list(cal._HARDCODED_EVENTS)
        event, minutes = cal.get_next_tier1_event(now)
        assert event["event_id"] == "NFP_2027_01_08"
        assert minutes > 0
    finally:
        cal._calendar_cache = saved
