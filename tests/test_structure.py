"""Accuracy #3 — higher-timeframe trend + key levels."""
import asyncio
from datetime import datetime, timedelta, timezone

from src.collectors import prices
from src.engine import brain, structure as st

DHAKA = timezone(timedelta(hours=6))
UTC = timezone.utc
H = 3_600_000


def bars_1h(closes, start=datetime(2027, 1, 1, tzinfo=UTC), spread=1.0):
    t0 = int(start.timestamp() * 1000)
    out = []
    prev = closes[0]
    for i, c in enumerate(closes):
        out.append({"open_time": t0 + i * H, "open": prev, "close": c,
                    "high": max(prev, c) + spread, "low": min(prev, c) - spread,
                    "volume": 1.0, "taker_buy_base": 0.5, "closed": True})
        prev = c
    return out


# ── primitives ───────────────────────────────────────────────────────────────
def test_ema_matches_sma_seed_and_needs_period():
    assert st.ema([1, 2, 3], 3) == 2.0
    assert st.ema([1, 2], 3) is None
    assert abs(st.ema([1, 2, 3, 4], 3) - 3.0) < 1e-9          # 4*0.5 + 2*0.5


def test_atr_and_short_series():
    b = bars_1h([100.0] * 20)
    assert st.atr(b, 14) == 2.0                               # high-low = 2 each bar
    assert st.atr(b[:5], 14) is None


def test_aggregate_4h_aligns_to_utc_boundaries():
    b = bars_1h([float(i) for i in range(10)])               # starts 00:00 UTC
    agg = st.aggregate_4h(b)
    assert len(agg) == 3                                       # 4 + 4 + partial 2
    assert agg[0]["open_time"] == b[0]["open_time"]
    assert agg[0]["close"] == 3.0 and agg[1]["close"] == 7.0


# ── trend ────────────────────────────────────────────────────────────────────
def test_uptrend_downtrend_flat():
    up = bars_1h([100 + i * 0.5 for i in range(240)])
    down = bars_1h([300 - i * 0.5 for i in range(240)])
    flat = bars_1h([100.0 + (0.3 if i % 2 else -0.3) for i in range(240)])
    assert st.htf_trend(up, up[-1]["close"])["label"] == "UP"
    assert st.htf_trend(down, down[-1]["close"])["label"] == "DOWN"
    assert st.htf_trend(flat, 100.0)["label"] == "FLAT"


def test_trend_none_without_enough_bars():
    assert st.htf_trend(bars_1h([100.0] * 5), 100.0) is None
    t = st.htf_trend(bars_1h([100 + i for i in range(60)]), 160.0)
    assert t["trend_1h"] is not None and t["trend_4h"] is None   # 15 4h bars < 20


# ── levels ───────────────────────────────────────────────────────────────────
def test_previous_utc_day_high_low():
    closes = [100.0] * 24 + [100.0] * 10
    b = bars_1h(closes, start=datetime(2027, 1, 4, tzinfo=UTC))
    b[5]["high"], b[9]["low"] = 120.0, 80.0                    # inside Jan 4
    b[30]["high"] = 999.0                                      # today — excluded
    now = datetime(2027, 1, 5, 10, 0, tzinfo=UTC)
    lv = st.key_levels(b, [], now, None)
    assert (lv["pdh"], lv["pdl"]) == (120.0, 80.0)


def _bars_5m(start_dhaka, n, price=100.0):
    t0 = int(start_dhaka.timestamp() * 1000)
    return [{"open_time": t0 + i * 300_000, "open": price + i * 0.01, "close": price,
             "high": price + 1 + (5 if i == 3 else 0), "low": price - 1, "volume": 1.0,
             "taker_buy_base": 0.5, "closed": True} for i in range(n)]


def test_asia_range_complete_and_forming():
    b5 = _bars_5m(datetime(2027, 1, 5, 6, 0, tzinfo=DHAKA), 12 * 9)   # 06:00–15:00
    after = st.key_levels([], b5, datetime(2027, 1, 5, 15, 0, tzinfo=DHAKA), None)
    assert after["asia_high"] == 106.0 and after["asia_forming"] is False
    during = st.key_levels([], b5[:24], datetime(2027, 1, 5, 8, 0, tzinfo=DHAKA), None)
    assert during["asia_forming"] is True


def test_session_open_from_window_start():
    b5 = _bars_5m(datetime(2027, 1, 5, 15, 0, tzinfo=DHAKA), 10)
    lv = st.key_levels([], b5, datetime(2027, 1, 5, 15, 40, tzinfo=DHAKA),
                       datetime(2027, 1, 5, 15, 10, tzinfo=DHAKA))
    assert lv["session_open"] == b5[2]["open"]


