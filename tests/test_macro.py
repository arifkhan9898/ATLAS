"""Optional macro enrichment — DXY (Yahoo) + US10Y (FRED). No network."""
import asyncio
from datetime import datetime, timedelta, timezone

from src.collectors import macro

DHAKA = timezone(timedelta(hours=6))
NOW = datetime(2027, 1, 5, 20, 0, tzinfo=DHAKA)


def test_parse_yahoo_chart():
    good = {"chart": {"result": [{"meta": {"regularMarketPrice": 98.42}}]}}
    assert macro.parse_yahoo_chart(good) == 98.42
    for bad in (None, {}, {"chart": {"result": []}},
                {"chart": {"result": [{"meta": {"regularMarketPrice": "x"}}]}},
                {"chart": {"result": [{"meta": {"regularMarketPrice": 0}}]}}):
        assert macro.parse_yahoo_chart(bad) is None


def test_parse_fred_skips_missing_dots():
    payload = {"observations": [{"date": "2027-01-04", "value": "."},
                                {"date": "2027-01-01", "value": "4.21"}]}
    assert macro.parse_fred_observations(payload) == (4.21, "2027-01-01")
    assert macro.parse_fred_observations({"observations": [{"value": "."}]}) is None
    assert macro.parse_fred_observations(None) is None


def test_fresh_value_drops_old_values():
    assert macro.fresh_value(1.0, NOW - timedelta(minutes=10), NOW, 15) == 1.0
    assert macro.fresh_value(1.0, NOW - timedelta(minutes=16), NOW, 15) is None
    assert macro.fresh_value(None, NOW, NOW, 15) is None
    assert macro.fresh_value(1.0, None, NOW, 15) is None


def test_refresh_dxy_caches_and_snapshot_gates(monkeypatch):
    async def fake_get(url, params=None):
        return {"chart": {"result": [{"meta": {"regularMarketPrice": 99.1}}]}}

    monkeypatch.setattr(macro, "_get_json", fake_get)
    monkeypatch.setattr(macro, "_now_dhaka", lambda: NOW)
    monkeypatch.setattr(macro, "_cache", {k: {"value": None, "fetched_at": None, "as_of": None}
                                          for k in ("dxy", "us10y")})
    assert asyncio.run(macro.refresh_dxy()) == 99.1
    assert macro.get_macro_snapshot(NOW)["dxy"] == 99.1
    later = NOW + timedelta(minutes=macro.DXY_MAX_AGE_MINUTES + 1)
    snap = macro.get_macro_snapshot(later)
    assert snap["dxy"] is None and snap["dxy_as_of"] is None   # frozen → honest None


def test_failed_fetch_keeps_none(monkeypatch):
    async def fake_get(url, params=None):
        return None

    monkeypatch.setattr(macro, "_get_json", fake_get)
    monkeypatch.setattr(macro, "_cache", {k: {"value": None, "fetched_at": None, "as_of": None}
                                          for k in ("dxy", "us10y")})
    assert asyncio.run(macro.refresh_dxy()) is None
    assert macro.get_macro_snapshot(NOW)["dxy"] is None


def test_us10y_noop_without_key(monkeypatch):
    called = []

    async def fake_get(url, params=None):
        called.append(url)
        return None

    monkeypatch.setattr(macro, "_get_json", fake_get)
    monkeypatch.setattr(macro, "get_secret", lambda name: None)
    assert asyncio.run(macro.refresh_us10y()) is None
    assert called == []


def test_us10y_with_key(monkeypatch):
    async def fake_get(url, params=None):
        assert params["series_id"] == "DGS10" and params["api_key"] == "k"
        return {"observations": [{"date": "2027-01-04", "value": "4.30"}]}

    monkeypatch.setattr(macro, "_get_json", fake_get)
    monkeypatch.setattr(macro, "get_secret", lambda name: "k")
    monkeypatch.setattr(macro, "_now_dhaka", lambda: NOW)
    monkeypatch.setattr(macro, "_cache", {k: {"value": None, "fetched_at": None, "as_of": None}
                                          for k in ("dxy", "us10y")})
    assert asyncio.run(macro.refresh_us10y()) == 4.30
    snap = macro.get_macro_snapshot(NOW)
    assert snap["us10y"] == 4.30 and snap["us10y_as_of"] == "2027-01-04"
