"""ATLAS — faster CPI / jobs actuals from the BLS public API (accuracy #9).

The T4 surprise layer needs a release's ``actual``; the faireconomy feed fills it
~30 min after the print, by which point the first move is over. BLS publishes the
numbers in its free API at release time. This collector fills the gap for the US
releases it covers (CPI m/m, Core CPI m/m, CPI y/y, Core CPI y/y, Non-Farm Payrolls,
Unemployment Rate) and hands them to the calendar as an ``actual`` overlay.

Honesty: a BLS value is applied ONLY when its reference month is the month the
release is for (release month − 1). A stale BLS response (last month's print) can
never be dressed up as today's actual.

LAYER A (pure): ``parse_bls_response``, ``compute_values``, ``match_series_key``,
``expected_period``, ``pending_releases``, ``resolve_actuals``.
LAYER B (async): ``refresh_bls_actuals`` — zero calls unless a covered release is in
its window with no actual; never raises.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta

from config.settings import (
    BLS_API_URL,
    BLS_FETCH_TIMEOUT,
    BLS_RELEASE_WINDOW_MINUTES,
    get_secret,
)

logger = logging.getLogger(__name__)

SERIES = {
    "CUSR0000SA0": "cpi_sa",            # CPI-U, seasonally adjusted (m/m)
    "CUSR0000SA0L1E": "core_sa",        # core CPI SA (m/m)
    "CUUR0000SA0": "cpi_nsa",           # CPI-U NSA (y/y, as BLS headlines it)
    "CUUR0000SA0L1E": "core_nsa",       # core CPI NSA (y/y)
    "CES0000000001": "payrolls",        # total nonfarm, thousands (SA)
    "LNS14000000": "unemployment",      # unemployment rate (SA)
}


# ═════════════════════════════════════════════════════════════════════════════
# LAYER A — pure
# ═════════════════════════════════════════════════════════════════════════════
def parse_bls_response(payload: object) -> dict[str, list[tuple[int, int, float]]]:
    """BLS JSON → {short_name: [(year, month, value)] newest first}. {} if malformed."""
    out: dict[str, list[tuple[int, int, float]]] = {}
    try:
        if payload.get("status") != "REQUEST_SUCCEEDED":  # type: ignore[union-attr]
            return {}
        series_list = payload["Results"]["series"]  # type: ignore[index]
    except (AttributeError, KeyError, TypeError):
        return {}
    for series in series_list or []:
        name = SERIES.get(series.get("seriesID"))
        if not name:
            continue
        rows = []
        for d in series.get("data") or []:
            period = str(d.get("period", ""))
            if not re.fullmatch(r"M(0[1-9]|1[0-2])", period):
                continue  # skip M13 annual averages and the like
            try:
                rows.append((int(d["year"]), int(period[1:]), float(d["value"])))
            except (KeyError, TypeError, ValueError):
                continue
        rows.sort(reverse=True)
        out[name] = rows
    return out


def _value_at(rows: list[tuple[int, int, float]], year: int, month: int) -> float | None:
    for y, m, v in rows:
        if (y, m) == (year, month):
            return v
    return None


def _shift(year: int, month: int, months_back: int) -> tuple[int, int]:
    idx = year * 12 + (month - 1) - months_back
    return idx // 12, idx % 12 + 1


def compute_values(series: dict[str, list[tuple[int, int, float]]]) -> dict[str, tuple[tuple[int, int], str]]:
    """Release-ready strings keyed by release type, each with its reference month.

    {"cpi_mm": ((2026, 11), "0.3%"), "nfp": ((2026, 11), "227K"), …} — formatted
    exactly like the feed's ``actual`` so the surprise parser treats them the same.
    """
    out: dict[str, tuple[tuple[int, int], str]] = {}

    def latest(name):
        rows = series.get(name) or []
        return rows[0][:2] if rows else None

    def pct_change(name, months, key):
        rows = series.get(name) or []
        ref = latest(name)
        if not ref:
            return
        now_v = _value_at(rows, *ref)
        then_v = _value_at(rows, *_shift(*ref, months))
        if now_v is not None and then_v:
            out[key] = (ref, f"{(now_v / then_v - 1) * 100:.1f}%")

    pct_change("cpi_sa", 1, "cpi_mm")
    pct_change("core_sa", 1, "core_cpi_mm")
    pct_change("cpi_nsa", 12, "cpi_yy")
    pct_change("core_nsa", 12, "core_cpi_yy")
    pay = series.get("payrolls") or []
    ref = latest("payrolls")
    if ref:
        now_v, prev_v = _value_at(pay, *ref), _value_at(pay, *_shift(*ref, 1))
        if now_v is not None and prev_v is not None:
            out["nfp"] = (ref, f"{round(now_v - prev_v)}K")
    unemp = series.get("unemployment") or []
    if unemp:
        y, m, v = unemp[0]
        out["unemployment"] = ((y, m), f"{v:.1f}%")
    return out


def match_series_key(name: str) -> str | None:
    """Calendar event title → release key, or None for anything BLS doesn't cover."""
    t = (name or "").lower()
    if "cpi" in t:
        core = "core" in t
        if "m/m" in t or "mom" in t:
            return "core_cpi_mm" if core else "cpi_mm"
        if "y/y" in t or "yoy" in t:
            return "core_cpi_yy" if core else "cpi_yy"
        return None
    if ("non-farm" in t or "nonfarm" in t) and ("employment" in t or "payroll" in t):
        return "nfp"
    if "unemployment rate" in t:
        return "unemployment"
    return None


