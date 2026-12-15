"""Accuracy #4 — BTC derivatives positioning (funding / OI / long-short)."""
import asyncio
from datetime import datetime, timedelta, timezone

from src.collectors import derivatives as dv
from src.collectors import enrichment
from src.engine import brain
from src.outputs import api

DHAKA = timezone(timedelta(hours=6))
NOW = datetime(2027, 1, 12, 18, 0, tzinfo=DHAKA)


def test_parsers():
    assert dv.parse_funding({"lastFundingRate": "0.00061"}) == 0.00061
    assert dv.parse_funding({}) is None
    hist = [{"sumOpenInterest": str(100 + i)} for i in range(13)]
    assert abs(dv.parse_oi_change_pct(hist, 12) - 12.0) < 1e-9
    assert dv.parse_oi_change_pct([{"sumOpenInterest": "1"}], 12) is None
    assert dv.parse_long_short([{"longShortRatio": "2.8"}]) == 2.8
    assert dv.parse_long_short([]) is None


def test_crowding_rules():
    assert dv.assess_crowding(0.0006, 3.0, 1.2)["crowding"] == "LONGS"
    assert dv.assess_crowding(0.0006, 0.5, 2.9)["crowding"] == "LONGS"      # L/S support
    assert dv.assess_crowding(0.0006, 0.5, 1.2)["crowding"] is None         # funding alone
    assert dv.assess_crowding(-0.0004, 2.5, 1.0)["crowding"] == "SHORTS"
    assert dv.assess_crowding(0.0001, 9.0, 3.0)["crowding"] is None
    r = dv.assess_crowding(0.0006, 3.0, 2.7)["reasons"]
    assert r[0].startswith("funding +0.060%") and "OI +3.0%/1h" in r and "L/S 2.70" in r


def test_snapshot_fresh_gate(monkeypatch):
    monkeypatch.setattr(dv, "_cache", {"funding": 0.0006, "oi_change_pct": 3.0,
                                       "long_short": 1.0, "fetched_at": NOW})
    snap = dv.get_derivatives_snapshot(NOW)
    assert snap["crowding"] == "LONGS" and snap["oi_change_1h_pct"] == 3.0
    assert dv.get_derivatives_snapshot(NOW + timedelta(minutes=16)) is None


def test_refresh_never_raises_and_requires_funding(monkeypatch):
    async def none(*a, **k):
        return None
    monkeypatch.setattr(dv, "_get", none)
    assert asyncio.run(dv.refresh_derivatives()) is False


def test_refresh_caches(monkeypatch):
    async def fake(client, path, params):
        if "premiumIndex" in path:
            return {"lastFundingRate": "0.0001"}
        if "openInterestHist" in path:
            return [{"sumOpenInterest": "100"}, {"sumOpenInterest": "101"}]
        return [{"longShortRatio": "1.5"}]
    monkeypatch.setattr(dv, "_get", fake)
    monkeypatch.setattr(dv, "_now_dhaka", lambda: NOW)
    monkeypatch.setattr(dv, "_cache", dict(dv._cache))
    assert asyncio.run(dv.refresh_derivatives()) is True
    assert dv.get_derivatives_snapshot(NOW)["long_short_ratio"] == 1.5


def test_enrichment_copies_and_attaches(monkeypatch):
    monkeypatch.setattr(enrichment, "get_derivatives_snapshot", lambda now: {"crowding": None})
    btc, xau = {"price": 1.0}, {"price": 2.0}
    b2, x2 = enrichment.enrich_snapshots(btc, xau, NOW)
    assert b2["derivatives"] == {"crowding": None} and "derivatives" not in btc


def _snap(**kw):
    base = {"price": 103.0, "vwap": 100.0, "change_1h": 2.0, "change_24h": 6.0,
            "cvd": 10.0, "is_stale": False}
    base.update(kw)
    return base


def test_bias_cut_when_leaning_with_the_crowd():
    plain = brain.compute_asset_bias(_snap(), "BTCUSDT")
    crowd = {"crowding": "LONGS", "reasons": ["funding +0.060%/8h"]}
    cut = brain.compute_asset_bias(_snap(derivatives=crowd), "BTCUSDT")
    assert cut["strength"] == round(plain["strength"] * 0.85)
    assert "crowded longs (funding +0.060%/8h)" in cut["reason"]


def test_bias_named_not_boosted_against_the_crowd():
    plain = brain.compute_asset_bias(_snap(), "BTCUSDT")
    sq = brain.compute_asset_bias(_snap(derivatives={"crowding": "SHORTS"}), "BTCUSDT")
    assert sq["strength"] == plain["strength"] and "squeeze fuel" in sq["reason"]


def test_crowding_alert():
    alerts = api.add_crowding_alert([], {"crowding": "LONGS", "reasons": ["x"]}, NOW)
    assert alerts[0]["type"] == "WARNING" and "long squeeze" in alerts[0]["msg"]
    assert api.add_crowding_alert(alerts, {"crowding": "LONGS", "reasons": ["x"]}, NOW) == alerts
    assert api.add_crowding_alert([], None, NOW) == []
