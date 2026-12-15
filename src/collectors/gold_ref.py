"""ATLAS — PAXG peg check against COMEX gold futures (accuracy #8).

ATLAS trades XAUUSD through PAXGUSDT (CLAUDE.md §2 rule 3). PAXG normally tracks spot
gold closely, but it is a crypto token: on thin books, exchange stress or redemption
issues it can drift away from gold. If it does, a PAXG move is NOT a gold move.

The free reference is Yahoo's GC=F (front-month COMEX futures). Futures sit at a
carry premium to spot that drifts slowly, so the check is RELATIVE: the PAXG−GC
premium is compared with its own recent median, and only a jump away from that
baseline (|deviation| ≥ PAXG_DEPEG_PCT) is flagged.

LAYER A (pure): ``premium_series`` aligns PAXG and GC 5m closes on the same bar;
``assess_peg`` → {premium_pct, baseline_pct, deviation_pct, status OK/DEPEG/UNKNOWN}.
LAYER B (async): ``refresh_gold_ref`` fetches GC=F, pairs it with the collector's PAXG
klines and caches the result (never raises); ``get_peg_snapshot`` is the fresh-gated
sync read (None once older than GOLD_REF_MAX_AGE_MINUTES — never shown as current).
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from statistics import median
from typing import Callable

import pytz

from config.settings import (
    DHAKA_TZ,
    GOLD_REF_MAX_AGE_MINUTES,
    GOLD_REF_MAX_LAG_MINUTES,
    GOLD_REF_REFRESH_MINUTES,
    GOLD_REF_URL,
    PAXG_DEPEG_PCT,
    PAXG_PEG_MIN_SAMPLES,
    PAXG_PEG_RECENT_BARS,
)

logger = logging.getLogger(__name__)

_BAR_SECONDS = 300


# ═════════════════════════════════════════════════════════════════════════════
# LAYER A — pure
# ═════════════════════════════════════════════════════════════════════════════
def premium_series(
    paxg: list[tuple[int, float]], gc: list[tuple[int, float]]
) -> list[tuple[int, float]]:
    """[(bar epoch seconds, PAXG premium % over GC)] for bars present in BOTH series.

    ``paxg`` stamps are Binance open times in MILLISECONDS; ``gc`` stamps are Yahoo
    bar times in SECONDS. Both are bucketed to the 5m bar.
    """
    gc_by_bar = {int(ts) // _BAR_SECONDS: c for ts, c in gc if c and c > 0}
    out: list[tuple[int, float]] = []
    for ts_ms, close in paxg:
        bar = int(ts_ms) // 1000 // _BAR_SECONDS
        ref = gc_by_bar.get(bar)
        if ref and close and close > 0:
            out.append((bar * _BAR_SECONDS, (close - ref) / ref * 100.0))
    out.sort()
    return out


def assess_peg(
    series: list[tuple[int, float]],
    now: datetime,
    min_samples: int = PAXG_PEG_MIN_SAMPLES,
    depeg_pct: float = PAXG_DEPEG_PCT,
    recent_bars: int = PAXG_PEG_RECENT_BARS,
    max_lag_minutes: int = GOLD_REF_MAX_LAG_MINUTES,
) -> dict | None:
    """Peg read from the premium series, or None when there is no recent paired bar.

    premium_pct  = mean of the last ``recent_bars`` premiums (one odd print can't flag)
    baseline_pct = median of the earlier premiums (the normal futures carry)
    status       = DEPEG when |premium − baseline| ≥ depeg_pct, OK otherwise,
                   UNKNOWN when there are fewer than ``min_samples`` paired bars.
    """
    if not series:
        return None
    if now.timestamp() - series[-1][0] > max_lag_minutes * 60:
        return None  # futures shut / no fresh paired bar → no live read (honest None)
    recent = [p for _, p in series[-recent_bars:]]
    premium = sum(recent) / len(recent)
    history = [p for _, p in series[:-recent_bars]]
    out = {"premium_pct": round(premium, 3), "samples": len(series),
           "baseline_pct": None, "deviation_pct": None, "status": "UNKNOWN"}
    if len(history) < min_samples:
        return out
    baseline = median(history)
    deviation = premium - baseline
    out.update(baseline_pct=round(baseline, 3), deviation_pct=round(deviation, 3),
               status="DEPEG" if abs(deviation) >= depeg_pct else "OK")
    return out


# ═════════════════════════════════════════════════════════════════════════════
# LAYER B — fetch, cache, sync read
# ═════════════════════════════════════════════════════════════════════════════
_cache: dict = {"peg": None, "computed_at": None}


def _now_dhaka() -> datetime:
    return datetime.now(pytz.timezone(DHAKA_TZ))


async def refresh_gold_ref(paxg_closes: Callable[[], list[tuple[int, float]]]) -> dict | None:
    """Fetch GC=F, pair with PAXG closes, cache the peg read. Never raises."""
    from src.collectors.macro import _get_json, parse_yahoo_closes  # same Yahoo client

    try:
        gc = parse_yahoo_closes(await _get_json(GOLD_REF_URL))
        if not gc:
            return None
        now = _now_dhaka()
        peg = assess_peg(premium_series(paxg_closes(), gc), now)
        if peg is not None:
            _cache.update(peg=peg, computed_at=now)
            if peg["status"] == "DEPEG":
                logger.warning("PAXG peg: %+.2f%% vs baseline — PAXG is not tracking gold",
                               peg["deviation_pct"])
        return peg
    except Exception as exc:  # noqa: BLE001 — optional enrichment (CLAUDE.md §11)
        logger.warning("gold ref refresh failed (%r)", exc)
        return None


def get_peg_snapshot(now: datetime) -> dict | None:
    """Fresh-gated sync read of the last peg assessment."""
    at = _cache.get("computed_at")
    if at is None or now - at > timedelta(minutes=GOLD_REF_MAX_AGE_MINUTES):
        return None
    return _cache["peg"]


def schedule_gold_ref_refresh(scheduler, paxg_closes: Callable[[], list[tuple[int, float]]]):
    """Arm the GC=F peg check on the shared scheduler."""
    from apscheduler.triggers.interval import IntervalTrigger

    scheduler.add_job(
        refresh_gold_ref, args=[paxg_closes],
        trigger=IntervalTrigger(minutes=GOLD_REF_REFRESH_MINUTES, timezone=pytz.timezone(DHAKA_TZ)),
        id="atlas_gold_ref_refresh", name="ATLAS PAXG Peg Check",
        replace_existing=True, misfire_grace_time=120,
    )
    return scheduler
