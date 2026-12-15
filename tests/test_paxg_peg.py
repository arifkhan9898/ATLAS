"""Accuracy #8 — PAXG peg vs COMEX gold futures (GC=F)."""
import asyncio
from datetime import datetime, timedelta

import pytz

from src.collectors import gold_ref
from src.engine import brain
from src.outputs.api import add_depeg_alert

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=pytz.UTC)
END = int(NOW.timestamp()) // 300 * 300 - 300


def _pair(n=40, premium_pct=-0.3, last_premium=None, gc=2000.0):
    paxg, futs = [], []
    for i in range(n):
        ts = END - (n - 1 - i) * 300
        p = last_premium if (last_premium is not None and i >= n - 3) else premium_pct
        futs.append((ts, gc))
        paxg.append((ts * 1000, gc * (1 + p / 100)))
    return paxg, futs


def test_premium_series_aligns_ms_and_seconds():
    paxg, futs = _pair(5)
    series = gold_ref.premium_series(paxg, futs)
    assert len(series) == 5 and abs(series[0][1] + 0.3) < 1e-9
    assert gold_ref.premium_series(paxg, []) == []


def test_assess_peg_ok_and_depeg():
    ok = gold_ref.assess_peg(gold_ref.premium_series(*_pair()), NOW)
    assert ok["status"] == "OK" and abs(ok["deviation_pct"]) < 1e-6
    bad = gold_ref.assess_peg(gold_ref.premium_series(*_pair(last_premium=0.6)), NOW)
    assert bad["status"] == "DEPEG" and bad["deviation_pct"] > 0.5


def test_assess_peg_unknown_on_short_history_and_none_when_shut():
    short = gold_ref.assess_peg(gold_ref.premium_series(*_pair(n=10)), NOW)
    assert short["status"] == "UNKNOWN" and short["baseline_pct"] is None
    assert gold_ref.assess_peg(gold_ref.premium_series(*_pair()), NOW + timedelta(hours=2)) is None
    assert gold_ref.assess_peg([], NOW) is None


def test_refresh_never_raises_and_snapshot_is_fresh_gated(monkeypatch):
    paxg, futs = _pair(last_premium=0.7)

    async def fake_get(url, params=None):
        return {"chart": {"result": [{"timestamp": [t for t, _ in futs],
                                      "indicators": {"quote": [{"close": [c for _, c in futs]}]}}]}}

    monkeypatch.setattr("src.collectors.macro._get_json", fake_get)
    monkeypatch.setattr(gold_ref, "_now_dhaka", lambda: NOW)
    monkeypatch.setattr(gold_ref, "_cache", {"peg": None, "computed_at": None})
    peg = asyncio.run(gold_ref.refresh_gold_ref(lambda: paxg))
    assert peg["status"] == "DEPEG"
    assert gold_ref.get_peg_snapshot(NOW)["status"] == "DEPEG"
    assert gold_ref.get_peg_snapshot(NOW + timedelta(hours=1)) is None

    def boom():
        raise RuntimeError("x")
    assert asyncio.run(gold_ref.refresh_gold_ref(boom)) is None


def _gold(direction=1, peg=None):
    p = 2000.0
    s = {"price": p, "vwap": p * (1 - 0.01 * direction), "above_vwap": direction > 0,
         "change_1h": 0.6 * direction, "change_24h": 1.5 * direction, "cvd": 10.0 * direction,
         "is_stale": False}
    if peg:
        s["peg"] = peg
    return s


def test_depeg_cuts_gold_bias_and_names_it():
    base = brain.compute_asset_bias(_gold(), "PAXGUSDT")
    cut = brain.compute_asset_bias(_gold(peg={"status": "DEPEG", "deviation_pct": 0.8}), "PAXGUSDT")
    ok = brain.compute_asset_bias(_gold(peg={"status": "OK", "deviation_pct": 0.0}), "PAXGUSDT")
    assert cut["strength"] < base["strength"] and "off its gold peg" in cut["reason"]
    assert ok == base


def test_depeg_alert_only_on_depeg_and_dedups():
    peg = {"status": "DEPEG", "premium_pct": 0.5, "baseline_pct": -0.3, "deviation_pct": 0.8}
    a = add_depeg_alert([], peg, NOW)
    assert len(a) == 1 and a[0]["type"] == "WARNING" and "PAXG off its gold peg" in a[0]["msg"]
    assert add_depeg_alert(a, peg, NOW) == a
    assert add_depeg_alert([], {"status": "OK"}, NOW) == [] and add_depeg_alert([], None, NOW) == []
