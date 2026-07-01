"""Session 2 tests — price collector Layer A (pure, no network).

Covers the CVD sign rule (the §2 non-negotiable), ATR over a hand-computed candle
set, ATR percentile ranking at the extremes and middle, volume-weighted VWAP, the
percent-change divide-by-zero guard, sparkline shape/order, and the exponential
retry-delay clamp. Layer B (the async PriceCollector) is network code, verified in
the live demo, not here.
"""
import asyncio

import pytest

from config import settings
from src.collectors import prices


# ── Helpers ──────────────────────────────────────────────────────────────────
def kline(high, low, close, open_=None, volume=0.0, open_time=0, taker_buy_base=None):
    """Build a normalised kline dict (open defaults to close when unspecified)."""
    return {
        "open_time": open_time,
        "open": close if open_ is None else open_,
        "high": high,
        "low": low,
        "close": close,
        "volume": volume,
        "taker_buy_base": taker_buy_base,
        "closed": True,
    }


# ── compute_cvd_delta — THE RULE (CLAUDE.md §2) ──────────────────────────────
def test_buyer_maker_true_is_negative_delta():
    # is_buyer_maker=True → SELLER was the aggressor → NEGATIVE delta. Never invert.
    assert prices.compute_cvd_delta(5.0, True) == -5.0


def test_buyer_maker_false_is_positive_delta():
    # is_buyer_maker=False → BUYER was the aggressor → POSITIVE delta.
    assert prices.compute_cvd_delta(5.0, False) == 5.0


def test_cvd_running_sum_direction():
    # Two aggressive buys then one aggressive sell → net positive, smaller.
    total = 0.0
    total += prices.compute_cvd_delta(3.0, False)  # +3
    total += prices.compute_cvd_delta(2.0, False)  # +2
    total += prices.compute_cvd_delta(4.0, True)   # -4
    assert total == pytest.approx(1.0)


def test_cvd_delta_preserves_quantity_magnitude():
    assert prices.compute_cvd_delta(0.12345, True) == pytest.approx(-0.12345)
    assert prices.compute_cvd_delta(0.12345, False) == pytest.approx(0.12345)


# ── compute_atr — hand-computed True Range set ───────────────────────────────
# Candles (high, low, close):
#   k0: close=10                      (no TR — first candle, used as prev_close)
#   k1: 12/10/11  prev_close=10 → TR=max(2, |12-10|=2, |10-10|=0)=2
#   k2: 13/11/12  prev_close=11 → TR=max(2, |13-11|=2, |11-11|=0)=2
#   k3: 15/11/14  prev_close=12 → TR=max(4, |15-12|=3, |11-12|=1)=4
_ATR_CANDLES = [
    kline(10, 9, 10),
    kline(12, 10, 11),
    kline(13, 11, 12),
    kline(15, 11, 14),
]


def test_atr_period_3_is_mean_of_all_three_trs():
    # last 3 TRs = [2, 2, 4] → mean 8/3
    assert prices.compute_atr(_ATR_CANDLES, 3) == pytest.approx(8 / 3)


def test_atr_period_2_uses_only_last_two_trs():
    # last 2 TRs = [2, 4] → mean 3.0
    assert prices.compute_atr(_ATR_CANDLES, 2) == pytest.approx(3.0)


def test_atr_period_larger_than_available_averages_what_exists():
    # Only 3 TRs available; period 10 → averages all three = 8/3.
    assert prices.compute_atr(_ATR_CANDLES, 10) == pytest.approx(8 / 3)


def test_atr_with_fewer_than_two_candles_is_zero():
    assert prices.compute_atr([], 14) == 0.0
    assert prices.compute_atr([kline(10, 9, 10)], 14) == 0.0


def test_atr_rejects_nonpositive_period():
    with pytest.raises(ValueError):
        prices.compute_atr(_ATR_CANDLES, 0)


# ── compute_atr_percentile — extremes and middle ─────────────────────────────
_ATR_SERIES = [1.0, 2.0, 3.0, 4.0, 5.0]


def test_atr_percentile_above_whole_series_is_100():
    assert prices.compute_atr_percentile(10.0, _ATR_SERIES) == pytest.approx(100.0)


def test_atr_percentile_below_whole_series_is_0():
    assert prices.compute_atr_percentile(0.0, _ATR_SERIES) == pytest.approx(0.0)