def expected_period(release: datetime) -> tuple[int, int]:
    """CPI / the jobs report describe the PREVIOUS month: (year, month − 1)."""
    return _shift(release.year, release.month, 1)


def _release_dt(event: dict) -> datetime | None:
    try:
        return datetime.fromisoformat(event["datetime_dhaka"])
    except (KeyError, TypeError, ValueError):
        return None


def pending_releases(events: list[dict], now: datetime,
                     window_minutes: int = BLS_RELEASE_WINDOW_MINUTES) -> list[dict]:
    """Covered releases inside [release, release + window] that still have no actual."""
    out = []
    for e in events:
        dt = _release_dt(e)
        if dt is None or e.get("actual") not in (None, ""):
            continue
        if match_series_key(e.get("name", "")) and dt <= now <= dt + timedelta(minutes=window_minutes):
            out.append(e)
    return out


def resolve_actuals(events: list[dict], values: dict) -> dict[str, str]:
    """{overlay key: actual} for events whose BLS value is for the RIGHT month."""
    out: dict[str, str] = {}
    for e in events:
        key = match_series_key(e.get("name", ""))
        dt = _release_dt(e)
        if not key or dt is None or key not in values:
            continue
        period, actual = values[key]
        if period == expected_period(dt):
            out[overlay_key(e)] = actual
    return out


def overlay_key(event: dict) -> str:
    """Stable per-release key (event_id alone can collide: CPI m/m vs Core CPI m/m)."""
    return f"{event.get('name')}|{event.get('datetime_dhaka')}"


# ═════════════════════════════════════════════════════════════════════════════
# LAYER B — fetch only when a release needs it
# ═════════════════════════════════════════════════════════════════════════════
async def fetch_bls(year: int) -> dict:
    """POST the six series for [year-1, year]. {} on ANY failure (never raises)."""
    import httpx  # lazy — Layer A stays network-free

    body = {"seriesid": list(SERIES), "startyear": str(year - 1), "endyear": str(year)}
    key = get_secret("BLS_API_KEY")
    if key:
        body["registrationkey"] = key
    try:
        async with httpx.AsyncClient(timeout=BLS_FETCH_TIMEOUT) as client:
            resp = await client.post(BLS_API_URL, json=body)
        if resp.status_code != 200:
            logger.warning("bls: HTTP %s", resp.status_code)
            return {}
        return parse_bls_response(resp.json())
    except Exception as exc:  # noqa: BLE001 — graceful degradation (CLAUDE.md §11)
        logger.warning("bls: fetch failed (%r)", exc)
        return {}


async def refresh_bls_actuals(now: datetime | None = None) -> dict[str, str]:
    """If a covered release is waiting for its actual, fetch BLS and overlay it."""
    from src.collectors import calendar

    try:
        now = now or calendar._now_dhaka()
        waiting = pending_releases(calendar.get_events_for_day(now), now)
        if not waiting:
            return {}                       # the normal case: no call made
        series = await fetch_bls(now.year)
        found = resolve_actuals(waiting, compute_values(series))
        for key, actual in found.items():
            calendar.set_actual_override(key, actual)
            logger.warning("BLS actual: %s = %s (ahead of the calendar feed)", key, actual)
        return found
    except Exception as exc:  # noqa: BLE001
        logger.warning("bls: refresh failed (%r)", exc)
        return {}


def schedule_bls_refresh(scheduler):
    """Arm the (mostly idle) BLS check on the shared scheduler."""
    import pytz
    from apscheduler.triggers.interval import IntervalTrigger

    from config.settings import BLS_POLL_SECONDS, DHAKA_TZ

    scheduler.add_job(
        refresh_bls_actuals,
        trigger=IntervalTrigger(seconds=BLS_POLL_SECONDS, timezone=pytz.timezone(DHAKA_TZ)),
        id="atlas_bls_actuals", name="ATLAS BLS Actuals",
        replace_existing=True, misfire_grace_time=60,
    )
    return scheduler
