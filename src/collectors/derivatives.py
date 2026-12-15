"""ATLAS — BTC derivatives positioning: funding, open interest, long/short (accuracy #4).

Free Binance USDⓈ-M futures REST, polled every DERIV_REFRESH_MINUTES. Two layers:

LAYER A (pure): parsers + ``assess_crowding`` — funding hot/cold combined with rising
open interest (and an extreme retail long/short ratio as a supporting read) → a
crowded-LONGS / crowded-SHORTS flag. Crowded positioning tends to unwind AGAINST
itself, so brain keeps DERIV_CROWDED_FACTOR of a BTC lean in the crowded direction.

LAYER B (async): ``refresh_derivatives`` fetches all three and caches (never raises);
``get_derivatives_snapshot`` is the fresh-gated sync read — a value older than
DERIV_MAX_AGE_MINUTES is None, never a frozen number shown as current.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

import pytz

from config.settings import (
    DERIV_FETCH_TIMEOUT,
    DERIV_MAX_AGE_MINUTES,
    DERIV_OI_LOOKBACK_BARS,
    DERIV_REFRESH_MINUTES,
    DERIV_SYMBOL,
    DHAKA_TZ,
    FAPI_BASE,
    FUNDING_COLD,
    FUNDING_HOT,
    LS_RATIO_HIGH,
    LS_RATIO_LOW,
    OI_RISING_PCT,
)

logger = logging.getLogger(__name__)


# ═════════════════════════════════════════════════════════════════════════════
# LAYER A — pure
# ═════════════════════════════════════════════════════════════════════════════
def parse_funding(payload: object) -> float | None:
    """/fapi/v1/premiumIndex → lastFundingRate as a fraction (0.0001 = 0.01%/8h)."""
    try:
        return float(payload["lastFundingRate"])  # type: ignore[index]
    except (KeyError, TypeError, ValueError):
        return None


def parse_oi_change_pct(payload: object, lookback: int) -> float | None:
    """/futures/data/openInterestHist (oldest→newest) → % change over ``lookback`` bars."""
    if not isinstance(payload, list) or len(payload) < 2:
        return None
    try:
        series = [float(x["sumOpenInterest"]) for x in payload]
    except (KeyError, TypeError, ValueError):
        return None
    ref = series[-(lookback + 1)] if len(series) > lookback else series[0]
    return (series[-1] - ref) / ref * 100.0 if ref > 0 else None


def parse_long_short(payload: object) -> float | None:
    """/futures/data/globalLongShortAccountRatio → latest longShortRatio."""
    if not isinstance(payload, list) or not payload:
        return None
    try:
        return float(payload[-1]["longShortRatio"])
    except (KeyError, TypeError, ValueError):
        return None


def assess_crowding(funding: float | None, oi_change_pct: float | None,
                    ls_ratio: float | None) -> dict:
    """Crowded-LONGS / SHORTS / None + the human reasons behind it. Pure.

    Primary rule: extreme funding AND fresh OI growth (leverage piling into the paying
    side). Secondary: extreme funding with an extreme retail long/short ratio on the
    same side. Funding alone is not enough — it can stay hot for days in a trend.
    """
    reasons: list[str] = []
    side = None
    oi_up = oi_change_pct is not None and oi_change_pct >= OI_RISING_PCT
    if funding is not None and funding >= FUNDING_HOT:
        if oi_up or (ls_ratio is not None and ls_ratio >= LS_RATIO_HIGH):
            side = "LONGS"
            reasons.append(f"funding {funding * 100:+.3f}%/8h")
    elif funding is not None and funding <= FUNDING_COLD:
        if oi_up or (ls_ratio is not None and ls_ratio <= LS_RATIO_LOW):
            side = "SHORTS"
            reasons.append(f"funding {funding * 100:+.3f}%/8h")
    if side and oi_up:
        reasons.append(f"OI +{oi_change_pct:.1f}%/1h")
    if side and ls_ratio is not None and (ls_ratio >= LS_RATIO_HIGH or ls_ratio <= LS_RATIO_LOW):
        reasons.append(f"L/S {ls_ratio:.2f}")
    return {"crowding": side, "reasons": reasons}


def fresh(value, fetched_at: datetime | None, now: datetime, max_age_min: int):
    if value is None or fetched_at is None or now - fetched_at > timedelta(minutes=max_age_min):
        return None
    return value


# ═════════════════════════════════════════════════════════════════════════════
# LAYER B — fetch, cache, sync read
# ═════════════════════════════════════════════════════════════════════════════
_cache: dict = {"funding": None, "oi_change_pct": None, "long_short": None, "fetched_at": None}


def _now_dhaka() -> datetime:
    return datetime.now(pytz.timezone(DHAKA_TZ))


async def _get(client, path: str, params: dict) -> object | None:
    try:
        resp = await client.get(FAPI_BASE + path, params=params)
        if resp.status_code != 200:
            logger.warning("derivatives: %s → HTTP %s", path, resp.status_code)
            return None
        return resp.json()
    except Exception as exc:  # noqa: BLE001 — enrichment, never fatal
        logger.warning("derivatives: %s failed (%r)", path, exc)
        return None


async def refresh_derivatives() -> bool:
    """Fetch funding + OI history + L/S ratio; cache when funding arrives. Never raises."""
    import httpx

    try:
        async with httpx.AsyncClient(timeout=DERIV_FETCH_TIMEOUT) as client:
            funding = parse_funding(await _get(client, "/fapi/v1/premiumIndex",
                                               {"symbol": DERIV_SYMBOL}))
            oi = parse_oi_change_pct(
                await _get(client, "/futures/data/openInterestHist",
                           {"symbol": DERIV_SYMBOL, "period": "5m",
                            "limit": DERIV_OI_LOOKBACK_BARS + 1}),
                DERIV_OI_LOOKBACK_BARS)
            ls = parse_long_short(await _get(client, "/futures/data/globalLongShortAccountRatio",
                                             {"symbol": DERIV_SYMBOL, "period": "5m", "limit": 1}))
    except Exception as exc:  # noqa: BLE001
        logger.warning("derivatives refresh failed (%r)", exc)
        return False
    if funding is None:
        return False
    _cache.update({"funding": funding, "oi_change_pct": oi, "long_short": ls,
                   "fetched_at": _now_dhaka()})
    return True


def get_derivatives_snapshot(now: datetime) -> dict | None:
    """Fresh-gated positioning block for the BTC snapshot, or None when unavailable."""
    t = _cache["fetched_at"]
    funding = fresh(_cache["funding"], t, now, DERIV_MAX_AGE_MINUTES)
    if funding is None:
        return None
    oi = fresh(_cache["oi_change_pct"], t, now, DERIV_MAX_AGE_MINUTES)
    ls = fresh(_cache["long_short"], t, now, DERIV_MAX_AGE_MINUTES)
    return {"funding_rate": funding, "oi_change_1h_pct": None if oi is None else round(oi, 2),
            "long_short_ratio": ls, **assess_crowding(funding, oi, ls),
            "as_of": t.isoformat()}


def schedule_derivatives_refresh(scheduler):
    from apscheduler.triggers.interval import IntervalTrigger

    scheduler.add_job(refresh_derivatives,
                      trigger=IntervalTrigger(minutes=DERIV_REFRESH_MINUTES,
                                              timezone=pytz.timezone(DHAKA_TZ)),
                      id="atlas_derivatives_refresh", name="ATLAS Derivatives Refresh",
                      replace_existing=True, misfire_grace_time=120)
    return scheduler