def test_atr_percentile_median_is_about_50():
    # value 3 in [1,2,3,4,5]: below=2, equal=1 → (2 + 0.5)/5 * 100 = 50
    assert prices.compute_atr_percentile(3.0, _ATR_SERIES) == pytest.approx(50.0)


def test_atr_percentile_empty_series_is_zero():
    assert prices.compute_atr_percentile(3.0, []) == 0.0


def test_atr_percentile_top_of_its_own_series_is_near_100():
    # The current value IS the max within the series (appears once): ~100, not <80.
    series = [1.0, 2.0, 3.0, 4.0, 5.0]
    assert prices.compute_atr_percentile(5.0, series) >= 80.0


# ── compute_vwap — verify volume weighting ───────────────────────────────────
def test_vwap_is_volume_weighted_not_simple_mean():
    # typical(k1)=10 vol=1 ; typical(k2)=20 vol=3 → (10*1 + 20*3)/4 = 70/4 = 17.5
    # (a simple mean would be 15.0, so this proves the weighting).
    candles = [
        kline(10, 10, 10, volume=1.0),
        kline(20, 20, 20, volume=3.0),
    ]
    assert prices.compute_vwap(candles) == pytest.approx(17.5)


def test_vwap_uses_typical_price_hlc_over_3():
    # typical = (12 + 6 + 9)/3 = 9 ; single candle vol=2 → vwap = 9.0
    assert prices.compute_vwap([kline(12, 6, 9, volume=2.0)]) == pytest.approx(9.0)


def test_vwap_zero_volume_guarded():
    assert prices.compute_vwap([kline(10, 10, 10, volume=0.0)]) == 0.0


def test_vwap_empty_is_zero():
    assert prices.compute_vwap([]) == 0.0


# ── compute_change_pct — positive, negative, divide-by-zero ───────────────────
def test_change_pct_positive():
    assert prices.compute_change_pct(110.0, 100.0) == pytest.approx(10.0)


def test_change_pct_negative():
    assert prices.compute_change_pct(90.0, 100.0) == pytest.approx(-10.0)


def test_change_pct_divide_by_zero_guarded():
    assert prices.compute_change_pct(123.0, 0.0) == 0.0


# ── build_sparkline — exact length, oldest→newest ────────────────────────────
def test_sparkline_returns_exactly_n_oldest_to_newest():
    candles = [kline(c, c, float(c)) for c in range(1, 16)]  # closes 1..15
    spark = prices.build_sparkline(candles, settings.SPARK_POINTS)
    assert len(spark) == settings.SPARK_POINTS
    assert spark == [6.0, 7.0, 8.0, 9.0, 10.0, 11.0, 12.0, 13.0, 14.0, 15.0]


def test_sparkline_fewer_than_n_returns_all_in_order():
    candles = [kline(1, 1, 1.0), kline(2, 2, 2.0), kline(3, 3, 3.0)]
    assert prices.build_sparkline(candles, 10) == [1.0, 2.0, 3.0]


def test_sparkline_default_points_matches_dashboard_mock():
    assert settings.SPARK_POINTS == 10


# ── retry_delay — exponential growth, clamped at the cap ──────────────────────
def test_retry_delay_grows_exponentially():
    base, cap = settings.WS_BACKOFF_BASE, settings.WS_BACKOFF_MAX
    assert prices.retry_delay(0, base, cap) == pytest.approx(1.0)
    assert prices.retry_delay(1, base, cap) == pytest.approx(2.0)
    assert prices.retry_delay(2, base, cap) == pytest.approx(4.0)
    assert prices.retry_delay(3, base, cap) == pytest.approx(8.0)


def test_retry_delay_clamps_at_cap():
    base, cap = settings.WS_BACKOFF_BASE, settings.WS_BACKOFF_MAX
    # 2**6 = 64 > 60 → clamped; far-future attempts stay clamped.
    assert prices.retry_delay(6, base, cap) == pytest.approx(cap)
    assert prices.retry_delay(20, base, cap) == pytest.approx(cap)


def test_retry_delay_is_monotonic_nondecreasing():
    base, cap = settings.WS_BACKOFF_BASE, settings.WS_BACKOFF_MAX
    delays = [prices.retry_delay(a, base, cap) for a in range(10)]
    assert delays == sorted(delays)
    assert delays[-1] == pytest.approx(cap)


