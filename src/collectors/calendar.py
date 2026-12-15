"""ATLAS Module 1 (Session 5) — live economic calendar with hardcoded fallback.

Replaces the hardcoded ``config/events_2026.py`` as the PRIMARY calendar source
with a live economic-calendar feed (Forex Factory weekly JSON — CLAUDE.md §6),
while keeping the hardcoded list as an always-on safety net.

THE GUIDING PRINCIPLE — graceful degradation (CLAUDE.md §11): ATLAS must NEVER be
without a calendar. Live feed reachable and sane → use it (real forecasts /
actuals / confirmed times for THIS week). Feed down, malformed, empty, or
suspiciously thin → fall back silently to the hardcoded calendar. The cache is
seeded to the hardcoded list at import time, so the SYNC read interface works
immediately — before any fetch, and forever if the feed never succeeds.

The feed carries no ATLAS domain knowledge, so every live event is ENRICHED with
the §8 tier + directional encoding (BTC/XAU "if hot" reactions) before it lands
in the cache — downstream sees the EXACT same event schema as events_2026.py.

Two layers, same discipline as Sessions 1–4:

  LAYER A — pure, synchronous, network-free parse / enrich / merge functions.
            Hammered in tests/test_calendar.py with fixture JSON (no real feed).

  LAYER B — async fetch + module-level cache + refresh; SYNC reads over the cache
            (get_events_for_day / get_next_tier1_event) so the brain's existing
            synchronous flow is unchanged.

NAMING FOOTGUN: this file is ``src/collectors/calendar.py`` — it must NOT shadow
the stdlib ``calendar`` module. All imports are absolute (``from config import
events_2026``) and every date helper comes from ``datetime``, never stdlib
``calendar``.

Run the live + fallback demo with:  python -m src.collectors.calendar
"""
from __future__ import annotations

import logging
import re
from datetime import date, datetime, timedelta, tzinfo

import pytz

from config import events_2026, events_2027
from config.settings import (
    BROWSER_USER_AGENT,
    CALENDAR_COUNTRY_FILTER,
    CALENDAR_COUNTRY_LABELS,
    CALENDAR_FEED_URL,
    CALENDAR_FETCH_TIMEOUT,
    CALENDAR_MIN_EVENTS_SANITY,
    CALENDAR_REFRESH_MINUTES,
    DHAKA_TZ,
    TIER_1_KEYWORDS,
    TIER_2_KEYWORDS,
)

logger = logging.getLogger(__name__)

# Both tracked assets react to every US macro release (mirrors events_2026.py).
_AFFECTS_BOTH = ["BTCUSDT", "PAXGUSDT"]

# ── §8 directional encoding (the domain knowledge the feed LACKS) ─────────────
# Keyword families matched against a lowercased event title. "hot" = a hotter /
# stronger-than-forecast print. A future refinement is surprise-MAGNITUDE
# weighting (scaling conviction by how far actual beats forecast) — v1 only
# encodes the DIRECTION of each leg.
_INFLATION_KW = ("cpi", "pce", "ppi", "inflation")          # BTC↓ / XAU↑ (divergence)
_RATE_KW = ("federal funds", "fomc", "interest rate")       # hawkish = risk-off + USD up
_JOBS_KW = ("non-farm", "nonfarm", "payroll", "nfp", "unemployment", "employment")
_GROWTH_KW = ("gdp", "gross domestic")

# Short type code per family for the synthesized event_id (e.g. "CPI_2026_07_14").
# Ordered: more-specific families first (NFP before generic employment/JOBS).
_TYPE_CODE_MAP: tuple[tuple[tuple[str, ...], str], ...] = (
    (("cpi",), "CPI"),
    (("pce",), "PCE"),
    (("ppi",), "PPI"),
    (("non-farm", "nonfarm", "payroll", "nfp"), "NFP"),
    (("federal funds", "fomc", "interest rate"), "FOMC"),
    (("gdp", "gross domestic"), "GDP"),
    (("unemployment", "employment"), "JOBS"),
)


# ═════════════════════════════════════════════════════════════════════════════
# Time helpers (Dhaka-aware throughout — CLAUDE.md §2; mirror events_2026.py)
# ═════════════════════════════════════════════════════════════════════════════
def _dhaka_tz() -> tzinfo:
    """Return the Asia/Dhaka tzinfo (pytz is bundled — Windows-safe)."""
    return pytz.timezone(DHAKA_TZ)


