"""ATLAS — higher-timeframe structure: 1h/4h trend + key levels (pure, accuracy #3).

The Session-3 bias reads only 5m candles (VWAP, 1h/24h change, CVD). It cannot see
whether a 5m lean is WITH or AGAINST the bigger trend, or where price sits relative
to the levels discretionary traders watch. This module computes both from a 1h
candle series (4h bars aggregated from it) plus the 5m window. Everything is PURE.

  • trend_1h  — price vs EMA50(1h), in 1h-ATR units, clamped to [-1, +1]
  • trend_4h  — price vs EMA20(4h), same scale
  • score     — mean of the available trends; label UP / DOWN / FLAT
  • levels    — previous UTC-day high/low (PDH/PDL), Asia range (06:00–13:00 Dhaka,
                ``asia_forming`` while still open), current session-window open
  • context   — short phrases: "above PDH", "inside Asia range", "testing PDL" …
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytz

from config.settings import (
    FLOW_DIVERGENCE_BARS,
    FLOW_DIVERGENCE_MIN_FRACTION,
    FLOW_MIN_BARS,
    FLOW_WINDOW_BARS,
    ASIA_RANGE_END_HOUR,
    ASIA_RANGE_START_HOUR,
    DHAKA_TZ,
    HTF_ATR_PERIOD,
    HTF_EMA_PERIOD_1H,
    HTF_EMA_PERIOD_4H,
    HTF_LEVEL_NEAR_ATR,
    HTF_TREND_FLAT,
    HTF_TREND_FULL_ATR,
)

_H_MS = 3_600_000
_4H_MS = 4 * _H_MS


def _clamp(x: float, lo: float = -1.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


# ── primitives ───────────────────────────────────────────────────────────────
def ema(values: list[float], period: int) -> float | None:
    """Last value of an EMA (seeded with the SMA of the first ``period``); None if short."""
    if period <= 0 or len(values) < period:
        return None
    k = 2.0 / (period + 1)
    value = sum(values[:period]) / period
    for v in values[period:]:
        value = v * k + value * (1 - k)
    return value


def atr(bars: list[dict], period: int) -> float | None:
    """Simple-mean true range over the last ``period`` bars; None if too few."""
    if len(bars) < period + 1:
        return None
    trs = []
    for prev, cur in zip(bars[-period - 1:-1], bars[-period:]):
        trs.append(max(cur["high"] - cur["low"],
                       abs(cur["high"] - prev["close"]),
                       abs(cur["low"] - prev["close"])))
    return sum(trs) / period


def aggregate_4h(bars_1h: list[dict]) -> list[dict]:
    """Group 1h bars into 4h bars on UTC 4h boundaries (a partial last group included)."""
    groups: dict[int, list[dict]] = {}
    for b in bars_1h:
        groups.setdefault(b["open_time"] - b["open_time"] % _4H_MS, []).append(b)
    out = []
    for start in sorted(groups):
        g = groups[start]
        out.append({"open_time": start, "open": g[0]["open"], "close": g[-1]["close"],
                    "high": max(x["high"] for x in g), "low": min(x["low"] for x in g)})
    return out


def trend_score(closes: list[float], price: float, period: int, atr_value: float | None) -> float | None:
    """(price − EMA) in ATR units / HTF_TREND_FULL_ATR, clamped; None without data."""
    e = ema(closes, period)
    if e is None or not atr_value or atr_value <= 0:
        return None
    return _clamp((price - e) / (atr_value * HTF_TREND_FULL_ATR))


# ── trend ────────────────────────────────────────────────────────────────────
def htf_trend(bars_1h: list[dict], price: float) -> dict | None:
    """1h + 4h trend for ``price``. None when the 1h series can't form an ATR."""
    atr_1h = atr(bars_1h, HTF_ATR_PERIOD)
    if atr_1h is None or price <= 0:
        return None
    t1 = trend_score([b["close"] for b in bars_1h], price, HTF_EMA_PERIOD_1H, atr_1h)
    t4 = trend_score([b["close"] for b in aggregate_4h(bars_1h)], price, HTF_EMA_PERIOD_4H, atr_1h)
    available = [t for t in (t1, t4) if t is not None]
    if not available:
        return None
    score = sum(available) / len(available)
    label = "FLAT" if abs(score) < HTF_TREND_FLAT else ("UP" if score > 0 else "DOWN")
    return {
        "trend_1h": None if t1 is None else round(t1, 3),
        "trend_4h": None if t4 is None else round(t4, 3),
        "score": round(score, 3),
        "label": label,
        "atr_1h": atr_1h,
    }