# ── _rolling_atr_series — feeds the percentile a real distribution ───────────
def test_rolling_atr_series_window_count():
    # With N candles and period P, expect N - P windows (each needs P+1 candles).
    candles = [kline(c + 1, c, float(c)) for c in range(1, 21)]  # 20 candles
    series = prices._rolling_atr_series(candles, 14)
    assert len(series) == 20 - 14
    assert all(v >= 0 for v in series)


# ── T6: per-symbol seed/window size ──────────────────────────────────────────
def test_seed_limit_defaults_and_gold_override():
    # Absent / unknown symbol → the default; gold carries its longer override.
    assert prices._seed_limit(settings.BTC_SYMBOL) == settings.KLINE_SEED_LIMIT
    assert prices._seed_limit("UNKNOWN") == settings.KLINE_SEED_LIMIT
    assert (
        prices._seed_limit(settings.XAU_SYMBOL)
        == settings.KLINE_SEED_LIMIT_BY_SYMBOL[settings.XAU_SYMBOL]
    )
    # Gold's window must be strictly longer than BTC's (the whole point of T6).
    assert prices._seed_limit(settings.XAU_SYMBOL) > prices._seed_limit(settings.BTC_SYMBOL)


def test_collector_uses_per_symbol_deque_maxlen():
    # Construction is sync/offline — the rolling deques are sized per symbol.
    c = prices.PriceCollector()
    assert c._assets[settings.BTC_SYMBOL].klines.maxlen == settings.KLINE_SEED_LIMIT
    assert (
        c._assets[settings.XAU_SYMBOL].klines.maxlen
        == settings.KLINE_SEED_LIMIT_BY_SYMBOL[settings.XAU_SYMBOL]
    )


# ── REST host fallback (the seed-failure fix) ────────────────────────────────
# api.binance.com is geo-/network-restricted in some regions while the public
# data-api.binance.vision mirror is not, so the seed walks BINANCE_REST_KLINES_URLS
# in order. These exercise _seed_symbol with a fake async client (no network).
class _FakeResp:
    def __init__(self, rows, status=200):
        self._rows = rows
        self.status_code = status

    def raise_for_status(self):
        if self.status_code != 200:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self._rows


class _FakeClient:
    """Async httpx-client stub: per-host-substring behavior (Exception → raise)."""

    def __init__(self, behavior: dict):
        self._behavior = behavior  # host substring → rows list OR an Exception
        self.calls: list[str] = []

    async def get(self, url, params=None):
        self.calls.append(url)
        for host_sub, val in self._behavior.items():
            if host_sub in url:
                if isinstance(val, Exception):
                    raise val
                return _FakeResp(val)
        raise AssertionError(f"unexpected url in test: {url}")


# One well-formed REST kline row — the real Binance 12-field shape:
# [open_time, open, high, low, close, volume, close_time, quote_vol, num_trades,
#  taker_buy_base (idx 9 → CVD), taker_buy_quote, ignore].
_REST_ROW = [0, "100.0", "102.0", "99.0", "101.0", "12.5", 0, "1250.0", 100, "7.5", "750.0", "0"]


def test_rest_klines_urls_mirror_is_primary():
    # The non-geo-restricted public mirror must be tried FIRST (the whole fix).
    assert settings.BINANCE_REST_KLINES_URLS[0].startswith("https://data-api.binance.vision")
    assert any("api.binance.com" in u for u in settings.BINANCE_REST_KLINES_URLS)
    # Back-compat alias still resolves to the primary host.
    assert settings.BINANCE_REST_KLINES == settings.BINANCE_REST_KLINES_URLS[0]


def test_rest_host_label_returns_netloc():
    assert prices._rest_host_label("https://data-api.binance.vision/api/v3/klines") == \
        "data-api.binance.vision"
    assert prices._rest_host_label("https://api.binance.com/api/v3/klines") == "api.binance.com"
    # No netloc → falls back to the whole string (never raises).
    assert prices._rest_host_label("not-a-url") == "not-a-url"


def test_seed_symbol_falls_back_to_second_host_on_first_failure():
    # First host times out (empty-str exception, as httpx does); second serves rows.
    c = prices.PriceCollector(symbols=[settings.BTC_SYMBOL])
    state = c._assets[settings.BTC_SYMBOL]
    client = _FakeClient({
        "binance.vision": TimeoutError(""),     # primary mirror "down"
        "binance.com": [_REST_ROW],             # fallback serves one kline
    })
    asyncio.run(c._seed_symbol(client, settings.BTC_SYMBOL, state))
    assert len(client.calls) == 2               # tried primary, then fallback
    assert len(state.klines) == 1               # seeded from the fallback host
    assert state.last_price == 101.0            # last close primed
    assert state.last_message_time is not None  # seed proves liveness


