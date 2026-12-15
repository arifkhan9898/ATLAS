"""ATLAS — optional macro enrichment: DXY (Yahoo) + US10Y (FRED DGS10).

CLAUDE.md §5/§6: ``dxy`` / ``us10y`` are OPTIONAL — the system must work without them.
Two-layer split (the S1–S7 discipline):

LAYER A (pure, network-free): ``parse_yahoo_chart`` / ``parse_fred_observations`` turn
a JSON payload into a value (None on any malformed shape), and ``fresh_value`` applies
the honesty rule — a value whose last SUCCESSFUL fetch is older than its max age is
reported as None, so a dead source can never leave a frozen number on the cockpit
looking current (the ATLAS stale-as-live CRITICAL rule).

LAYER B (async): ``refresh_dxy`` / ``refresh_us10y`` fetch + parse + cache and NEVER
raise; ``get_macro_snapshot`` is the sync read the api rebuild loop uses;
``schedule_macro_refresh`` arms both on the shared scheduler. US10Y is a no-op until a
free ``FRED_API_KEY`` is set in ``.env``.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

import pytz

from config.settings import (
    BROWSER_USER_AGENT,
    DHAKA_TZ,
    DXY_MAX_AGE_MINUTES,
    DXY_REFRESH_MINUTES,
    DXY_TREND_FLAT_PCT,
    DXY_TREND_LOOKBACK_MINUTES,
    DXY_TREND_MAX_LAG_MINUTES,
    DXY_URL,
    FRED_OBS_URL,
    FRED_SERIES_US10Y,
    MACRO_FETCH_TIMEOUT,
    US10Y_MAX_AGE_MINUTES,
    US10Y_REFRESH_MINUTES,
    get_secret,
)

logger = logging.getLogger(__name__)


# ═════════════════════════════════════════════════════════════════════════════
# LAYER A — pure
# ═════════════════════════════════════════════════════════════════════════════
def parse_yahoo_chart(payload: object) -> float | None:
    """Yahoo v8 chart JSON → ``chart.result[0].meta.regularMarketPrice`` (or None)."""
    try:
        value = payload["chart"]["result"][0]["meta"]["regularMarketPrice"]  # type: ignore[index]
        value = float(value)
    except (KeyError, IndexError, TypeError, ValueError):
        return None
    return value if value > 0 else None


def parse_yahoo_closes(payload: object) -> list[tuple[int, float]]:
    """Yahoo v8 chart JSON → [(epoch seconds, close)] oldest→newest; [] if malformed.

    Yahoo leaves ``null`` closes for bars with no print — those are skipped.
    """
    try:
        result = payload["chart"]["result"][0]  # type: ignore[index]
        stamps = result["timestamp"]
        closes = result["indicators"]["quote"][0]["close"]
    except (KeyError, IndexError, TypeError):
        return []
    out: list[tuple[int, float]] = []
    for ts, close in zip(stamps or [], closes or []):
        try:
            if close is not None and float(close) > 0:
                out.append((int(ts), float(close)))
        except (TypeError, ValueError):
            continue
    out.sort()
    return out


def dxy_trend(
    closes: list[tuple[int, float]],
    now: datetime,
    lookback_minutes: int = DXY_TREND_LOOKBACK_MINUTES,
    flat_pct: float = DXY_TREND_FLAT_PCT,
    max_lag_minutes: int = DXY_TREND_MAX_LAG_MINUTES,
) -> dict | None:
    """DXY % change over ``lookback_minutes`` → {change_pct, label UP/DOWN/FLAT}.

    None when there is no recent print (newest close older than ``max_lag_minutes`` —
    the dollar index is shut, a stale move is not a live signal) or not enough history.
    """
    if len(closes) < 2:
        return None
    last_ts, last = closes[-1]
    if now.timestamp() - last_ts > max_lag_minutes * 60:
        return None
    target = last_ts - lookback_minutes * 60
    base = None
    for ts, close in closes:
        if ts <= target:
            base = close
        else:
            break
    if base is None:
        return None
    change = (last - base) / base * 100.0
    label = "FLAT" if abs(change) < flat_pct else ("UP" if change > 0 else "DOWN")
    return {"change_pct": round(change, 3), "label": label,
            "lookback_minutes": lookback_minutes}


def parse_fred_observations(payload: object) -> tuple[float, str] | None:
    """FRED observations JSON (newest first) → (value, observation date) or None.

    FRED marks holidays / missing days with ``"."`` — skipped until a real number.
    """
    try:
        observations = payload["observations"]  # type: ignore[index]
    except (KeyError, TypeError):
        return None
    if not isinstance(observations, list):
        return None
    for obs in observations:
        try:
            return float(obs["value"]), str(obs["date"])
        except (KeyError, TypeError, ValueError):
            continue
    return None


def fresh_value(
    value: float | None, fetched_at: datetime | None, now: datetime, max_age_minutes: int
) -> float | None:
    """The honesty gate: the value only if its last successful fetch is recent enough."""
    if value is None or fetched_at is None:
        return None
    if now - fetched_at > timedelta(minutes=max_age_minutes):
        return None
    return value


# ═════════════════════════════════════════════════════════════════════════════
# LAYER B — fetch, cache, sync read
# ═════════════════════════════════════════════════════════════════════════════
_cache: dict[str, dict] = {
    "dxy": {"value": None, "fetched_at": None, "as_of": None, "closes": []},
    "us10y": {"value": None, "fetched_at": None, "as_of": None},
}


def _now_dhaka() -> datetime:
    return datetime.now(pytz.timezone(DHAKA_TZ))


async def _get_json(url: str, params: dict | None = None) -> object | None:
    """GET → parsed JSON, or None on ANY failure (never raises)."""
    import httpx  # lazy — keeps Layer A network-free

    try:
        async with httpx.AsyncClient(
            timeout=MACRO_FETCH_TIMEOUT, headers={"User-Agent": BROWSER_USER_AGENT}
        ) as client:
            resp = await client.get(url, params=params)
        if resp.status_code != 200:
            logger.warning("macro: %s returned HTTP %s", url.split("?")[0], resp.status_code)
            return None
        return resp.json()
    except Exception as exc:  # noqa: BLE001 — graceful degradation (CLAUDE.md §11)
        logger.warning("macro: fetch failed for %s (%r)", url.split("?")[0], exc)
        return None


async def refresh_dxy() -> float | None:
    """Fetch DXY from Yahoo; cache on success. Returns the new value or None."""
    payload = await _get_json(DXY_URL)
    value = parse_yahoo_chart(payload)
    if value is not None:
        now = _now_dhaka()
        _cache["dxy"] = {"value": value, "fetched_at": now, "as_of": now.isoformat(),
                         "closes": parse_yahoo_closes(payload)}
    return value


async def refresh_us10y() -> float | None:
    """Fetch US10Y (DGS10) from FRED; no-op (None) without a FRED_API_KEY."""
    api_key = get_secret("FRED_API_KEY")
    if not api_key:
        return None
    params = {"series_id": FRED_SERIES_US10Y, "api_key": api_key, "file_type": "json",
              "sort_order": "desc", "limit": 10}
    parsed = parse_fred_observations(await _get_json(FRED_OBS_URL, params))
    if parsed is None:
        return None
    value, obs_date = parsed
    _cache["us10y"] = {"value": value, "fetched_at": _now_dhaka(), "as_of": obs_date}
    return value


async def refresh_all() -> None:
    """Prime both (startup). Never raises."""
    await refresh_dxy()
    await refresh_us10y()


def get_macro_snapshot(now: datetime) -> dict:
    """Sync read for the rebuild loop: fresh-gated values + their as-of stamps."""
    dxy = _cache["dxy"]
    us10y = _cache["us10y"]
    dxy_val = fresh_value(dxy["value"], dxy["fetched_at"], now, DXY_MAX_AGE_MINUTES)
    us10y_val = fresh_value(us10y["value"], us10y["fetched_at"], now, US10Y_MAX_AGE_MINUTES)
    return {
        "dxy": dxy_val,
        "us10y": us10y_val,
        "dxy_as_of": dxy["as_of"] if dxy_val is not None else None,
        "us10y_as_of": us10y["as_of"] if us10y_val is not None else None,
    }


def get_dxy_trend(now: datetime) -> dict | None:
    """Sync read: the DXY trend, only while the DXY fetch itself is fresh."""
    dxy = _cache["dxy"]
    if fresh_value(dxy["value"], dxy["fetched_at"], now, DXY_MAX_AGE_MINUTES) is None:
        return None
    return dxy_trend(dxy.get("closes") or [], now)


def schedule_macro_refresh(scheduler):
    """Arm the DXY (5m) + US10Y (15m) refresh jobs on the shared scheduler."""
    from apscheduler.triggers.interval import IntervalTrigger

    tz = pytz.timezone(DHAKA_TZ)
    scheduler.add_job(refresh_dxy, trigger=IntervalTrigger(minutes=DXY_REFRESH_MINUTES, timezone=tz),
                      id="atlas_dxy_refresh", name="ATLAS DXY Refresh",
                      replace_existing=True, misfire_grace_time=120)
    scheduler.add_job(refresh_us10y, trigger=IntervalTrigger(minutes=US10Y_REFRESH_MINUTES, timezone=tz),
                      id="atlas_us10y_refresh", name="ATLAS US10Y Refresh",
                      replace_existing=True, misfire_grace_time=300)
    return scheduler