# ── levels ───────────────────────────────────────────────────────────────────
def _range(bars: list[dict], start_ms: int, end_ms: int) -> tuple[float, float] | None:
    inside = [b for b in bars if start_ms <= b["open_time"] < end_ms]
    if not inside:
        return None
    return max(b["high"] for b in inside), min(b["low"] for b in inside)


def key_levels(bars_1h: list[dict], bars_5m: list[dict], now: datetime,
               session_open_at: datetime | None) -> dict:
    """PDH/PDL (previous UTC day, from 1h), Asia range + session open (from 5m)."""
    utc_now = now.astimezone(timezone.utc)
    day_start = utc_now.replace(hour=0, minute=0, second=0, microsecond=0)
    prev = _range(bars_1h, int((day_start - timedelta(days=1)).timestamp() * 1000),
                  int(day_start.timestamp() * 1000))

    dhaka = pytz.timezone(DHAKA_TZ)
    local = now.astimezone(dhaka)
    asia_day = local if local.hour >= ASIA_RANGE_START_HOUR else local - timedelta(days=1)
    a_start = asia_day.replace(hour=ASIA_RANGE_START_HOUR, minute=0, second=0, microsecond=0)
    a_end = asia_day.replace(hour=ASIA_RANGE_END_HOUR, minute=0, second=0, microsecond=0)
    asia = _range(bars_5m, int(a_start.timestamp() * 1000), int(a_end.timestamp() * 1000))

    session_open = None
    if session_open_at is not None:
        start_ms = int(session_open_at.timestamp() * 1000)
        first = next((b for b in bars_5m if b["open_time"] >= start_ms), None)
        session_open = first["open"] if first else None

    return {
        "pdh": prev[0] if prev else None,
        "pdl": prev[1] if prev else None,
        "asia_high": asia[0] if asia else None,
        "asia_low": asia[1] if asia else None,
        "asia_forming": bool(asia) and local < a_end,
        "session_open": session_open,
    }


def level_context(levels: dict, price: float, atr_1h: float | None) -> list[str]:
    """Where price sits vs the levels — most decision-relevant phrase first."""
    out: list[str] = []
    near = (atr_1h or 0) * HTF_LEVEL_NEAR_ATR
    pdh, pdl = levels.get("pdh"), levels.get("pdl")
    if pdh is not None and pdl is not None:
        if price > pdh:
            out.append("above PDH")
        elif price < pdl:
            out.append("below PDL")
        elif near and pdh - price <= near:
            out.append("testing PDH")
        elif near and price - pdl <= near:
            out.append("testing PDL")
    ah, al = levels.get("asia_high"), levels.get("asia_low")
    if ah is not None and al is not None and not levels.get("asia_forming"):
        if price > ah:
            out.append("above Asia high")
        elif price < al:
            out.append("below Asia low")
        else:
            out.append("inside Asia range")
    return out


def build_structure(bars_1h: list[dict], bars_5m: list[dict], price: float,
                    now: datetime, session_open_at: datetime | None) -> dict:
    """The snapshot's ``htf`` + ``levels`` block (both None-safe)."""
    trend = htf_trend(bars_1h, price) if bars_1h else None
    levels = key_levels(bars_1h, bars_5m, now, session_open_at)
    context = level_context(levels, price, trend["atr_1h"] if trend else None)
    if trend:
        trend = {k: v for k, v in trend.items() if k != "atr_1h"}
    return {"htf": trend, "levels": {**levels, "context": context}}