def test_seed_symbol_uses_first_host_and_skips_rest_on_success():
    c = prices.PriceCollector(symbols=[settings.BTC_SYMBOL])
    state = c._assets[settings.BTC_SYMBOL]
    client = _FakeClient({"binance.vision": [_REST_ROW], "binance.com": [_REST_ROW]})
    asyncio.run(c._seed_symbol(client, settings.BTC_SYMBOL, state))
    assert len(client.calls) == 1               # primary succeeded → no fallback call
    assert len(state.klines) == 1


def test_seed_symbol_raises_when_every_host_fails():
    # All hosts down → the last exception surfaces to the caller (which logs + degrades).
    c = prices.PriceCollector(symbols=[settings.BTC_SYMBOL])
    state = c._assets[settings.BTC_SYMBOL]
    client = _FakeClient({"binance.vision": TimeoutError(""), "binance.com": TimeoutError("boom")})
    with pytest.raises(TimeoutError):
        asyncio.run(c._seed_symbol(client, settings.BTC_SYMBOL, state))
    assert len(client.calls) == len(settings.BINANCE_REST_KLINES_URLS)  # every host tried
    assert len(state.klines) == 0               # window left empty → repair loop will retry


# ── compute_kline_cvd — taker-buy-volume CVD (Option C, §2 sign convention) ───
def test_compute_kline_cvd_sign_and_sum():
    # taker_buy > half volume → net aggressive BUYING → positive; the reverse → negative.
    buy_heavy = kline(1, 1, 1, volume=10.0, taker_buy_base=8.0)    # 2*8-10 = +6
    sell_heavy = kline(1, 1, 1, volume=10.0, taker_buy_base=2.0)   # 2*2-10 = -6
    balanced = kline(1, 1, 1, volume=10.0, taker_buy_base=5.0)     # 2*5-10 =  0
    assert prices.compute_kline_cvd([buy_heavy]) == pytest.approx(6.0)
    assert prices.compute_kline_cvd([sell_heavy]) == pytest.approx(-6.0)
    assert prices.compute_kline_cvd([balanced]) == pytest.approx(0.0)
    assert prices.compute_kline_cvd([buy_heavy, sell_heavy, balanced]) == pytest.approx(0.0)


def test_compute_kline_cvd_skips_missing_taker_buy():
    # A malformed candle (no taker_buy_base) contributes 0 and never crashes.
    good = kline(1, 1, 1, volume=10.0, taker_buy_base=7.0)         # +4
    bad = kline(1, 1, 1, volume=10.0)                              # taker_buy_base=None
    assert prices.compute_kline_cvd([good, bad]) == pytest.approx(4.0)
    assert prices.compute_kline_cvd([]) == 0.0


def test_snapshot_cvd_is_kline_derived_and_session_anchored(monkeypatch):
    # snapshot() sums taker-buy CVD over ONLY the candles since the current §7 window
    # opened — session-anchored, and a pure function of the klines.
    from collections import deque
    from datetime import datetime

    from src.engine.session import current_window_open

    now = datetime(2026, 6, 24, 18, 0)                 # naive → Dhaka; London Core (17:30)
    monkeypatch.setattr(prices, "_now_dhaka", lambda: now)
    win_open_ms = int(current_window_open(now).timestamp() * 1000)

    c = prices.PriceCollector(symbols=[settings.BTC_SYMBOL])
    st = c._assets[settings.BTC_SYMBOL]
    st.klines = deque([
        kline(1, 1, 1, volume=10.0, taker_buy_base=9.0, open_time=win_open_ms - 5 * 60_000),  # +8 EXCLUDED (prev window)
        kline(1, 1, 1, volume=10.0, taker_buy_base=8.0, open_time=win_open_ms),               # +6 included (boundary candle)
        kline(1, 1, 1, volume=10.0, taker_buy_base=1.0, open_time=win_open_ms + 5 * 60_000),  # -8 included
    ], maxlen=288)
    st.last_price = 1.0

    # Only the two in-window candles count: +6 + (-8) = -2 (the pre-window +8 excluded).
    assert c.snapshot(settings.BTC_SYMBOL)["cvd"] == pytest.approx(-2.0)


