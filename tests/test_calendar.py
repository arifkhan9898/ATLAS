"""Session 5 tests — the live economic calendar (pure Layer A + degradation).

Hammers the Layer-A parse / enrich / merge functions with fixture JSON (a USD
CPI, a USD NFP, a USD PPI, a EUR event to be filtered, and a malformed entry),
then proves the Layer-B degradation boundary WITHOUT touching the real network:
fetch returns [] on a raised request, and refresh falls back to the hardcoded
list when the live feed is below the sanity floor.

No real feed is ever hit. Datetimes are built with a fixed +06:00 offset
(Asia/Dhaka has no 2026 DST) so they match the module's pytz Asia/Dhaka exactly.
"""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from config import events_2026, settings
from src.collectors import calendar as cal

DHAKA = timezone(timedelta(hours=6))


# ── Restore the module-level cache after every test ──────────────────────────
# refresh_* tests REASSIGN the global cache; snapshot + restore it so the rest of
# the suite (brain/telegram read through this module) always sees the pristine
# hardcoded cache.
@pytest.fixture(autouse=True)
def _restore_cache():
    saved = cal._calendar_cache
    yield
    cal._calendar_cache = saved


# ── Raw feed fixtures (shape mirrors Forex Factory ff_calendar_thisweek.json) ──
def raw_cpi() -> dict:
    # 08:30 EDT (-04:00) → 18:30 Dhaka (matches the hardcoded CPI release time).
    return {
        "title": "Core CPI m/m", "country": "USD",
        "date": "2026-07-14T08:30:00-04:00", "impact": "High",
        "forecast": "0.3%", "previous": "0.2%", "actual": None,
    }


def raw_nfp() -> dict:
    return {
        "title": "Non-Farm Employment Change", "country": "USD",
        "date": "2026-07-16T08:30:00-04:00", "impact": "High",
        "forecast": "180K", "previous": "175K",
    }


def raw_ppi() -> dict:
    return {
        "title": "PPI m/m", "country": "USD",
        "date": "2026-07-13T08:30:00-04:00", "impact": "Medium",
        "forecast": "0.2%", "previous": "0.1%",
    }


def raw_eur() -> dict:
    return {
        "title": "German Ifo Business Climate", "country": "EUR",
        "date": "2026-07-14T04:00:00-04:00", "impact": "Medium",
    }


def raw_malformed() -> dict:
    # Missing the date field entirely → must be skipped, never crash.
    return {"title": "Mystery Event", "country": "USD", "impact": "High"}


# ═════════════════════════════════════════════════════════════════════════════
# parse_feed_entry
# ═════════════════════════════════════════════════════════════════════════════
def test_parse_filters_non_usd_country():
    assert cal.parse_feed_entry(raw_eur()) is None


def test_parse_accepts_us_country_labels():
    # T8: country filter is now a case-insensitive membership check over US labels.
    base = {"title": "Core CPI m/m", "date": "2026-07-14T08:30:00-04:00", "impact": "High"}
    assert cal.parse_feed_entry({**base, "country": "US"}) is not None
    assert cal.parse_feed_entry({**base, "country": "United States"}) is not None
    assert cal.parse_feed_entry({**base, "country": "usd"}) is not None


def test_parse_still_rejects_eur_after_label_widening():
    # T8: widening to US labels must NOT start accepting non-US countries.
    base = {"title": "German Ifo", "date": "2026-07-14T08:30:00-04:00", "impact": "High"}
    assert cal.parse_feed_entry({**base, "country": "EUR"}) is None


def test_parse_skips_malformed_missing_date():
    assert cal.parse_feed_entry(raw_malformed()) is None


def test_parse_skips_unparseable_date():
    bad = {"title": "X", "country": "USD", "date": "not-a-date", "impact": "High"}
    assert cal.parse_feed_entry(bad) is None


def test_parse_skips_naive_date_without_offset():
    # A date with no UTC offset can't be anchored to the Dhaka clock → skip.
    naive = {"title": "X", "country": "USD", "date": "2026-07-14T08:30:00", "impact": "High"}
    assert cal.parse_feed_entry(naive) is None


def test_parse_non_dict_is_none():
    assert cal.parse_feed_entry("nope") is None
    assert cal.parse_feed_entry(None) is None


def test_parse_usd_cpi_normalizes_to_dhaka_aware():
    n = cal.parse_feed_entry(raw_cpi())
    assert n is not None
    assert n["name"] == "Core CPI m/m"
    dt = n["datetime_dhaka"]
    assert dt.tzinfo is not None
    assert dt.utcoffset() == timedelta(hours=6)        # Dhaka +06:00
    assert (dt.hour, dt.minute) == (18, 30)            # 08:30 EDT → 18:30 Dhaka
    assert (dt.year, dt.month, dt.day) == (2026, 7, 14)
    assert n["raw_impact"] == "High"
    assert n["forecast"] == "0.3%" and n["previous"] == "0.2%"


