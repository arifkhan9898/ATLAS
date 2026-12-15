"""Accuracy #6 — DXY trend parsed from Yahoo closes and applied to the gold bias."""
from datetime import datetime, timedelta

import pytz

from src.collectors import macro
from src.collectors.enrichment import enrich_snapshots
from src.engine import brain
from src.engine.outcomes import build_prediction_record

UTC = pytz.UTC
NOW = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)


def _closes(start_val: float, end_val: float, minutes: int = 180, last_lag: int = 5):
    n = minutes // 5 + 1
    t_end = int(NOW.timestamp()) - last_lag * 60
    return [(t_end - (n - 1 - i) * 300, start_val + (end_val - start_val) * i / (n - 1))
            for i in range(n)]


def test_parse_yahoo_closes_skips_nulls_and_malformed():
    payload = {"chart": {"result": [{"timestamp": [3, 1, 2],
                                     "indicators": {"quote": [{"close": [100.0, None, 99.5]}]}}]}}
    assert macro.parse_yahoo_closes(payload) == [(2, 99.5), (3, 100.0)]
    assert macro.parse_yahoo_closes({"chart": None}) == []
    assert macro.parse_yahoo_closes(None) == []


def test_dxy_trend_labels():
    up = macro.dxy_trend(_closes(100.0, 100.5), NOW)
    assert up["label"] == "UP" and up["change_pct"] > 0.1
    down = macro.dxy_trend(_closes(100.0, 99.5), NOW)
    assert down["label"] == "DOWN"
    flat = macro.dxy_trend(_closes(100.0, 100.02), NOW)
    assert flat["label"] == "FLAT"


def test_dxy_trend_none_when_shut_or_short():
    assert macro.dxy_trend(_closes(100, 101, last_lag=90), NOW) is None   # no recent print
    assert macro.dxy_trend(_closes(100, 101, minutes=60), NOW) is None    # < 2h history
    assert macro.dxy_trend([], NOW) is None


def test_get_dxy_trend_gated_by_fetch_freshness(monkeypatch):
    monkeypatch.setitem(macro._cache, "dxy", {"value": 100.5, "fetched_at": NOW,
                                              "as_of": "x", "closes": _closes(100, 100.5)})
    assert macro.get_dxy_trend(NOW)["label"] == "UP"
    assert macro.get_dxy_trend(NOW + timedelta(hours=1)) is None   # fetch too old


def _gold_snap(direction: int, dxy_label: str | None):
    p = 2000.0
    snap = {"price": p, "vwap": p * (1 - 0.01 * direction), "above_vwap": direction > 0,
            "change_1h": 0.6 * direction, "change_24h": 1.5 * direction,
            "cvd": 10.0 * direction, "is_stale": False}
    if dxy_label:
        snap["dxy_trend"] = {"label": dxy_label, "change_pct": 0.3 if dxy_label == "UP" else -0.3,
                             "lookback_minutes": 120}
    return snap


def test_gold_lean_fighting_the_dollar_is_cut():
    base = brain.compute_asset_bias(_gold_snap(+1, None), "PAXGUSDT")
    fight = brain.compute_asset_bias(_gold_snap(+1, "UP"), "PAXGUSDT")
    confirm = brain.compute_asset_bias(_gold_snap(+1, "DOWN"), "PAXGUSDT")
    assert fight["strength"] < base["strength"]
    assert "fighting the dollar" in fight["reason"]
    assert confirm["strength"] == base["strength"]
    assert "dollar confirms" in confirm["reason"]


def test_flat_dxy_has_no_effect():
    base = brain.compute_asset_bias(_gold_snap(-1, None), "PAXGUSDT")
    flat = brain.compute_asset_bias(_gold_snap(-1, "FLAT"), "PAXGUSDT")
    assert flat == base


def test_enrichment_attaches_dxy_to_gold_only(monkeypatch):
    monkeypatch.setattr("src.collectors.enrichment.get_dxy_trend", lambda now: {"label": "UP"})
    monkeypatch.setattr("src.collectors.enrichment.get_derivatives_snapshot", lambda now: None)
    b, x = enrich_snapshots({"price": 1}, {"price": 2}, NOW)
    assert x["dxy_trend"] == {"label": "UP"} and "dxy_trend" not in b


def test_outcome_record_carries_dxy_label():
    state = {"stance": "CAUTIOUS", "btc": {"price": 1.0}, "xau": {"price": 2.0, "dxy_trend": {"label": "DOWN"}},
             "btc_bias": "NEUTRAL", "xau_bias": "BULLISH", "xau_bias_strength": 50}
    rec = build_prediction_record(state, NOW)
    assert rec["xau"]["dxy"] == "DOWN"