def test_level_context_phrases():
    lv = {"pdh": 110.0, "pdl": 90.0, "asia_high": 105.0, "asia_low": 95.0,
          "asia_forming": False}
    assert st.level_context(lv, 111.0, 2.0) == ["above PDH", "above Asia high"]
    assert st.level_context(lv, 109.8, 2.0) == ["testing PDH", "above Asia high"]
    assert st.level_context(lv, 100.0, 2.0) == ["inside Asia range"]
    assert st.level_context({**lv, "asia_forming": True}, 100.0, 2.0) == []


# ── bias modifier ────────────────────────────────────────────────────────────
def _snap(**kw):
    base = {"price": 103.0, "vwap": 100.0, "change_1h": 2.0, "change_24h": 6.0,
            "cvd": 10.0, "is_stale": False}
    base.update(kw)
    return base


def test_counter_trend_lean_is_cut_and_named():
    plain = brain.compute_asset_bias(_snap(), "BTCUSDT")
    against = brain.compute_asset_bias(_snap(htf={"label": "DOWN"}), "BTCUSDT")
    assert against["strength"] == round(plain["strength"] * 0.7)
    assert "against the 1h/4h downtrend" in against["reason"]


def test_with_trend_is_named_not_inflated():
    plain = brain.compute_asset_bias(_snap(), "BTCUSDT")
    withs = brain.compute_asset_bias(_snap(htf={"label": "UP"}), "BTCUSDT")
    assert withs["strength"] == plain["strength"]
    assert "with the 1h/4h uptrend" in withs["reason"]


def test_counter_trend_can_drop_to_neutral():
    weak = _snap(price=100.3, change_1h=0.3, change_24h=0.6, cvd=0.0)
    base = brain.compute_asset_bias(weak, "BTCUSDT")
    assert base["bias"] == "BULLISH" and base["strength"] < 29     # 0.7× falls < 20
    cut = brain.compute_asset_bias({**weak, "htf": {"label": "DOWN"}}, "BTCUSDT")
    assert cut["bias"] == "NEUTRAL"


def test_level_phrase_and_stale_note_order():
    r = brain.compute_asset_bias(
        _snap(is_stale=True, levels={"context": ["above PDH"]}), "BTCUSDT")["reason"]
    assert "above PDH" in r and r.endswith("(last known — data stale)")


def test_flat_or_missing_htf_changes_nothing():
    plain = brain.compute_asset_bias(_snap(), "BTCUSDT")
    for htf in (None, {"label": "FLAT"}):
        assert brain.compute_asset_bias(_snap(htf=htf), "BTCUSDT") == plain


# ── collector ────────────────────────────────────────────────────────────────
def test_fetch_htf_walks_hosts_and_never_raises():
    rows = [[0, "1", "2", "0.5", "1.5", "10", 0, 0, 0, "5"]]

    class Resp:
        def __init__(self, ok): self.ok = ok
        def raise_for_status(self):
            if not self.ok: raise RuntimeError("down")
        def json(self): return rows

    class Client:
        def __init__(self): self.calls = 0
        async def get(self, url, params=None):
            self.calls += 1
            assert params["interval"] == "1h"
            return Resp(self.calls > 1)            # first host fails

    col = prices.PriceCollector()
    state = col._assets["BTCUSDT"]
    assert asyncio.run(col._fetch_htf(Client(), "BTCUSDT", state)) is True
    assert state.htf_klines[0]["close"] == 1.5

    class Dead:
        async def get(self, url, params=None):
            raise RuntimeError("x")
    assert asyncio.run(col._fetch_htf(Dead(), "BTCUSDT", state)) is False
    assert state.htf_klines[0]["close"] == 1.5      # previous series kept


def test_snapshot_exposes_htf_and_levels(monkeypatch):
    col = prices.PriceCollector()
    now = datetime(2027, 1, 12, 18, 0, tzinfo=DHAKA)
    monkeypatch.setattr(prices, "_now_dhaka", lambda: now)
    state = col._assets["BTCUSDT"]
    start = now - timedelta(minutes=5 * 300)
    for k in _bars_5m(start, 300):
        state.klines.append(k)
    state.last_message_time = now
    state.htf_klines = bars_1h([100 + i * 0.5 for i in range(240)],
                               start=(now - timedelta(hours=240)).astimezone(UTC))
    snap = col.snapshot("BTCUSDT")
    assert snap["htf"]["label"] in {"UP", "DOWN", "FLAT"}
    assert "pdh" in snap["levels"] and "context" in snap["levels"]
    state.htf_klines = []
    assert col.snapshot("BTCUSDT")["htf"] is None
