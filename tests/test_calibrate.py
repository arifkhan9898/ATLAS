"""Accuracy #2 — walk-forward calibration (suggest-only, refuses on thin data)."""
import random
from datetime import datetime, timedelta

import pytz

from src.engine import brain, calibrate as cal

T0 = datetime(2026, 12, 1, tzinfo=pytz.UTC)


def _rows(n, seed=7, signal="momentum"):
    rng = random.Random(seed)
    out = []
    for i in range(n):
        comps = {k: rng.uniform(-1, 1) for k in cal.SIGNALS}
        comps["multiplier"] = 1.0
        # forward return follows ONE signal; vwap is pure noise
        ret = 0.5 * comps[signal] + rng.gauss(0, 0.1)
        out.append({"asset": "btc", "horizon": 60, "published": True,
                    "ts": (T0 + timedelta(minutes=5 * i)).isoformat(),
                    "components": comps, "ret": ret})
    return out


def test_weight_grid_on_simplex():
    grid = cal.weight_grid(0.25)
    assert len(grid) == 35 and all(abs(sum(w) - 1) < 1e-9 for w in grid)


def test_evaluate_counts_calls_and_respects_band():
    rows = _rows(200)
    loose = cal.evaluate(rows, (0, 1, 0, 0), 10, 0.1)
    tight = cal.evaluate(rows, (0, 1, 0, 0), 60, 0.1)
    assert loose["calls"] > tight["calls"] > 0
    assert loose["hit_rate"] > 0.8               # momentum really drives these returns
    assert cal.evaluate([], (0.25,) * 4, 20, 0.1)["calls"] == 0


def test_refuses_on_thin_data():
    v = cal.walk_forward(_rows(100), 0.1, min_rows=500)
    assert v["status"] == "insufficient" and v["need"] == 500 and "suggested" not in v
    assert "REFUSED" in cal.format_verdict("btc", 60, v)


def test_suggests_the_predictive_weight_out_of_sample():
    rows = _rows(1000)
    v = cal.walk_forward(rows, 0.1, grid=cal.weight_grid(0.25), bands=(20, 30),
                         min_rows=500, min_test_calls=20, min_train_calls=30)
    assert v["status"] == "suggest"
    assert v["suggested"]["weights"]["momentum"] >= 0.75
    assert v["oos_edge_per_row_candidate"] > v["oos_edge_per_row_current"]
    assert "SUGGESTION" in cal.format_verdict("btc", 60, v)


def test_keeps_current_when_current_is_already_best():
    rows = _rows(1000, signal="vwap")
    cur = {"weights": (1.0, 0.0, 0.0, 0.0), "band": 20}
    v = cal.walk_forward(rows, 0.1, grid=cal.weight_grid(0.25), bands=(20,),
                         min_rows=500, min_test_calls=20, min_train_calls=30, current=cur)
    assert v["status"] == "keep_current" and v["suggested"] is None


def test_usable_rows_filters():
    rows = _rows(3)
    rows.append({"asset": "btc", "horizon": 60, "components": None, "ret": 1, "ts": "z"})
    rows.append({**rows[0], "published": False})
    rows.append({**rows[0], "asset": "xau"})
    assert len(cal.usable_rows(rows, "btc", 60)) == 3


def test_brain_exposes_components_with_multiplier():
    snap = {"price": 100.0, "vwap": 99.0, "above_vwap": True, "change_1h": 0.5,
            "change_24h": 1.0, "cvd": 5.0, "is_stale": False,
            "htf": {"label": "DOWN", "score": -0.8}}
    out = brain.compute_asset_bias(snap, "BTCUSDT")
    c = out["components"]
    assert set(c) == {"vwap", "momentum", "trend", "flow", "multiplier"}
    assert c["multiplier"] < 1.0            # counter-trend cut recorded