# ═════════════════════════════════════════════════════════════════════════════
# classify_tier
# ═════════════════════════════════════════════════════════════════════════════
def test_classify_cpi_is_tier1():
    assert cal.classify_tier("Core CPI m/m", "High") == 1


def test_classify_nfp_is_tier1():
    assert cal.classify_tier("Non-Farm Employment Change", "High") == 1


def test_classify_ppi_is_tier2():
    assert cal.classify_tier("PPI m/m", "Medium") == 2


def test_classify_unknown_high_is_tier2():
    # Unrecognized High-impact → Tier 2 (notable, but NOT a curated standdown).
    assert cal.classify_tier("Trade Balance", "High") == 2


def test_classify_unknown_low_is_tier3():
    assert cal.classify_tier("Some Minor Survey", "Low") == 3


def test_classify_unknown_medium_is_tier3():
    assert cal.classify_tier("Some Minor Survey", "Medium") == 3


def test_classify_fomc_member_speaks_is_tier2():
    # Fed-speak / governor speeches are Tier 2, NOT the Tier-1 standdown set (D1).
    assert cal.classify_tier("FOMC Member Williams Speaks", "Low") == 2
    assert cal.classify_tier("FOMC Member Waller Speaks", "Low") == 2


def test_classify_curated_tier1_still_fire_after_fedspeak_guard():
    # The guard must not regress the genuine Tier-1 standdown set (D1 + D8).
    assert cal.classify_tier("Core PCE Price Index m/m", "High") == 1
    assert cal.classify_tier("FOMC Statement", "High") == 1
    assert cal.classify_tier("Federal Funds Rate", "High") == 1


def test_classify_advance_gdp_reversed_title_is_tier1():
    # Forex Factory titles it "Advance GDP q/q" (reversed) — must still be Tier 1 (D1).
    assert cal.classify_tier("Advance GDP q/q", "High") == 1


def test_classify_final_gdp_is_tier2():
    # Only the ADVANCE GDP print earns Tier 1; Final/Prelim stay Tier 2 (D1).
    assert cal.classify_tier("Final GDP q/q", "High") == 2


# ═════════════════════════════════════════════════════════════════════════════
# derive_directional_bias
# ═════════════════════════════════════════════════════════════════════════════
def test_bias_cpi_is_divergence():
    assert cal.derive_directional_bias("Core CPI m/m") == ("bearish", "bullish")


def test_bias_pce_is_divergence():
    assert cal.derive_directional_bias("Core PCE Price Index m/m") == ("bearish", "bullish")


def test_bias_rate_decision_both_bearish():
    assert cal.derive_directional_bias("Federal Funds Rate") == ("bearish", "bearish")
    assert cal.derive_directional_bias("FOMC Statement") == ("bearish", "bearish")


def test_bias_nfp_btc_bearish_xau_mixed():
    assert cal.derive_directional_bias("Non-Farm Employment Change") == ("bearish", "mixed")


def test_bias_growth_is_mixed():
    # D2 (INTENTIONAL): Advance GDP (strong growth) → BTC bullish / XAU bearish,
    # matching events_2026.py. Other GDP prints stay direction-neutral.
    assert cal.derive_directional_bias("Advance GDP q/q") == ("bullish", "bearish")
    assert cal.derive_directional_bias("Final GDP q/q") == ("mixed", "mixed")


def test_bias_unknown_is_mixed_no_claimed_edge():
    assert cal.derive_directional_bias("Trade Balance") == ("mixed", "mixed")


# ═════════════════════════════════════════════════════════════════════════════
# enrich_event — full events_2026 schema
# ═════════════════════════════════════════════════════════════════════════════
_REQUIRED_EVENT_KEYS = {
    "event_id", "name", "datetime_dhaka", "tier", "affects",
    "btc_dir_if_hot", "xau_dir_if_hot", "forecast", "previous", "actual",
}


def test_enrich_produces_full_schema():
    e = cal.enrich_event(cal.parse_feed_entry(raw_cpi()))
    assert set(e) >= _REQUIRED_EVENT_KEYS
    assert e["event_id"].startswith("CPI_2026_07_14")
    assert e["name"] == "Core CPI m/m"
    assert e["datetime_dhaka"].endswith("+06:00")       # tz-aware ISO
    assert e["tier"] == 1
    assert e["affects"] == ["BTCUSDT", "PAXGUSDT"]
    assert e["btc_dir_if_hot"] == "bearish" and e["xau_dir_if_hot"] == "bullish"
    assert e["forecast"] == "0.3%" and e["previous"] == "0.2%"