# ═════════════════════════════════════════════════════════════════════════════
# Order flow (accuracy #5) — magnitude + price/CVD divergence from 5m candles
# ═════════════════════════════════════════════════════════════════════════════
def _delta(bar: dict) -> float:
    """Per-candle signed volume: 2·taker_buy − volume (buyer-taker = +, CLAUDE.md §2)."""
    return 2.0 * float(bar.get("taker_buy_base") or 0.0) - float(bar.get("volume") or 0.0)


def imbalance_series(bars: list[dict], window: int) -> list[float]:
    """Rolling Σdelta / Σvolume over ``window`` bars (one value per window end). Pure."""
    out: list[float] = []
    d_sum = v_sum = 0.0
    for i, b in enumerate(bars):
        d_sum += _delta(b)
        v_sum += float(b.get("volume") or 0.0)
        if i >= window:
            old = bars[i - window]
            d_sum -= _delta(old)
            v_sum -= float(old.get("volume") or 0.0)
        if i >= window - 1:
            out.append(d_sum / v_sum if v_sum > 0 else 0.0)
    return out


def percentile_rank(value: float, series: list[float]) -> float:
    """Share of ``series`` strictly below ``value`` + half the ties, in [0, 1]."""
    if not series:
        return 0.0
    below = sum(1 for x in series if x < value)
    ties = sum(1 for x in series if x == value)
    return (below + 0.5 * ties) / len(series)


def cvd_divergence(bars: list[dict], n: int, min_fraction: float) -> str | None:
    """BEARISH when the last ``n`` bars make a higher price high but a lower CVD high
    than the ``n`` before; BULLISH for a lower price low with a higher CVD low. Pure.

    CVD here is the running Σdelta across the 2n bars. The CVD gap must be at least
    ``min_fraction`` of the recent window's volume, so chop can't flip the flag.
    """
    if len(bars) < 2 * n:
        return None
    seg = bars[-2 * n:]
    cvd, run = [], 0.0
    for b in seg:
        run += _delta(b)
        cvd.append(run)
    prior, recent = slice(0, n), slice(n, 2 * n)
    vol = sum(float(b.get("volume") or 0.0) for b in seg[recent])
    if vol <= 0:
        return None
    gap_min = min_fraction * vol
    p_hi_prior = max(b["high"] for b in seg[prior])
    p_hi_recent = max(b["high"] for b in seg[recent])
    p_lo_prior = min(b["low"] for b in seg[prior])
    p_lo_recent = min(b["low"] for b in seg[recent])
    c_hi_prior, c_hi_recent = max(cvd[prior]), max(cvd[recent])
    c_lo_prior, c_lo_recent = min(cvd[prior]), min(cvd[recent])
    if p_hi_recent > p_hi_prior and c_hi_prior - c_hi_recent >= gap_min:
        return "BEARISH"
    if p_lo_recent < p_lo_prior and c_lo_recent - c_lo_prior >= gap_min:
        return "BULLISH"
    return None


def order_flow(bars: list[dict]) -> dict | None:
    """The snapshot's ``flow`` block, or None with too little history.

    ``signal`` = sign(imbalance) × percentile of |imbalance| within the asset's own
    rolling |imbalance| history — a self-calibrating vote in [-1, +1] (a typical
    flow ≈ ±0.5, an unusually one-sided hour → ±1).
    """
    if len(bars) < max(FLOW_MIN_BARS, FLOW_WINDOW_BARS):
        return None
    series = imbalance_series(bars, FLOW_WINDOW_BARS)
    current = series[-1]
    pct = percentile_rank(abs(current), [abs(x) for x in series])
    signal = 0.0 if current == 0 else (pct if current > 0 else -pct)
    return {
        "imbalance": round(current, 4),
        "percentile": round(pct * 100),
        "signal": round(signal, 3),
        "divergence": cvd_divergence(bars, FLOW_DIVERGENCE_BARS, FLOW_DIVERGENCE_MIN_FRACTION),
    }