def _now_dhaka() -> datetime:
    """Current Dhaka-aware time (CLAUDE.md §2 — always tz-aware)."""
    return datetime.now(_dhaka_tz())


def _parse(dt_str: str) -> datetime:
    """Parse a stored ISO datetime string into an aware datetime (+06:00)."""
    return datetime.fromisoformat(dt_str)


def _ensure_aware_dhaka(now: datetime) -> datetime:
    """Coerce ``now`` to an aware datetime in Dhaka time.

    Naive → assumed already Dhaka-local; aware → converted to Dhaka. Mirrors the
    convention in events_2026.py / session.py so all modules agree (CLAUDE.md §2).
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


# ═════════════════════════════════════════════════════════════════════════════
# LAYER A — pure parse / enrich / merge functions (no network, no clock)
# ═════════════════════════════════════════════════════════════════════════════
def parse_feed_entry(raw: dict) -> dict | None:
    """Normalize ONE raw feed entry, or return None to skip it.

    A raw Forex-Factory entry looks like::

        { "title": "Core CPI m/m", "country": "USD",
          "date": "2026-07-14T08:30:00-04:00", "impact": "High",
          "forecast": "0.3%", "previous": "0.2%", "actual": null }

    Filtering / parsing rules (None-safe — never raises on bad input):
      • country != CALENDAR_COUNTRY_FILTER ("USD") → None (ATLAS is US-macro only).
      • missing title or date → None.
      • date that won't parse, or parses to a NAIVE datetime (no offset to anchor
        it) → None.
      • otherwise: parse the ISO date (with its offset) → convert to Dhaka tz-aware.

    Returns a normalized PARTIAL dict (enrichment is a separate step)::

        { "name", "datetime_dhaka" (aware datetime), "raw_impact",
          "forecast", "previous", "actual" }
    """
    if not isinstance(raw, dict):
        return None
    country = raw.get("country")
    if str(country or "").strip().upper() not in CALENDAR_COUNTRY_LABELS:
        return None

    title = raw.get("title")
    date_str = raw.get("date")
    if not title or not date_str:
        return None

    try:
        dt = datetime.fromisoformat(str(date_str))
    except (ValueError, TypeError):
        return None
    if dt.tzinfo is None:
        # No offset to anchor the instant → can't safely place it on the Dhaka
        # clock. Skip rather than guess (all real feed rows carry an offset).
        return None

    return {
        "name": str(title),
        "datetime_dhaka": dt.astimezone(_dhaka_tz()),
        "raw_impact": raw.get("impact", ""),
        "forecast": raw.get("forecast"),
        "previous": raw.get("previous"),
        "actual": raw.get("actual"),
    }


def _kw_match(text: str, keywords: list[str]) -> bool:
    """True if any keyword is present on a WORD BOUNDARY (mirrors scorer._find_keywords).

    Raw substring matching fired short curated keywords like "war" inside "warehouse"
    / "wards", tiering an ordinary USD econ title as Tier 1 → a phantom RED session +
    STANDDOWN downstream. Word boundaries (\\b...\\b) stop that; multi-word keywords
    ("gdp advance", "federal funds rate") still match as contiguous phrases.
    """
    return any(re.search(rf"\b{re.escape(kw)}\b", text) for kw in keywords)


def classify_tier(title: str, raw_impact: str) -> int:
    """ATLAS event tier (1 / 2 / 3) for one event (CLAUDE.md §8).

    PRIMARY signal is a keyword match against the curated sets in settings — the
    Tier 1 set is specific (FOMC / rate decision, CPI, NFP / payrolls, PCE, GDP):
      • matches a TIER_1 keyword  → 1
      • matches a TIER_2 keyword  → 2
      • else fall back to the feed's own impact rating:
            "High"            → 2
            "Medium" / "Low"  → 3

    NOTE the documented edge: an UNRECOGNIZED High-impact event registers as Tier
    2 (notable, but NOT in the curated standdown set), never Tier 1 — only the
    curated keywords earn a Tier 1 standdown.
    """
    text = (title or "").lower()
    # Fed-speak / governor speeches are Tier 2 (CLAUDE.md §8), NOT the Tier-1 standdown
    # set — even though the title contains "fomc". Guard before the substring match.
    if "fomc member" in text or ("member" in text and "speak" in text):
        return 2
    # ADP is the PRIVATE-payrolls preview (Tier 2, §8), but its Forex Factory title
    # "ADP Non-Farm Employment Change" contains "non-farm" (a Tier-1 keyword). Guard to
    # Tier 2 so only the government NFP earns the Tier-1 standdown.
    if "adp" in text:
        return 2
    # GDP Advance is the Tier-1 growth print, but Forex Factory titles it "Advance GDP
    # q/q" (reversed) so the curated "gdp advance" keyword misses it — match order-robustly.
    if ("gdp" in text or "gross domestic" in text) and "advance" in text:
        return 1
    if _kw_match(text, TIER_1_KEYWORDS):
        return 1
    if _kw_match(text, TIER_2_KEYWORDS):
        return 2
    return 2 if (raw_impact or "").strip().lower() == "high" else 3


def derive_directional_bias(title: str) -> tuple[str, str]:
    """Encode the §8 directional reaction the feed can't carry.

    Returns ``(btc_dir_if_hot, xau_dir_if_hot)`` — each
    "bullish" | "bearish" | "mixed" — where "hot" = a hotter / stronger-than-
    forecast print:
      • Inflation (cpi / pce / ppi / inflation) → ("bearish", "bullish")  [DIVERGENCE]
      • Rate decision (federal funds / fomc / interest rate) → ("bearish", "bearish")
        (hawkish / higher = risk-off for BTC, USD-strength pressuring gold)
      • Jobs (non-farm / payroll / nfp / unemployment / employment) → ("bearish", "mixed")
        (strong jobs = hawkish for BTC; gold reaction genuinely mixed)
      • Growth (gdp / gross domestic) → ("mixed", "mixed")
      • anything unrecognized → ("mixed", "mixed")  (honest: no claimed edge)

    Inflation is checked FIRST so the exploitable BTC↓/XAU↑ divergence is never
    masked. Surprise-MAGNITUDE weighting (conviction scaled by the beat size) is a
    future refinement — v1 encodes direction only.
    """
    text = (title or "").lower()
    if any(kw in text for kw in _INFLATION_KW):
        return ("bearish", "bullish")
    if any(kw in text for kw in _RATE_KW):
        return ("bearish", "bearish")
    if any(kw in text for kw in _JOBS_KW):
        return ("bearish", "mixed")
    if any(kw in text for kw in _GROWTH_KW):
        # GDP Advance (strong growth) → BTC bullish / XAU bearish, matching events_2026.py.
        # Other GDP prints (Final/Prelim) stay direction-neutral.
        if "advance" in text:
            return ("bullish", "bearish")
        return ("mixed", "mixed")
    return ("mixed", "mixed")


def _event_type_code(title: str) -> str:
    """Short uppercase code for an event's family, used to synthesize event_id.

    Falls back to an alnum slug of the title (so unrecognized events still get a
    stable, collision-resistant id when paired with their date).
    """
    text = (title or "").lower()
    for keywords, code in _TYPE_CODE_MAP:
        if any(kw in text for kw in keywords):
            return code
    slug = re.sub(r"[^A-Za-z0-9]", "", title or "").upper()
    return slug[:8] or "EVENT"


def enrich_event(normalized: dict) -> dict:
    """Combine the Layer-A pieces into the FULL ATLAS event schema (events_2026.py).

    Produces the EXACT shape downstream already consumes, so the brain / brief are
    identical whether the source is live or hardcoded::

        { event_id, name, datetime_dhaka (ISO +06:00), tier,
          affects (["BTCUSDT","PAXGUSDT"]), btc_dir_if_hot, xau_dir_if_hot,
          forecast, previous, actual }

    ``actual`` is carried additively — the live feed populates it post-release; it
    is reserved for future surprise-aware logic (e.g. confirming the §8 reaction).
    """
    name = normalized["name"]
    dt = normalized["datetime_dhaka"]            # aware Dhaka datetime
    tier = classify_tier(name, normalized.get("raw_impact", ""))
    btc_dir, xau_dir = derive_directional_bias(name)
    type_code = _event_type_code(name)
    return {
        "event_id": f"{type_code}_{dt:%Y_%m_%d}",
        "name": name,
        "datetime_dhaka": dt.isoformat(),
        "tier": tier,
        "affects": list(_AFFECTS_BOTH),
        "btc_dir_if_hot": btc_dir,
        "xau_dir_if_hot": xau_dir,
        "forecast": normalized.get("forecast"),
        "previous": normalized.get("previous"),
        "actual": normalized.get("actual"),
    }


def current_week_range(now: datetime) -> tuple[datetime, datetime]:
    """The Mon 00:00:00 → Sun 23:59:59 (Dhaka) week CONTAINING ``now``.

    Used by the merge to decide which week the live feed owns. ``now`` is coerced
    Dhaka-aware (naive → Dhaka-local). Asia/Dhaka has no DST in 2026, so a fixed
    +06:00 offset is preserved across the .replace() calls.
    """
    now = _ensure_aware_dhaka(now)
    monday = now - timedelta(days=now.weekday())
    start = monday.replace(hour=0, minute=0, second=0, microsecond=0)
    end = (start + timedelta(days=6)).replace(
        hour=23, minute=59, second=59, microsecond=999999
    )
    return start, end


def merge_calendars(
    live_events: list[dict], hardcoded_events: list[dict], now: datetime
) -> list[dict]:
    """Week-split merge of live + hardcoded events (no fuzzy per-event matching).

    The rule, simple and dupe-free — **live owns THIS week, hardcoded is the
    FUTURE fallback**:
      • Take ALL live events (the feed is authoritative for the week it covers,
        with real forecasts / actuals / confirmed times).
      • Take hardcoded events dated strictly AFTER the current week's end (future
        weeks the "this-week" feed can't see).
      • DROP hardcoded events within (or before) the current week — live owns this
        week, so there are no stale past entries.
      • De-dup by event_id (a feed can emit a release twice — a revision row beside
        the original), then return the union sorted ascending by datetime.

    C3 EXCEPTION — Tier-1 coverage safety net. The sanity gate that activates "live"
    counts TOTAL rows, not Tier-1 coverage, so a feed returning only minor USD rows
    (PMI, jobless claims, confidence) would silently drop the week's hardcoded
    FOMC/CPI and with it the standdown. So a current-week hardcoded **Tier-1** is
    RETAINED on any day the live set contributes no Tier-1 (a union of Tier-1s that
    only ever adds caution). Non-Tier-1 current-week hardcoded rows are still dropped.
    """
    week_start, week_end = current_week_range(now)

    future_hardcoded = [
        e for e in hardcoded_events if _parse(e["datetime_dhaka"]) > week_end
    ]
    # C3: which calendar days does the live feed already cover with a Tier-1?
    live_tier1_days = {
        _parse(e["datetime_dhaka"]).date()
        for e in live_events
        if e.get("tier") == 1
    }
    retained_tier1 = [
        e
        for e in hardcoded_events
        if e.get("tier") == 1
        and week_start <= _parse(e["datetime_dhaka"]) <= week_end
        and _parse(e["datetime_dhaka"]).date() not in live_tier1_days
    ]
    merged = list(live_events) + future_hardcoded + retained_tier1
    # De-dup by event_id — a feed can emit the same release twice (revision + original),
    # and a live row can collide with a future-hardcoded one. Keep the LAST occurrence
    # (a later/revised row wins). Events without an event_id fall back to name@time so
    # genuinely distinct events are never wrongly merged.
    deduped: dict = {}
    for e in merged:
        key = e.get("event_id") or f"{e.get('name')}@{e.get('datetime_dhaka')}"
        deduped[key] = e
    return sorted(deduped.values(), key=lambda e: _parse(e["datetime_dhaka"]))


# ═════════════════════════════════════════════════════════════════════════════
# LAYER B — fetch, cache, refresh; SYNC reads over the cache
# ═════════════════════════════════════════════════════════════════════════════
# The cache is seeded to the HARDCODED list at import time. This is what makes the
# sync reads work immediately (before any fetch) and forever if the feed never
# succeeds — the safety net is the DEFAULT, the live feed is the enhancement.
# Every hardcoded year, oldest→newest (M4: add the next year's file here before the
# horizon tripwire in tests/test_calendar_horizon_guard.py fires).
_HARDCODED_EVENTS: list[dict] = sorted(
    [*events_2026.EVENTS_2026, *events_2027.EVENTS_2027],
    key=lambda e: _parse(e["datetime_dhaka"]),
)
_calendar_cache: list[dict] = list(_HARDCODED_EVENTS)

# Last refresh outcome — "live" once a sane feed merges in, "fallback" otherwise.
# Seeded "fallback" because the cache starts as the hardcoded list (before any fetch).
# Session 7 operational-truth seam: GET /api/health reports this so a calendar on the
# safety net is visible, not silent (CLAUDE.md §11).
_calendar_source: str = "fallback"


async def fetch_live_calendar() -> list[dict]:
    """Fetch + parse + enrich the live feed. Returns [] on ANY failure (never raises).

    httpx GET ``CALENDAR_FEED_URL`` (timeout CALENDAR_FETCH_TIMEOUT). On HTTP 200,
    every entry is run through parse_feed_entry (filter / normalize) then
    enrich_event (tier + §8 directions). Network error, non-200, bad JSON, or any
    exception → log a WARNING and return [] — this is the boundary that guarantees
    graceful degradation; the caller decides fallback vs. merge.
    """
    import httpx  # lazy import — keeps the pure layer network-free

    try:
        # P2: a browser-like UA — faireconomy/ForexFactory 403 the default python-httpx
        # agent, and a silent block degrades to the (C2/C3-risky) fallback.
        async with httpx.AsyncClient(
            timeout=CALENDAR_FETCH_TIMEOUT,
            headers={"User-Agent": BROWSER_USER_AGENT},
        ) as client:
            resp = await client.get(CALENDAR_FEED_URL)
        if resp.status_code != 200:
            logger.warning("calendar feed returned HTTP %s — treating as down", resp.status_code)
            return []
        raw_entries = resp.json()
    except Exception as exc:  # noqa: BLE001 — a failed fetch must never propagate
        # %r so empty-str network exceptions (httpx timeouts stringify to "") still
        # name their type — otherwise this line ends bare at the colon.
        logger.warning("calendar feed fetch failed: %r", exc)
        return []

    if not isinstance(raw_entries, list):
        logger.warning("calendar feed payload was not a list — treating as down")
        return []

    events: list[dict] = []
    for raw in raw_entries:
        try:
            normalized = parse_feed_entry(raw)
            if normalized is not None:
                events.append(enrich_event(normalized))
        except Exception as exc:  # noqa: BLE001 — one bad row never sinks the batch
            logger.warning("calendar: skipped a malformed feed entry: %s", exc)
    return events


async def refresh_calendar(now: datetime | None = None) -> str:
    """Refresh the cache from the live feed, falling back to hardcoded. Returns the source.

    Flow:
      live = await fetch_live_calendar()
      SANITY GATE — if fewer than CALENDAR_MIN_EVENTS_SANITY live events came back,
      treat the feed as failed: cache = hardcoded list, log FALLBACK, return
      "fallback". (Guards against an empty / truncated payload silently blanking
      the calendar.)
      Otherwise cache = merge_calendars(live, hardcoded, now); log LIVE active,
      return "live".

    The returned source string ("live" / "fallback") drives the verification demo
    and a future dashboard status pill. Never raises.
    """
    global _calendar_cache, _calendar_source
    if now is None:
        now = _now_dhaka()

    live = await fetch_live_calendar()
    if len(live) < CALENDAR_MIN_EVENTS_SANITY:
        _calendar_cache = list(_HARDCODED_EVENTS)
        _calendar_source = "fallback"
        logger.warning(
            "calendar: using FALLBACK (live feed returned %d events, need >= %d)",
            len(live), CALENDAR_MIN_EVENTS_SANITY,
        )
        return "fallback"

    _calendar_cache = merge_calendars(live, _HARDCODED_EVENTS, now)
    _calendar_source = "live"
    logger.info(
        "calendar: LIVE active (%d live events; %d total after merge)",
        len(live), len(_calendar_cache),
    )
    return "live"


def get_calendar_source() -> str:
    """Last refresh outcome: ``"live"`` or ``"fallback"`` (SYNC).

    The Session 7 operational-truth seam for GET /api/health. Reflects the most
    recent refresh_calendar() result, so a feed that goes down between the 30-min
    refreshes shows up honestly on the next refresh (CLAUDE.md §11).
    """
    return _calendar_source


def get_events_for_day(day: date | datetime) -> list[dict]:
    """All cached events on the given Dhaka calendar day, time-sorted (SYNC).

    Same signature / tz-aware behavior as events_2026.get_events_for_day, but over
    the live-or-fallback cache. Accepts a ``date`` or a (naive-Dhaka or aware)
    ``datetime``. This is what telegram.py calls — kept synchronous.
    """
    target = _to_dhaka_date(day)
    todays = [e for e in _calendar_cache if _parse(e["datetime_dhaka"]).date() == target]
    return sorted(todays, key=lambda e: _parse(e["datetime_dhaka"]))


def get_next_tier1_event(
    now: datetime | None = None,
) -> tuple[dict, int] | tuple[None, None]:
    """Soonest cached Tier 1 event strictly after ``now`` + minutes until (SYNC).

    Same signature / behavior as events_2026.get_next_tier1_event, but over the
    cache. ``now`` defaults to the current Dhaka time. Returns ``(None, None)``
    when no future Tier 1 event remains. This is what brain.py calls — kept
    synchronous so the brain's existing flow is unchanged.
    """
    if now is None:
        now = _now_dhaka()
    now = _ensure_aware_dhaka(now)

    future = [
        (e, _parse(e["datetime_dhaka"]))
        for e in _calendar_cache
        if e["tier"] == 1 and _parse(e["datetime_dhaka"]) > now
    ]
    if not future:
        return (None, None)

    event, dt = min(future, key=lambda pair: pair[1])
    minutes_until = int((dt - now).total_seconds() // 60)
    return (event, minutes_until)


def get_last_tier1_event(
    now: datetime | None = None,
) -> tuple[dict, int] | tuple[None, None]:
    """Most-recent cached Tier-1 event at/before ``now`` + minutes SINCE it (SYNC).

    The M1 post-release-blackout seam (mirrors get_next_tier1_event, but backwards):
    a just-released Tier-1 is invisible to the forward-only ``get_next_tier1_event``,
    so the stance had no post-print cool-off. Returns ``(None, None)`` when no past
    Tier-1 exists. Works on the hardcoded fallback too (no ``actual`` needed — unlike
    the surprise layer), so the blackout fires even without a computed surprise.
    """
    if now is None:
        now = _now_dhaka()
    now = _ensure_aware_dhaka(now)
    past = [
        (e, _parse(e["datetime_dhaka"]))
        for e in _calendar_cache
        if e["tier"] == 1 and _parse(e["datetime_dhaka"]) <= now
    ]
    if not past:
        return (None, None)
    event, dt = max(past, key=lambda pair: pair[1])
    minutes_since = int((now - dt).total_seconds() // 60)
    return (event, minutes_since)


# Accuracy #9 — actuals that arrived from BLS before the calendar feed carried them.
# Keyed "name|datetime_dhaka"; applied only where the feed's own actual is still empty,
# so the feed always wins once it catches up. Bounded: pruned to the last 64.
_actual_overrides: dict[str, str] = {}


def set_actual_override(key: str, actual: str) -> None:
    """Record a faster actual (BLS) for one release."""
    _actual_overrides[key] = actual
    while len(_actual_overrides) > 64:
        _actual_overrides.pop(next(iter(_actual_overrides)))


def _with_override(e: dict) -> dict:
    if e.get("actual") in (None, ""):
        key = f"{e.get('name')}|{e.get('datetime_dhaka')}"
        if key in _actual_overrides:
            return {**e, "actual": _actual_overrides[key], "actual_source": "BLS"}
    return e


def get_recent_released_events(
    now: datetime | None = None, within_minutes: int = 120
) -> list[dict]:
    """Cached events RELEASED in the last ``within_minutes`` that carry an ``actual``.

    The surprise layer's (T4) calendar seam: returns enriched events whose Dhaka
    datetime falls in ``[now - within_minutes, now]`` AND whose ``actual`` has been
    populated (the live feed fills it ~30 min post-release), sorted SOONEST-FIRST
    (most-recent release last). Mirrors get_events_for_day's cache access exactly.

    ``now`` defaults to the current Dhaka time and is coerced Dhaka-aware. On the
    hardcoded fallback this returns [] by construction — those events carry no
    ``actual`` key, so the actual-present guard filters them all out.
    """
    if now is None:
        now = _now_dhaka()
    now = _ensure_aware_dhaka(now)
    window_start = now - timedelta(minutes=within_minutes)

    released = [
        e
        for e in map(_with_override, _calendar_cache)
        if e.get("actual") not in (None, "")
        and window_start <= _parse(e["datetime_dhaka"]) <= now
    ]
    return sorted(released, key=lambda e: _parse(e["datetime_dhaka"]))


def calendar_horizon_exhausted(now: datetime | None = None) -> bool:
    """True when the cache holds NO event strictly after ``now`` (SYNC — audit C2).

    The whole schedule is in the past, so we can no longer confirm whether a Tier-1
    is imminent — an UNKNOWN-risk state that must never be treated as "genuinely
    quiet". Distinct from a quiet week (which still has future events). The hardcoded
    fallback ends 2026-12-23, so a run past that date with the live feed also down
    lands here; the orchestrator uses this to block a falsely-optimistic AGGRESSIVE
    and /api/health surfaces it. Empty cache → exhausted (nothing to confirm).
    """
    if now is None:
        now = _now_dhaka()
    now = _ensure_aware_dhaka(now)
    return not any(_parse(e["datetime_dhaka"]) > now for e in _calendar_cache)


def schedule_calendar_refresh(scheduler=None):
    """Arm an APScheduler job that calls refresh_calendar every CALENDAR_REFRESH_MINUTES.

    Returns the scheduler (NOT started — the caller starts it inside a running
    loop, like schedule_morning_brief). Pass an existing AsyncIOScheduler to share
    one with the rest of ATLAS, or omit it to get a fresh Dhaka-tz scheduler.

    STARTUP PRIMING: this only schedules the *periodic* refresh. To make the cache
    live BEFORE the first brief, the orchestrator should ``await refresh_calendar()``
    once at startup (the cache is hardcoded-fallback until that first await).
    """
    from apscheduler.schedulers.asyncio import AsyncIOScheduler
    from apscheduler.triggers.interval import IntervalTrigger

    tz = _dhaka_tz()
    if scheduler is None:
        scheduler = AsyncIOScheduler(timezone=tz)
    scheduler.add_job(
        refresh_calendar,
        trigger=IntervalTrigger(minutes=CALENDAR_REFRESH_MINUTES, timezone=tz),
        id="atlas_calendar_refresh",
        name="ATLAS Calendar Refresh",
        replace_existing=True,
        misfire_grace_time=600,  # tolerate a late wake-up (laptop asleep, etc.)
    )
    return scheduler


# ═════════════════════════════════════════════════════════════════════════════
# Manual live demo:  python -m src.collectors.calendar
# ═════════════════════════════════════════════════════════════════════════════
async def _demo() -> None:  # pragma: no cover — live network demo, not unit-tested
    """Await ONE real refresh, then print the source + what loaded.

    Proves both paths depending on the network: prints the returned source
    ("live" / "fallback"), how many events are cached, today's events, and the
    next Tier 1 with minutes-until — so a real upcoming CPI/PCE/NFP can be
    eyeballed for the right tier and the BTC↓ / XAU↑ enrichment.
    """
    now = _now_dhaka()
    source = await refresh_calendar(now)

    print(f"\n=== ATLAS CALENDAR @ {now:%Y-%m-%d %H:%M:%S} Dhaka ===")
    print(f"source         : {source.upper()}")
    print(f"events cached  : {len(_calendar_cache)}")

    todays = get_events_for_day(now)
    print(f"\ntoday's events ({len(todays)}):")
    if todays:
        for e in todays:
            print(
                f"   [T{e['tier']}] {_parse(e['datetime_dhaka']):%H:%M}  {e['name']}"
                f"   (BTC {e['btc_dir_if_hot']} / XAU {e['xau_dir_if_hot']} if hot)"
            )
    else:
        print("   none scheduled today")

    event, minutes = get_next_tier1_event(now)
    print("\nnext Tier 1:")
    if event is not None:
        hours, mins = divmod(max(0, minutes), 60)
        countdown = f"{hours}h {mins}m" if hours else f"{mins}m"
        print(
            f"   {event['name']}  in {countdown} ({minutes}m)\n"
            f"   when : {event['datetime_dhaka']}\n"
            f"   §8   : BTC {event['btc_dir_if_hot']} / XAU {event['xau_dir_if_hot']} if hot"
        )
    else:
        print("   none remaining in the calendar")


if __name__ == "__main__":  # pragma: no cover
    import asyncio
    import sys

    # Dhaka event names / arrows are UTF-8; make Windows consoles safe (stderr too,
    # for the LIVE/FALLBACK WARNING/INFO log lines).
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s - %(message)s",
    )
    # httpx logs each request URL at INFO; the calendar URL has no secrets, but keep
    # the demo output clean.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    try:
        asyncio.run(_demo())
    except KeyboardInterrupt:
        pass
