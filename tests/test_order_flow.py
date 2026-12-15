"""Accuracy #5 — order-flow magnitude (self-calibrating) + price/CVD divergence."""
from src.engine import brain, structure as st


def bar(i, close, buy_frac=0.5, vol=10.0, high=None, low=None):
    return {"open_time": i * 300_000, "open": close, "close": close,
            "high": close + 0.5 if high is None else high,
            "low": close - 0.5 if low is None else low,
            "volume": vol, "taker_buy_base": vol * buy_frac, "closed": True}


# ── imbalance + percentile ───────────────────────────────────────────────────
def test_imbalance_series_is_scale_free():
    small = [bar(i, 100, buy_frac=0.75, vol=0.01) for i in range(12)]
    large = [bar(i, 100, buy_frac=0.75, vol=1000.0) for i in range(12)]
    a, b = st.imbalance_series(small, 12), st.imbalance_series(large, 12)
    assert len(a) == len(b) == 1
    assert abs(a[0] - 0.5) < 1e-9 and abs(b[0] - 0.5) < 1e-9


def test_imbalance_rolls_and_handles_zero_volume():
    bars = [bar(i, 100, buy_frac=1.0) for i in range(12)] + [bar(12, 100, buy_frac=0.0)]
    s = st.imbalance_series(bars, 12)
    assert s[0] == 1.0 and abs(s[1] - (10 / 12)) < 1e-9
    assert st.imbalance_series([bar(0, 1, vol=0.0)], 1) == [0.0]


def test_percentile_rank():
    assert st.percentile_rank(5, [1, 2, 3, 4]) == 1.0
    assert st.percentile_rank(0, [1, 2]) == 0.0
    assert st.percentile_rank(2, [1, 2, 3]) == 0.5
    assert st.percentile_rank(1, []) == 0.0


def test_order_flow_needs_history_then_signs_magnitude():
    assert st.order_flow([bar(i, 100) for i in range(20)]) is None
    calm = [bar(i, 100, buy_frac=0.52 if i % 2 else 0.48) for i in range(60)]
    surge = calm + [bar(60 + i, 100, buy_frac=0.9) for i in range(12)]
    f = st.order_flow(surge)
    assert f["imbalance"] > 0.7 and f["percentile"] >= 90 and f["signal"] > 0.9
    dump = calm + [bar(60 + i, 100, buy_frac=0.1) for i in range(12)]
    assert st.order_flow(dump)["signal"] < -0.9


# ── divergence ───────────────────────────────────────────────────────────────
def test_bearish_divergence_higher_high_on_weaker_buying():
    prior = [bar(i, 100 + i * 0.1, buy_frac=0.8) for i in range(12)]          # strong buys
    recent = [bar(12 + i, 101.5 + i * 0.05, buy_frac=0.2) for i in range(12)]  # HH, selling
    assert st.cvd_divergence(prior + recent, 12, 0.05) == "BEARISH"


def test_bullish_divergence_lower_low_on_weaker_selling():
    prior = [bar(i, 100 - i * 0.1, buy_frac=0.2) for i in range(12)]
    recent = [bar(12 + i, 98.5 - i * 0.05, buy_frac=0.8) for i in range(12)]
    assert st.cvd_divergence(prior + recent, 12, 0.05) == "BULLISH"


def test_no_divergence_when_flow_confirms_or_chop():
    trend = [bar(i, 100 + i * 0.1, buy_frac=0.7) for i in range(24)]
    assert st.cvd_divergence(trend, 12, 0.05) is None
    assert st.cvd_divergence(trend[:10], 12, 0.05) is None


# ── bias integration ─────────────────────────────────────────────────────────
def _snap(**kw):
    base = {"price": 103.0, "vwap": 100.0, "change_1h": 2.0, "change_24h": 6.0,
            "cvd": 10.0, "is_stale": False}
    base.update(kw)
    return base


def test_flow_magnitude_replaces_sign_vote():
    sign_only = brain.compute_asset_bias(_snap(), "BTCUSDT")["strength"]
    weak = brain.compute_asset_bias(_snap(flow={"signal": 0.2}), "BTCUSDT")["strength"]
    strong = brain.compute_asset_bias(_snap(flow={"signal": 1.0}), "BTCUSDT")["strength"]
    assert strong == sign_only and weak < strong
    opposed = brain.compute_asset_bias(_snap(flow={"signal": -0.9}), "BTCUSDT")
    assert opposed["strength"] < weak      # an opposing flow vote subtracts


def test_opposing_divergence_cuts_strength():
    base = brain.compute_asset_bias(_snap(flow={"signal": 1.0}), "BTCUSDT")
    div = brain.compute_asset_bias(
        _snap(flow={"signal": 1.0, "divergence": "BEARISH"}), "BTCUSDT")
    assert div["strength"] == round(base["strength"] * 0.8)
    assert "bearish CVD divergence" in div["reason"]


def test_agreeing_divergence_named_not_inflated():
    base = brain.compute_asset_bias(_snap(flow={"signal": 1.0}), "BTCUSDT")
    div = brain.compute_asset_bias(
        _snap(flow={"signal": 1.0, "divergence": "BULLISH"}), "BTCUSDT")
    assert div["strength"] == base["strength"] and "bullish CVD divergence" in div["reason"]


def test_missing_flow_keeps_legacy_sign_rule():
    assert brain.compute_asset_bias(_snap(flow=None), "BTCUSDT") == \
        brain.compute_asset_bias(_snap(), "BTCUSDT")
