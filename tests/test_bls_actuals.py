"""Accuracy #9 — faster CPI / jobs actuals from the BLS public API."""
import asyncio
from datetime import datetime, timedelta

import pytz

from src.collectors import bls, calendar

DHAKA = pytz.timezone("Asia/Dhaka")
REL = DHAKA.localize(datetime(2026, 12, 10, 19, 30))     # Nov CPI, released Dec 10


def _series(sid, points):
    return {"seriesID": sid, "data": [{"year": str(y), "period": f"M{m:02d}", "value": str(v)}
                                      for y, m, v in points]}


def _payload():
    cpi = [(2026, 11, 320.96), (2026, 10, 320.0)]
    core = [(2026, 11, 330.66), (2026, 10, 330.0)]
    nsa = [(2026, 11, 315.0)] + [(2026, m, 312.0) for m in range(1, 11)] + [(2025, 11, 306.0)]
    pay = [(2026, 11, 160227.0), (2026, 10, 160000.0)]
    un = [(2026, 11, 4.2), (2026, 13 - 1, 4.1)]
    return {"status": "REQUEST_SUCCEEDED", "Results": {"series": [
        _series("CUSR0000SA0", cpi), _series("CUSR0000SA0L1E", core),
        _series("CUUR0000SA0", nsa), _series("CES0000000001", pay),
        _series("LNS14000000", un[:1]),
        {"seriesID": "CUUR0000SA0L1E", "data": [{"year": "2026", "period": "M13", "value": "1"}]},
    ]}}


def test_parse_and_compute_values():
    series = bls.parse_bls_response(_payload())
    assert series["core_nsa"] == []                       # M13 annual average skipped
    vals = bls.compute_values(series)
    assert vals["cpi_mm"] == ((2026, 11), "0.3%")
    assert vals["core_cpi_mm"] == ((2026, 11), "0.2%")
    assert vals["cpi_yy"] == ((2026, 11), "2.9%")
    assert vals["nfp"] == ((2026, 11), "227K")
    assert vals["unemployment"] == ((2026, 11), "4.2%")
    assert "core_cpi_yy" not in vals
    assert bls.parse_bls_response({"status": "REQUEST_NOT_PROCESSED"}) == {}
    assert bls.parse_bls_response(None) == {}


def test_match_series_key():
    assert bls.match_series_key("CPI m/m") == "cpi_mm"
    assert bls.match_series_key("Core CPI m/m") == "core_cpi_mm"
    assert bls.match_series_key("CPI y/y") == "cpi_yy"
    assert bls.match_series_key("Non-Farm Employment Change") == "nfp"
    assert bls.match_series_key("Unemployment Rate") == "unemployment"
    assert bls.match_series_key("Core PCE Price Index m/m") is None
    assert bls.match_series_key("US CPI") is None        # hardcoded, no forecast anyway


def _ev(name, dt=REL, actual=None):
    return {"name": name, "datetime_dhaka": dt.isoformat(), "actual": actual, "forecast": "0.2%"}


def test_pending_window_and_resolve_requires_right_month():
    evs = [_ev("CPI m/m"), _ev("Core CPI m/m", actual="0.3%"), _ev("Core PCE Price Index m/m")]
    assert [e["name"] for e in bls.pending_releases(evs, REL + timedelta(minutes=5))] == ["CPI m/m"]
    assert bls.pending_releases(evs, REL - timedelta(minutes=1)) == []
    assert bls.pending_releases(evs, REL + timedelta(minutes=40)) == []
    vals = bls.compute_values(bls.parse_bls_response(_payload()))
    got = bls.resolve_actuals([_ev("CPI m/m")], vals)
    assert got == {f"CPI m/m|{REL.isoformat()}": "0.3%"}
    stale = {"cpi_mm": ((2026, 10), "0.1%")}               # last month's print
    assert bls.resolve_actuals([_ev("CPI m/m")], stale) == {}


def test_calendar_overlay_feeds_recent_released(monkeypatch):
    ev = {**_ev("CPI m/m"), "event_id": "CPI_2026_12_10", "tier": 1}
    monkeypatch.setattr(calendar, "_calendar_cache", [ev])
    monkeypatch.setattr(calendar, "_actual_overrides", {})
    now = REL + timedelta(minutes=3)
    assert calendar.get_recent_released_events(now) == []
    calendar.set_actual_override(bls.overlay_key(ev), "0.3%")
    got = calendar.get_recent_released_events(now)
    assert got[0]["actual"] == "0.3%" and got[0]["actual_source"] == "BLS"
    # the feed wins once it carries its own actual
    monkeypatch.setattr(calendar, "_calendar_cache", [{**ev, "actual": "0.4%"}])
    assert calendar.get_recent_released_events(now)[0]["actual"] == "0.4%"


def test_refresh_makes_no_call_on_a_quiet_day(monkeypatch):
    called = []

    async def fake_fetch(year):
        called.append(year)
        return {}
    monkeypatch.setattr(bls, "fetch_bls", fake_fetch)
    monkeypatch.setattr(calendar, "get_events_for_day", lambda now: [_ev("Core PCE Price Index m/m")])
    assert asyncio.run(bls.refresh_bls_actuals(REL + timedelta(minutes=5))) == {}
    assert called == []


def test_refresh_overlays_when_waiting(monkeypatch):
    async def fake_fetch(year):
        return bls.parse_bls_response(_payload())
    monkeypatch.setattr(bls, "fetch_bls", fake_fetch)
    monkeypatch.setattr(calendar, "get_events_for_day", lambda now: [_ev("CPI m/m")])
    monkeypatch.setattr(calendar, "_actual_overrides", {})
    got = asyncio.run(bls.refresh_bls_actuals(REL + timedelta(minutes=5)))
    assert list(got.values()) == ["0.3%"]
    assert calendar._actual_overrides[f"CPI m/m|{REL.isoformat()}"] == "0.3%"
