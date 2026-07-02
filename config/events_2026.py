"""ATLAS — hardcoded fallback economic calendar for 2026 (CLAUDE.md §6).

Used until Session 5 wires the live Forex Factory source. Covers the major,
market-moving US releases for the **remainder of 2026** (build date 2026-06-25):
FOMC decisions, CPI, PCE, NFP, GDP Advance, and PPI. Earlier-2026 events are
omitted because they have already passed as of the build date.

Schedule is pattern-based per the session prompt (CPI mid-month, NFP first
Friday, PCE last Friday, FOMC 8x/year, PPI ~1 day before CPI as the inflation
"preview" — CLAUDE.md §8). Dates land on weekdays; Dec PCE is shifted off the
Christmas holiday.

────────────────────────────────────────────────────────────────────────────
Dhaka time conversion (CLAUDE.md §7) — US Daylight Saving runs Mar 8–Nov 1 2026:
  • 8:30 AM ET release (most data):
        EDT (Jul–Oct)  → 18:30 Dhaka  (6:30 PM, same calendar day)
        EST (Nov–Dec)  → 19:30 Dhaka  (7:30 PM, same calendar day)
  • 2:00 PM ET FOMC decision:
        EDT  → 00:00 Dhaka  (12:00 AM, NEXT calendar day)
        EST  → 01:00 Dhaka  (01:00 AM, NEXT calendar day)
All datetimes below are stored as ISO strings carrying the +06:00 Dhaka offset
(timezone-aware per CLAUDE.md §2). event_id and the date in `name` reflect the
Dhaka calendar; for FOMC the underlying US meeting dates are noted in `name`.
────────────────────────────────────────────────────────────────────────────
"""
from __future__ import annotations

from datetime import date, datetime, tzinfo

import pytz

from config.settings import DHAKA_TZ

# Allowed direction values for the *_dir_if_hot fields.
_DIRECTIONS = ("bearish", "bullish", "mixed")

# Both tracked assets react to every macro release in this calendar.
_AFFECTS_BOTH = ["BTCUSDT", "PAXGUSDT"]


def _event(
    type_code: str,
    name: str,
    datetime_dhaka: str,
    tier: int,
    btc_dir_if_hot: str,
    xau_dir_if_hot: str,
    forecast: str | None = None,
    previous: str | None = None,
) -> dict:
    """Build one calendar event dict, guaranteeing every required key exists.

    event_id is derived as ``{TYPE}_{YYYY}_{MM}_{DD}`` from the Dhaka datetime,
    e.g. ``CPI_2026_07_14``.
    """
    dt = datetime.fromisoformat(datetime_dhaka)
    return {
        "event_id": f"{type_code}_{dt:%Y_%m_%d}",
        "name": name,
        "datetime_dhaka": datetime_dhaka,
        "tier": tier,
        "affects": list(_AFFECTS_BOTH),
        "btc_dir_if_hot": btc_dir_if_hot,
        "xau_dir_if_hot": xau_dir_if_hot,
        "forecast": forecast,
        "previous": previous,
    }