def test_enrich_matches_hardcoded_event_keys():
    # The enriched live event must carry the SAME keys the hardcoded calendar does
    # (so downstream is identical). Hardcoded lacks "actual"; that's an additive
    # extension, so live keys are a SUPERSET.
    live = cal.enrich_event(cal.parse_feed_entry(raw_cpi()))
    hardcoded_keys = set(events_2026.EVENTS_2026[0])
    assert hardcoded_keys <= set(live)


def test_enrich_carries_actual_when_present():
    raw = raw_cpi()
    raw["actual"] = "0.4%"
    e = cal.enrich_event(cal.parse_feed_entry(raw))
    assert e["actual"] == "0.4%"


# ═════════════════════════════════════════════════════════════════════════════
# current_week_range
# ═════════════════════════════════════════════════════════════════════════════
def test_current_week_range_wednesday_maps_to_mon_sun():
    # 2026-07-15 is a Wednesday → week is Mon 2026-07-13 → Sun 2026-07-19.
    start, end = cal.current_week_range(datetime(2026, 7, 15, 12, 0, tzinfo=DHAKA))
    assert (start.year, start.month, start.day) == (2026, 7, 13)
    assert (start.hour, start.minute, start.second) == (0, 0, 0)
    assert start.weekday() == 0                          # Monday
    assert (end.year, end.month, end.day) == (2026, 7, 19)
    assert (end.hour, end.minute) == (23, 59)
    assert end.weekday() == 6                            # Sunday


def test_current_week_range_naive_now_is_dhaka():
    start, end = cal.current_week_range(datetime(2026, 7, 15, 12, 0))
    assert start.utcoffset() == timedelta(hours=6)
    assert (start.month, start.day) == (7, 13)


# ═════════════════════════════════════════════════════════════════════════════
# merge_calendars — live owns this week, hardcoded is the future fallback
# ═════════════════════════════════════════════════════════════════════════════
def _live_this_week() -> list[dict]:
    # Two live events INSIDE the 2026-07-13 → 07-19 week.
    return [
        cal.enrich_event(cal.parse_feed_entry(raw_cpi())),   # 2026-07-14 18:30
        cal.enrich_event(cal.parse_feed_entry(raw_nfp())),   # 2026-07-16 18:30
    ]


def test_merge_takes_all_live_events():
    now = datetime(2026, 7, 15, 12, 0, tzinfo=DHAKA)        # Wed in the week
    merged = cal.merge_calendars(_live_this_week(), events_2026.EVENTS_2026, now)
    names = {e["name"] for e in merged}
    assert "Core CPI m/m" in names                         # live CPI present
    assert "Non-Farm Employment Change" in names           # live NFP present


def test_merge_drops_hardcoded_inside_current_week_no_dupe():
    now = datetime(2026, 7, 15, 12, 0, tzinfo=DHAKA)
    merged = cal.merge_calendars(_live_this_week(), events_2026.EVENTS_2026, now)
    names = {e["name"] for e in merged}
    # Hardcoded CPI (07-14) and PPI (07-13) fall inside this week → dropped (live owns it).
    assert "US CPI Inflation Data (Jun)" not in names
    assert "US Producer Price Index (Jun)" not in names


def test_merge_keeps_future_hardcoded():
    now = datetime(2026, 7, 15, 12, 0, tzinfo=DHAKA)
    merged = cal.merge_calendars(_live_this_week(), events_2026.EVENTS_2026, now)
    names = {e["name"] for e in merged}
    # FOMC (2026-07-30) is AFTER this week → kept as the future fallback.
    assert "FOMC Rate Decision (Jul 28-29 meeting)" in names


def test_merge_drops_past_hardcoded():
    now = datetime(2026, 7, 15, 12, 0, tzinfo=DHAKA)
    merged = cal.merge_calendars(_live_this_week(), events_2026.EVENTS_2026, now)
    names = {e["name"] for e in merged}
    # NFP (2026-07-03) is BEFORE this week and live owns the week → not present.
    assert "US Non-Farm Payrolls (Jun)" not in names


def test_merge_result_is_sorted_by_datetime():
    now = datetime(2026, 7, 15, 12, 0, tzinfo=DHAKA)
    merged = cal.merge_calendars(_live_this_week(), events_2026.EVENTS_2026, now)
    times = [datetime.fromisoformat(e["datetime_dhaka"]) for e in merged]
    assert times == sorted(times)