def test_snapshot_cvd_is_gap_proof_pure_function_of_klines(monkeypatch):
    # CVD depends ONLY on the held klines (no stream/accumulator), so re-seeding the
    # same window of candles on reconnect reconstructs the identical CVD — trades
    # missed during a WS outage are recovered from the re-seeded candles (#6 gone).
    from collections import deque
    from datetime import datetime

    from src.engine.session import current_window_open

    now = datetime(2026, 6, 24, 18, 0)
    monkeypatch.setattr(prices, "_now_dhaka", lambda: now)
    win_open_ms = int(current_window_open(now).timestamp() * 1000)
    bars = [
        kline(1, 1, 1, volume=10.0, taker_buy_base=7.0, open_time=win_open_ms),                # +4
        kline(1, 1, 1, volume=10.0, taker_buy_base=6.0, open_time=win_open_ms + 5 * 60_000),   # +2
    ]
    c = prices.PriceCollector(symbols=[settings.BTC_SYMBOL])
    st = c._assets[settings.BTC_SYMBOL]
    st.klines = deque(bars, maxlen=288)
    st.last_price = 1.0
    first = c.snapshot(settings.BTC_SYMBOL)["cvd"]

    st.klines = deque(list(bars), maxlen=288)          # simulate a reconnect re-seed
    assert c.snapshot(settings.BTC_SYMBOL)["cvd"] == pytest.approx(first) == pytest.approx(6.0)


def test_snapshot_cvd_anchor_off_sums_whole_window(monkeypatch):
    from collections import deque
    from datetime import datetime

    monkeypatch.setattr(prices, "CVD_SESSION_ANCHOR", False)
    monkeypatch.setattr(prices, "_now_dhaka", lambda: datetime(2026, 6, 24, 18, 0))
    c = prices.PriceCollector(symbols=[settings.BTC_SYMBOL])
    st = c._assets[settings.BTC_SYMBOL]
    st.klines = deque([
        kline(1, 1, 1, volume=10.0, taker_buy_base=8.0, open_time=1),   # +6 (old candle)
        kline(1, 1, 1, volume=10.0, taker_buy_base=7.0, open_time=2),   # +4
    ], maxlen=288)
    st.last_price = 1.0
    # Anchor off → the WHOLE held window counts, regardless of session boundary.
    assert c.snapshot(settings.BTC_SYMBOL)["cvd"] == pytest.approx(10.0)


# ── change_24h uses a fixed 24h offset (fix: gold's 48h deque ≠ 48h change) ───
def test_change_24h_uses_fixed_24h_offset_not_deque_floor():
    from collections import deque

    c = prices.PriceCollector(symbols=[settings.XAU_SYMBOL])
    st = c._assets[settings.XAU_SYMBOL]
    # 300 bars (> _BARS_PER_DAY=288) with distinct opens so the reference is identifiable.
    bars = [kline(high=100 + i, low=100 + i, close=100 + i, open_=100 + i, open_time=i)
            for i in range(300)]
    st.klines = deque(bars, maxlen=576)   # gold's 48h window
    st.last_price = 500.0                  # 'current'

    snap = c.snapshot(settings.XAU_SYMBOL)
    ref_fixed = bars[-(prices._BARS_PER_DAY + 1)]["open"]   # the bar ~24h ago
    assert snap["change_24h"] == pytest.approx(prices.compute_change_pct(500.0, ref_fixed))
    # It must NOT anchor to the oldest held bar (that was the 48h bug for gold).
    assert snap["change_24h"] != pytest.approx(prices.compute_change_pct(500.0, bars[0]["open"]))


def test_change_24h_falls_back_to_oldest_when_under_a_day():
    from collections import deque

    c = prices.PriceCollector(symbols=[settings.BTC_SYMBOL])
    st = c._assets[settings.BTC_SYMBOL]
    bars = [kline(high=100 + i, low=100 + i, close=100 + i, open_=100 + i, open_time=i)
            for i in range(50)]   # < 288 → oldest-candle fallback (BTC behaviour intact)
    st.klines = deque(bars, maxlen=288)
    st.last_price = 200.0
    snap = c.snapshot(settings.BTC_SYMBOL)
    assert snap["change_24h"] == pytest.approx(prices.compute_change_pct(200.0, bars[0]["open"]))
