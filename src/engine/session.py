"""ATLAS Module 4 (Session 1) — Dhaka session clock + quality engine.

Pure, synchronous, network-free. Given a Dhaka-aware datetime (plus optional
news-proximity and ATR-percentile context) it determines which trading window we
are in and that window's quality (GREEN/YELLOW/RED) with a plain-English reason
that names the BINDING constraint. This is the first slice of AtlasState
(CLAUDE.md §5).

This module FETCHES NOTHING (Session 1 spec). It reads SESSION_WINDOWS and the
threshold constants from config.settings and computes purely from its inputs.
News proximity (`next_tier1_minutes`) and volatility (`atr_percentile`) arrive as
OPTIONAL parameters; when None the corresponding downgrade is simply skipped. The
orchestrator wires the real values in later sessions — this module never imports
or calls the calendar / price collectors.

Window convention (CLAUDE.md §7): inclusive start, exclusive end (start <= t <
end). The single midnight-wrapping window "NY Close" (23:00–00:00) is handled by
treating an end of "00:00" as 1440 minutes. Every minute of the 24h day maps to
exactly one window (proven by tests/test_session.py).
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, tzinfo

import pytz

from config.settings import (
    ATR_SPIKE_PERCENTILE,
    DHAKA_TZ,
    SESSION_RED_MINUTES,
    SESSION_WINDOWS,
    SESSION_WINDOWS_US_DST,
    SPOT_GOLD_CLOSE_HOUR_ET,
    SPOT_GOLD_HOLIDAYS,
    SPOT_GOLD_OPEN_HOUR_ET,
    SPOT_GOLD_TZ,
)

logger = logging.getLogger(__name__)

_MINUTES_PER_DAY = 24 * 60  # 1440

# Quality ladder (CLAUDE.md §7): GREEN=2 > YELLOW=1 > RED=0. Downgrades move down
# this ladder; the floor is RED (no underflow).
_QUALITY_TO_LEVEL: dict[str, int] = {"RED": 0, "YELLOW": 1, "GREEN": 2}
_LEVEL_TO_QUALITY: dict[int, str] = {0: "RED", 1: "YELLOW", 2: "GREEN"}
_WEEKEND_CAP_LEVEL = _QUALITY_TO_LEVEL["YELLOW"]  # weekend caps quality at YELLOW

# Plain-English description used as the reason headline when a window's BASE
# quality is the binding constraint (i.e. no live downgrade actually fired).
# Keyed by SESSION_WINDOWS name so it stays in lockstep with the config.
_WINDOW_REASONS: dict[str, str] = {
    "Dead Zone":         "Dead Zone — interbank desks dark, thin liquidity, stand aside",
    "Asia Open":         "Asia Open — liquidity building, moderate conditions",
    "Asia Momentum":     "Asia Momentum — Tokyo/Singapore flow, tradeable trend",
    "Asia Close":        "Asia Close — momentum fading into lunch, moderate conditions",
    "Pre-London":        "Pre-London — positioning ahead of the EU open, moderate conditions",
    "London Open":       "London Open — high-volume institutional window",
    "London Core":       "London Core — peak European liquidity, prime window",
    "London/NY Overlap": "London/NY Overlap — highest daily volume, prime window",
    "NY Core":           "NY Core — US session active, moderate after the overlap",
    "NY Close":          "NY Close — liquidity draining into the rollover, stand aside",
}


# ── Time helpers ─────────────────────────────────────────────────────────────
def _to_minutes(hhmm: str) -> int:
    """Minutes since Dhaka midnight for an 'HH:MM' string."""
    hours, minutes = hhmm.split(":")
    return int(hours) * 60 + int(minutes)


def _minutes_to_hhmm(minute_of_day: int) -> str:
    """Render a minute-since-midnight back to 'HH:MM' (1440 wraps to '00:00')."""
    minute_of_day %= _MINUTES_PER_DAY
    return f"{minute_of_day // 60:02d}:{minute_of_day % 60:02d}"


def _window_bounds(start: str, end: str) -> tuple[int, int]:
    """Window (start, end) in minutes since midnight.

    An end of '00:00' is the documented midnight-wrap (CLAUDE.md §7) and resolves
    to 1440 so that, e.g., "NY Close" 23:00–00:00 covers minutes 1380..1439.
    """
    start_min = _to_minutes(start)
    end_min = _to_minutes(end)
    if end_min == 0:  # '00:00' as an END means end-of-day, not minute 0
        end_min = _MINUTES_PER_DAY
    return start_min, end_min


def _order_windows(
    windows: dict[str, tuple[str, str, str]]
) -> list[tuple[str, int, int, str]]:
    """Sort a window map chronologically by start minute. Each entry:
    (name, start_min, end_min, base_quality)."""
    return sorted(
        (
            (name, *_window_bounds(start, end), quality)
            for name, (start, end, quality) in windows.items()
        ),
        key=lambda w: w[1],
    )


# Two calibrations, computed once at import: the base (US EST / winter) table and the
# US-DST (EDT / summer) table where the London/NY windows sit 1h earlier in Dhaka (A2).
_ORDERED_WINDOWS: list[tuple[str, int, int, str]] = _order_windows(SESSION_WINDOWS)
_ORDERED_WINDOWS_DST: list[tuple[str, int, int, str]] = _order_windows(SESSION_WINDOWS_US_DST)


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    """The date of the ``n``-th ``weekday`` (Mon=0..Sun=6) in ``month``/``year``."""
    first = date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    return first + timedelta(days=offset + (n - 1) * 7)


def _is_us_dst(dhaka_dt: datetime) -> bool:
    """True when ``dhaka_dt``'s calendar day is inside the US Daylight span (A2).

    US DST rule: 2nd Sunday of March → 1st Sunday of November. Day-granularity (the
    2am-local transition instant is not modelled) — sufficient for session BANDS, and
    mirrors how the hardcoded calendar hand-encodes the same EDT/EST 1h offset.
    """
    d = dhaka_dt.date()
    start = _nth_weekday(d.year, 3, 6, 2)    # 2nd Sunday of March
    end = _nth_weekday(d.year, 11, 6, 1)     # 1st Sunday of November
    return start <= d < end


def _windows_for(
    dhaka_dt: datetime,
) -> tuple[list[tuple[str, int, int, str]], dict[str, tuple[str, str, str]]]:
    """Select the (ordered_windows, windows_map) calibration for ``dhaka_dt`` (A2)."""
    if _is_us_dst(dhaka_dt):
        return _ORDERED_WINDOWS_DST, SESSION_WINDOWS_US_DST
    return _ORDERED_WINDOWS, SESSION_WINDOWS


def _dhaka_tz() -> tzinfo:
    """Return the Asia/Dhaka tzinfo (pytz is bundled — Windows-safe)."""
    return pytz.timezone(DHAKA_TZ)


def _ensure_aware_dhaka(now: datetime) -> datetime:
    """Coerce `now` to an aware datetime in Dhaka time (CLAUDE.md §2).

    A naive datetime is assumed to already be Dhaka-local; an aware datetime in
    any zone is converted to Dhaka. Never returns a naive datetime. Mirrors the
    convention established in config/events_2026.py (Session 0).
    """
    tz = _dhaka_tz()
    if now.tzinfo is None:
        return tz.localize(now)
    return now.astimezone(tz)


def _find_window(
    minute_of_day: int, ordered: list[tuple[str, int, int, str]]
) -> tuple[str, int, int, str]:
    """Return the window (name, start_min, end_min, base_quality) covering a minute."""
    for entry in ordered:
        _name, start_min, end_min, _quality = entry
        if start_min <= minute_of_day < end_min:
            return entry
    # Unreachable when the window table tiles the full day (asserted in tests).
    raise RuntimeError(  # pragma: no cover
        f"No session window covers minute {minute_of_day}; the window table has a gap."
    )


def _next_window(
    current_name: str, ordered: list[tuple[str, int, int, str]]
) -> tuple[str, int, int, str]:
    """Return the chronologically next window, wrapping past midnight."""
    names = [w[0] for w in ordered]
    idx = names.index(current_name)
    return ordered[(idx + 1) % len(ordered)]


# ── Public API ───────────────────────────────────────────────────────────────
def get_session_state(
    now: datetime,
    next_tier1_minutes: int | None = None,
    atr_percentile: float | None = None,
) -> dict:
    """Resolve the current trading window and its (possibly downgraded) quality.

    Args:
        now: The moment to evaluate. Naive or non-Dhaka aware datetimes are
            converted to Dhaka first (CLAUDE.md §2).
        next_tier1_minutes: Minutes until the next Tier 1 event, or None to skip
            the news downgrade. When <= SESSION_RED_MINUTES it forces RED.
        atr_percentile: Current ATR percentile (0–100), or None to skip the
            volatility downgrade. When > ATR_SPIKE_PERCENTILE it drops one level.

    Returns:
        The session slice of AtlasState (see module docstring / CLAUDE.md §5).
    """
    dhaka_now = _ensure_aware_dhaka(now)
    minute_of_day = dhaka_now.hour * 60 + dhaka_now.minute
    is_weekend = dhaka_now.weekday() >= 5  # 5 = Saturday, 6 = Sunday

    ordered, _wmap = _windows_for(dhaka_now)   # A2: EST vs EDT calibration
    name, _start_min, end_min, base_quality = _find_window(minute_of_day, ordered)
    level = _QUALITY_TO_LEVEL[base_quality]
    downgrades_applied: list[str] = []

    # ── Downgrade pipeline — applied in THIS exact order (deterministic) ──
    # A modifier is recorded in downgrades_applied only when it EFFECTIVELY lowers
    # the level (an actual downgrade). base_quality vs session_quality always
    # shows the net effect, so a no-op modifier (e.g. ATR spike on a RED window)
    # adds no noise to the audit trail.

    # 1. ATR spike penalty (relative, floored): GREEN→YELLOW, YELLOW→RED, RED stays.
    atr_dropped = False
    if atr_percentile is not None and atr_percentile > ATR_SPIKE_PERCENTILE:
        new_level = max(0, level - 1)
        if new_level != level:
            atr_dropped = True
            downgrades_applied.append(
                f"ATR spike ({atr_percentile:g}th pct > {ATR_SPIKE_PERCENTILE}th) "
                "— one level down"
            )
        level = new_level

    # 2. Weekend cap: thin crypto liquidity caps quality at YELLOW (GREEN→YELLOW).
    weekend_capped = False
    if is_weekend:
        new_level = min(level, _WEEKEND_CAP_LEVEL)
        if new_level != level:
            weekend_capped = True
            downgrades_applied.append(
                "Weekend — thin crypto liquidity caps GREEN windows at YELLOW"
            )
        level = new_level

    # 3. News floor (hard, authoritative): Tier 1 within the standdown window → RED.
    news_floored = next_tier1_minutes is not None and next_tier1_minutes <= SESSION_RED_MINUTES
    if news_floored:
        if level != 0:
            downgrades_applied.append(
                f"Tier 1 news in {next_tier1_minutes} min (<= {SESSION_RED_MINUTES}) "
                "— forced RED standdown"
            )
        level = 0

    final_quality = _LEVEL_TO_QUALITY[level]

    # ── Reason headline — names the single BINDING constraint (CLAUDE.md §7) ──
    # Precedence mirrors authority: the news floor is hard and operative whenever
    # it fires (even on an already-RED window), then an effective ATR drop, then
    # an effective weekend cap, else the window's own base description.
    if news_floored:
        reason = f"Tier 1 event in {next_tier1_minutes} min — standdown window"
    elif atr_dropped:
        reason = f"ATR spike, {atr_percentile:g}th pct — volatility downgrade"
    elif weekend_capped:
        reason = "Weekend — thin crypto liquidity, no green windows"
    else:
        reason = _WINDOW_REASONS[name]

    if final_quality != base_quality or news_floored:
        logger.info(
            "Session %s: base %s -> %s (%s)",
            name, base_quality, final_quality, reason,
        )

    next_name, next_start_min, _ne, _nq = _next_window(name, ordered)

    return {
        "session_name": name,
        "session_quality": final_quality,
        "session_quality_reason": reason,
        "base_quality": base_quality,
        "is_weekend": is_weekend,
        "downgrades_applied": downgrades_applied,
        "minutes_remaining_in_window": end_min - minute_of_day,
        "next_window_name": next_name,
        "next_window_start": _minutes_to_hhmm(next_start_min),
        "dhaka_time": dhaka_now.isoformat(),
    }


def current_window_name(now: datetime) -> str:
    """Name of the Session-1 trading window covering ``now`` (CLAUDE.md §7).

    The lightweight primitive behind ``get_session_state`` — just the window
    identity, WITHOUT the quality/downgrade pipeline. The price collector uses it to
    session-anchor CVD (reset the running delta at each window boundary) without
    rebuilding the whole session slice on every trade. Naive / non-Dhaka datetimes
    are coerced to Dhaka first (CLAUDE.md §2), so it agrees with get_session_state's
    ``session_name`` for the same instant.
    """
    dhaka_now = _ensure_aware_dhaka(now)
    minute_of_day = dhaka_now.hour * 60 + dhaka_now.minute
    ordered, _wmap = _windows_for(dhaka_now)
    return _find_window(minute_of_day, ordered)[0]


def current_window_open(now: datetime) -> datetime:
    """Dhaka-aware datetime at which the current Session-1 window opened (CLAUDE.md §7).

    The session anchor for kline-derived CVD (Option C): order flow is summed over the
    candles from this instant to ``now``. Every §7 window starts on a 5-minute mark, so
    a 5m candle opens exactly here and the sum has no straddling candle. Naive /
    non-Dhaka datetimes are coerced to Dhaka first (CLAUDE.md §2); Asia/Dhaka has no
    DST, so replacing the time-of-day preserves the fixed +06:00 offset.
    """
    dhaka_now = _ensure_aware_dhaka(now)
    minute_of_day = dhaka_now.hour * 60 + dhaka_now.minute
    ordered, _wmap = _windows_for(dhaka_now)
    _name, start_min, _end_min, _quality = _find_window(minute_of_day, ordered)
    return dhaka_now.replace(
        hour=start_min // 60, minute=start_min % 60, second=0, microsecond=0
    )


def get_day_schedule(now: datetime, is_weekend_aware: bool = True) -> list[dict]:
    """Return all 10 windows for `now`'s Dhaka day, for the dashboard timeline.

    display_quality applies the weekend cap ONLY (no live news/ATR) — this is the
    static day plan used by the SessionTimeline and the Session 4 morning brief.
    Exactly one window is "active"; windows whose end has already passed are
    "done"; windows that start later today are "upcoming".

    Args:
        now: The moment to evaluate (converted to Dhaka if naive/non-Dhaka).
        is_weekend_aware: When False, display_quality equals base_quality (the
            weekend cap is ignored — useful for showing the un-capped baseline).
    """
    dhaka_now = _ensure_aware_dhaka(now)
    minute_of_day = dhaka_now.hour * 60 + dhaka_now.minute
    is_weekend = dhaka_now.weekday() >= 5
    ordered, wmap = _windows_for(dhaka_now)   # A2: EST vs EDT calibration

    schedule: list[dict] = []
    for name, start_min, end_min, base_quality in ordered:
        display_quality = base_quality
        if (
            is_weekend_aware
            and is_weekend
            and _QUALITY_TO_LEVEL[base_quality] > _WEEKEND_CAP_LEVEL
        ):
            display_quality = "YELLOW"

        if start_min <= minute_of_day < end_min:
            status = "active"
        elif end_min <= minute_of_day:
            status = "done"
        else:
            status = "upcoming"

        # Echo the calibration's own 'HH:MM' strings for display fidelity.
        start_str, end_str, _q = wmap[name]
        schedule.append(
            {
                "name": name,
                "start": start_str,
                "end": end_str,
                "base_quality": base_quality,
                "display_quality": display_quality,
                "status": status,
            }
        )
    return schedule


# ── Manual demo (python -m src.engine.session) ───────────────────────────────
if __name__ == "__main__":  # pragma: no cover
    import json
    import sys
    from datetime import date

    # Dhaka reason strings carry em-dashes; make Windows consoles UTF-8 safe.
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

    def _show(title: str, state: dict) -> None:
        print(f"\n=== {title} ===")
        print(json.dumps(state, indent=2, ensure_ascii=False))

    now_dhaka = datetime.now(_dhaka_tz())
    _show(f"NOW ({now_dhaka:%Y-%m-%d %H:%M} Dhaka)", get_session_state(now_dhaka))

    # A known GREEN window (London Core, 18:00 Dhaka) on a weekday for the forced demos.
    green_weekday = datetime(2026, 6, 24, 18, 0)  # 2026-06-24 is a Wednesday
    _show(
        "(a) Tier 1 news in 20 min  -> expect RED, news reason",
        get_session_state(green_weekday, next_tier1_minutes=20),
    )
    _show(
        "(b) ATR 85th pct on GREEN  -> expect one-level drop (YELLOW), ATR reason",
        get_session_state(green_weekday, atr_percentile=85),
    )
    green_saturday = datetime(2026, 6, 27, 18, 0)  # 2026-06-27 is a Saturday
    _show(
        "(c) Saturday on GREEN      -> expect YELLOW, weekend reason",
        get_session_state(green_saturday),
    )

    print(f"\n=== Day schedule for today ({date.today()}) ===")
    for w in get_day_schedule(now_dhaka):
        flag = {"active": ">>", "done": "  ", "upcoming": "  "}[w["status"]]
        print(
            f"{flag} {w['start']}-{w['end']:<5}  {w['name']:<18}  "
            f"base={w['base_quality']:<6} display={w['display_quality']:<6} {w['status']}"
        )


# ═════════════════════════════════════════════════════════════════════════════
# Spot-gold market hours (accuracy #7) — is the market PAXG tracks actually open?
# ═════════════════════════════════════════════════════════════════════════════
_HOLIDAY_DATES: frozenset[date] = frozenset(date.fromisoformat(d) for d in SPOT_GOLD_HOLIDAYS)
_GOLD_STEP = timedelta(minutes=5)          # reopen search granularity
_GOLD_SEARCH_LIMIT = timedelta(days=5)     # longest possible closure (holiday + weekend)


def _spot_gold_closed_reason(et: datetime) -> str | None:
    """Why spot gold is shut at ET-local ``et`` (``"weekend"`` / ``"holiday"`` /
    ``"daily break"``), or None when it is open. Pure."""
    wd, hour = et.weekday(), et.hour        # Mon=0 … Sun=6
    if (wd == 4 and hour >= SPOT_GOLD_CLOSE_HOUR_ET) or wd == 5 or (
        wd == 6 and hour < SPOT_GOLD_OPEN_HOUR_ET
    ):
        return "weekend"
    d = et.date()
    if d in _HOLIDAY_DATES and hour < SPOT_GOLD_OPEN_HOUR_ET:
        return "holiday"
    if (d + timedelta(days=1)) in _HOLIDAY_DATES and hour >= SPOT_GOLD_CLOSE_HOUR_ET:
        return "holiday"
    if SPOT_GOLD_CLOSE_HOUR_ET <= hour < SPOT_GOLD_OPEN_HOUR_ET:
        return "daily break"
    return None


def spot_gold_status(now: datetime) -> dict:
    """Spot-gold session state for ``now`` (naive = Dhaka-local, aware → converted).

    Returns ``{"open": bool, "reason": str | None, "reopens_at": datetime | None}``
    with ``reopens_at`` Dhaka-aware (first open instant, 5-min granularity). PAXG
    keeps trading through every one of these closures, so a closed status means the
    XAU price is drifting on a thin crypto book with no spot anchor. Pure.
    """
    dhaka_now = _ensure_aware_dhaka(now)
    et_tz = pytz.timezone(SPOT_GOLD_TZ)
    reason = _spot_gold_closed_reason(dhaka_now.astimezone(et_tz))
    if reason is None:
        return {"open": True, "reason": None, "reopens_at": None}
    probe = dhaka_now.replace(second=0, microsecond=0)
    probe -= timedelta(minutes=probe.minute % 5)
    limit = dhaka_now + _GOLD_SEARCH_LIMIT
    while probe < limit:
        probe += _GOLD_STEP
        if _spot_gold_closed_reason(probe.astimezone(et_tz)) is None:
            return {"open": False, "reason": reason, "reopens_at": probe}
    return {"open": False, "reason": reason, "reopens_at": None}