# ═════════════════════════════════════════════════════════════════════════════
# Layer B — degradation boundary (no real network)
# ═════════════════════════════════════════════════════════════════════════════
def test_fetch_returns_empty_on_request_error(monkeypatch):
    # Force httpx to raise → fetch must swallow it and return [] (never raise).
    import httpx

    def boom(*args, **kwargs):
        raise RuntimeError("network down")

    monkeypatch.setattr(httpx, "AsyncClient", boom)
    assert asyncio.run(cal.fetch_live_calendar()) == []


def test_refresh_below_sanity_falls_back_to_hardcoded(monkeypatch):
    # Live returns too few events → refresh must report "fallback" and load the
    # hardcoded list, with a still-sane next Tier 1.
    async def thin_live():
        return [cal.enrich_event(cal.parse_feed_entry(raw_cpi()))]   # 1 < sanity (3)

    monkeypatch.setattr(cal, "fetch_live_calendar", thin_live)
    source = asyncio.run(cal.refresh_calendar(now=datetime(2026, 7, 15, 12, 0, tzinfo=DHAKA)))
    assert source == "fallback"
    assert cal._calendar_cache == cal._HARDCODED_EVENTS

    event, minutes = cal.get_next_tier1_event(datetime(2026, 7, 15, 12, 0, tzinfo=DHAKA))
    assert event is not None and event["tier"] == 1 and minutes >= 0


def test_refresh_empty_live_falls_back(monkeypatch):
    async def no_live():
        return []

    monkeypatch.setattr(cal, "fetch_live_calendar", no_live)
    source = asyncio.run(cal.refresh_calendar(now=datetime(2026, 7, 15, 12, 0, tzinfo=DHAKA)))
    assert source == "fallback"
    assert cal._calendar_cache == cal._HARDCODED_EVENTS


def test_refresh_healthy_live_goes_live_and_merges(monkeypatch):
    # Enough live events (>= sanity) → "live"; cache is the merged set and the
    # live CPI is readable through the sync reader.
    async def fat_live():
        return [
            cal.enrich_event(cal.parse_feed_entry(raw_cpi())),   # 07-14
            cal.enrich_event(cal.parse_feed_entry(raw_nfp())),   # 07-16
            cal.enrich_event(cal.parse_feed_entry(raw_ppi())),   # 07-13
        ]

    monkeypatch.setattr(cal, "fetch_live_calendar", fat_live)
    now = datetime(2026, 7, 15, 12, 0, tzinfo=DHAKA)
    source = asyncio.run(cal.refresh_calendar(now=now))
    assert source == "live"

    todays = cal.get_events_for_day(datetime(2026, 7, 14, 12, 0, tzinfo=DHAKA))
    assert any(e["name"] == "Core CPI m/m" for e in todays)
    # Future hardcoded survived the merge into the cache.
    assert any(e["name"] == "FOMC Rate Decision (Jul 28-29 meeting)" for e in cal._calendar_cache)


# ═════════════════════════════════════════════════════════════════════════════
# Sync reads default to the hardcoded cache (works before any fetch)
# ═════════════════════════════════════════════════════════════════════════════
def test_sync_reads_work_before_any_fetch():
    # The cache is seeded to the hardcoded list on import → reads work immediately
    # and match events_2026 exactly (the migrated brain/telegram rely on this).
    now = datetime(2026, 7, 14, 12, 0, tzinfo=DHAKA)
    cal_event, cal_minutes = cal.get_next_tier1_event(now)
    hc_event, hc_minutes = events_2026.get_next_tier1_event(now)
    assert cal_event == hc_event and cal_minutes == hc_minutes
    assert cal.get_events_for_day(now) == events_2026.get_events_for_day(now)


# ═════════════════════════════════════════════════════════════════════════════
# get_recent_released_events (T4) — released-within-window + actual-present filter
# ═════════════════════════════════════════════════════════════════════════════
def _released_event(name: str, dt_iso: str, actual) -> dict:
    """A minimal enriched-shape event for the recent-released reader tests."""
    ev = {
        "event_id": f"X_{name}",
        "name": name,
        "datetime_dhaka": dt_iso,
        "tier": 1,
        "forecast": "0.3%",
        "previous": "0.2%",
    }
    if actual is not None:
        ev["actual"] = actual
    return ev


def test_recent_released_returns_in_window_event_with_actual():
    now = datetime(2026, 7, 14, 19, 0, tzinfo=DHAKA)        # 30 min after an 18:30 release
    cal._calendar_cache = [
        _released_event("Core CPI m/m", "2026-07-14T18:30:00+06:00", "0.7%"),
    ]
    out = cal.get_recent_released_events(now, 120)
    assert len(out) == 1
    assert out[0]["name"] == "Core CPI m/m"
    assert out[0]["actual"] == "0.7%"