# ─────────────────────────────────────────────────────────────────────────────
# Directional impact when the release prints HOTTER / STRONGER than forecast
# (CLAUDE.md §8 directional table). For FOMC, "hot" = a hawkish surprise.
#   CPI / PCE / PPI (inflation) : BTC bearish, XAU bullish (inflation hedge)
#   NFP (strong jobs + wages)   : BTC bearish, XAU mixed
#   GDP Advance (strong growth) : BTC bullish (risk-on), XAU bearish (USD up)
#   FOMC (hawkish surprise)     : BTC bearish, XAU bearish (USD strength)
# ─────────────────────────────────────────────────────────────────────────────
EVENTS_2026: list[dict] = [
    # ── June (only the still-upcoming release as of 2026-06-25) ──
    _event("PCE", "US Core PCE Price Index (May)", "2026-06-26T18:30:00+06:00", 1, "bearish", "bullish"),

    # ── July ──
    # Audit L1: the Jun jobs report moves to Thu 07-02 — Fri 07-03 is the OBSERVED
    # Independence Day holiday (07-04 is a Saturday), so BLS releases a day early.
    _event("NFP", "US Non-Farm Payrolls (Jun)", "2026-07-02T18:30:00+06:00", 1, "bearish", "mixed"),
    _event("PPI", "US Producer Price Index (Jun)", "2026-07-13T18:30:00+06:00", 2, "bearish", "bullish"),
    _event("CPI", "US CPI Inflation Data (Jun)", "2026-07-14T18:30:00+06:00", 1, "bearish", "bullish"),
    _event("FOMC", "FOMC Rate Decision (Jul 28-29 meeting)", "2026-07-30T00:00:00+06:00", 1, "bearish", "bearish"),
    _event("GDP", "US GDP Advance (Q2)", "2026-07-30T18:30:00+06:00", 1, "bullish", "bearish"),
    _event("PCE", "US Core PCE Price Index (Jun)", "2026-07-31T18:30:00+06:00", 1, "bearish", "bullish"),

    # ── August (no FOMC, no GDP Advance) ──
    _event("NFP", "US Non-Farm Payrolls (Jul)", "2026-08-07T18:30:00+06:00", 1, "bearish", "mixed"),
    _event("PPI", "US Producer Price Index (Jul)", "2026-08-11T18:30:00+06:00", 2, "bearish", "bullish"),
    _event("CPI", "US CPI Inflation Data (Jul)", "2026-08-12T18:30:00+06:00", 1, "bearish", "bullish"),
    _event("PCE", "US Core PCE Price Index (Jul)", "2026-08-28T18:30:00+06:00", 1, "bearish", "bullish"),

    # ── September ──
    _event("NFP", "US Non-Farm Payrolls (Aug)", "2026-09-04T18:30:00+06:00", 1, "bearish", "mixed"),
    _event("PPI", "US Producer Price Index (Aug)", "2026-09-14T18:30:00+06:00", 2, "bearish", "bullish"),
    _event("CPI", "US CPI Inflation Data (Aug)", "2026-09-15T18:30:00+06:00", 1, "bearish", "bullish"),
    _event("FOMC", "FOMC Rate Decision (Sep 15-16 meeting)", "2026-09-17T00:00:00+06:00", 1, "bearish", "bearish"),
    _event("PCE", "US Core PCE Price Index (Aug)", "2026-09-25T18:30:00+06:00", 1, "bearish", "bullish"),

    # ── October ──
    _event("NFP", "US Non-Farm Payrolls (Sep)", "2026-10-02T18:30:00+06:00", 1, "bearish", "mixed"),
    _event("PPI", "US Producer Price Index (Sep)", "2026-10-13T18:30:00+06:00", 2, "bearish", "bullish"),
    _event("CPI", "US CPI Inflation Data (Sep)", "2026-10-14T18:30:00+06:00", 1, "bearish", "bullish"),
    _event("FOMC", "FOMC Rate Decision (Oct 27-28 meeting)", "2026-10-29T00:00:00+06:00", 1, "bearish", "bearish"),
    _event("GDP", "US GDP Advance (Q3)", "2026-10-29T18:30:00+06:00", 1, "bullish", "bearish"),
    _event("PCE", "US Core PCE Price Index (Sep)", "2026-10-30T18:30:00+06:00", 1, "bearish", "bullish"),

    # ── November (EST → 19:30 Dhaka; no FOMC) ──
    _event("NFP", "US Non-Farm Payrolls (Oct)", "2026-11-06T19:30:00+06:00", 1, "bearish", "mixed"),
    _event("PPI", "US Producer Price Index (Oct)", "2026-11-16T19:30:00+06:00", 2, "bearish", "bullish"),
    _event("CPI", "US CPI Inflation Data (Oct)", "2026-11-17T19:30:00+06:00", 1, "bearish", "bullish"),
    _event("PCE", "US Core PCE Price Index (Oct)", "2026-11-27T19:30:00+06:00", 1, "bearish", "bullish"),

    # ── December (EST; FOMC 2 PM EST → 01:00 Dhaka next day; PCE moved off Dec 25 Christmas) ──
    _event("NFP", "US Non-Farm Payrolls (Nov)", "2026-12-04T19:30:00+06:00", 1, "bearish", "mixed"),
    _event("FOMC", "FOMC Rate Decision (Dec 8-9 meeting)", "2026-12-10T01:00:00+06:00", 1, "bearish", "bearish"),
    _event("PPI", "US Producer Price Index (Nov)", "2026-12-14T19:30:00+06:00", 2, "bearish", "bullish"),
    _event("CPI", "US CPI Inflation Data (Nov)", "2026-12-15T19:30:00+06:00", 1, "bearish", "bullish"),
    _event("PCE", "US Core PCE Price Index (Nov)", "2026-12-23T19:30:00+06:00", 1, "bearish", "bullish"),
]


# ── Helpers ──────────────────────────────────────────────────────────────────
def _dhaka_tz() -> tzinfo:
    """Return the Asia/Dhaka tzinfo (pytz is bundled — Windows-safe)."""
    return pytz.timezone(DHAKA_TZ)


def _parse(dt_str: str) -> datetime:
    """Parse a stored ISO datetime string into an aware datetime (+06:00)."""
    return datetime.fromisoformat(dt_str)


def _ensure_aware_dhaka(now: datetime) -> datetime:
    """Coerce `now` to an aware datetime in Dhaka time.

    A naive datetime is assumed to already be Dhaka local; an aware datetime in
    any zone is converted to Dhaka. Never returns a naive datetime (CLAUDE.md §2).
    """
    tz = _dhaka_tz()
    if now.tzinfo is None:
        return tz.localize(now)
    return now.astimezone(tz)


def _to_dhaka_date(value: date | datetime) -> date:
    """Reduce a date / datetime to the Dhaka calendar date it falls on."""
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone(_dhaka_tz())
        return value.date()
    return value


def get_events_for_day(day: date | datetime) -> list[dict]:
    """Return all events occurring on the given Dhaka calendar day, time-sorted.

    Accepts a ``datetime.date`` or a (naive-Dhaka or aware) ``datetime``.
    """
    target = _to_dhaka_date(day)
    todays = [e for e in EVENTS_2026 if _parse(e["datetime_dhaka"]).date() == target]
    return sorted(todays, key=lambda e: _parse(e["datetime_dhaka"]))


def get_next_tier1_event(now: datetime | None = None) -> tuple[dict, int] | tuple[None, None]:
    """Return the soonest Tier 1 event strictly after `now`, and minutes until.

    `now` defaults to the current Dhaka time. Returns ``(None, None)`` when no
    future Tier 1 event remains in the calendar.
    """
    if now is None:
        now = datetime.now(_dhaka_tz())
    now = _ensure_aware_dhaka(now)

    future = [
        (e, _parse(e["datetime_dhaka"]))
        for e in EVENTS_2026
        if e["tier"] == 1 and _parse(e["datetime_dhaka"]) > now
    ]
    if not future:
        return (None, None)

    event, dt = min(future, key=lambda pair: pair[1])
    minutes_until = int((dt - now).total_seconds() // 60)
    return (event, minutes_until)