def test_recent_released_excludes_future_event():
    now = datetime(2026, 7, 14, 12, 0, tzinfo=DHAKA)        # before the 18:30 release
    cal._calendar_cache = [
        _released_event("Core CPI m/m", "2026-07-14T18:30:00+06:00", "0.7%"),
    ]
    assert cal.get_recent_released_events(now, 120) == []


def test_recent_released_excludes_actual_none_or_empty():
    now = datetime(2026, 7, 14, 19, 0, tzinfo=DHAKA)
    cal._calendar_cache = [
        _released_event("Core CPI m/m", "2026-07-14T18:30:00+06:00", None),   # no actual key
        _released_event("Core PCE",     "2026-07-14T18:35:00+06:00", ""),     # empty actual
    ]
    assert cal.get_recent_released_events(now, 120) == []


def test_recent_released_excludes_event_older_than_window():
    now = datetime(2026, 7, 14, 21, 0, tzinfo=DHAKA)        # 150 min after 18:30
    cal._calendar_cache = [
        _released_event("Core CPI m/m", "2026-07-14T18:30:00+06:00", "0.7%"),
    ]
    assert cal.get_recent_released_events(now, 120) == []   # 150 > 120-min window


def test_recent_released_sorted_soonest_first():
    now = datetime(2026, 7, 14, 19, 30, tzinfo=DHAKA)
    cal._calendar_cache = [
        _released_event("Late",  "2026-07-14T19:00:00+06:00", "1"),
        _released_event("Early", "2026-07-14T18:30:00+06:00", "1"),
    ]
    out = cal.get_recent_released_events(now, 120)
    assert [e["name"] for e in out] == ["Early", "Late"]    # ascending datetime


def test_recent_released_empty_on_hardcoded_fallback():
    # The hardcoded calendar carries no `actual` key → reader returns [] by construction.
    now = datetime(2026, 7, 14, 19, 0, tzinfo=DHAKA)
    cal._calendar_cache = list(events_2026.EVENTS_2026)
    assert cal.get_recent_released_events(now, 120) == []


# ═════════════════════════════════════════════════════════════════════════════
# classify_tier — word-boundary matching (fix: no "war" inside "warehouse")
# ═════════════════════════════════════════════════════════════════════════════
def test_classify_tier_no_substring_false_positive():
    # Short curated keywords must NOT fire as substrings of ordinary econ titles.
    assert cal.classify_tier("Warehouse Inventories m/m", "Medium") != 1
    assert cal.classify_tier("Wards Total Vehicle Sales", "Medium") != 1


def test_classify_tier_standalone_keyword_still_tier1():
    # A genuine standalone Tier-1 keyword still matches on the word boundary.
    assert cal.classify_tier("War escalates in the region", "High") == 1
    assert cal.classify_tier("Core CPI m/m", "High") == 1


def test_classify_tier_regressions():
    assert cal.classify_tier("Advance GDP q/q", "High") == 1      # special-case path
    assert cal.classify_tier("PPI m/m", "Medium") == 2            # Tier 2 keyword
    assert cal.classify_tier("Federal Funds Rate", "High") == 1   # rate decision


# ═════════════════════════════════════════════════════════════════════════════
# merge_calendars de-dups duplicate live rows (fix #10)
# ═════════════════════════════════════════════════════════════════════════════
def test_merge_dedups_duplicate_live_rows():
    now = datetime(2026, 7, 15, 12, 0, tzinfo=DHAKA)
    original = cal.enrich_event(cal.parse_feed_entry(raw_cpi()))
    revision = {**original, "actual": "0.9%"}     # same event_id, a revised actual
    merged = cal.merge_calendars([original, revision], [], now)
    same = [e for e in merged if e["event_id"] == original["event_id"]]
    assert len(same) == 1                          # collapsed to one row
    assert same[0]["actual"] == "0.9%"             # the LAST (revised) row wins
    ids = [e["event_id"] for e in merged]
    assert len(ids) == len(set(ids))               # no duplicate event_ids overall


def test_classify_tier_adp_is_tier2_not_tier1():
    # "ADP Non-Farm Employment Change" contains the Tier-1 keyword "non-farm", but ADP
    # is the private-payrolls preview (Tier 2, §8) — only the govt NFP earns Tier 1.
    assert cal.classify_tier("ADP Non-Farm Employment Change", "High") == 2
    assert cal.classify_tier("US Non-Farm Payrolls", "High") == 1   # the real NFP stays T1
