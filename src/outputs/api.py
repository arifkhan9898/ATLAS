"""ATLAS Module 6 (Session 7) — FastAPI + WebSocket server + orchestration.

This is where the six independently-proven modules become ONE running service: a
single asyncio process that concurrently runs the price WebSocket, the breaking-news
poll loop, the calendar refresh, and the morning-brief scheduler — all feeding ONE
shared ``AtlasState`` that FastAPI exposes over HTTP (JSON) and pushes over a
WebSocket every STATE_REBUILD_SECONDS. ``src/main.py`` launches it.

THE SINGLE-WRITER MODEL (the core correctness idea):
  • The price collector is the ONLY writer of its AssetState (Session 2).
  • The news monitor is the ONLY writer of its recent-store (Session 6).
  • ONE rebuild loop is the ONLY writer of the shared AtlasState: it READS the
    collectors via their sync interfaces, calls build_atlas_state (Session 3) to
    produce a COMPLETE new dict, and assigns it to the StateHolder in a single
    reference swap. Readers (HTTP GET, WS broadcast) only ever READ the holder.
  • Atomic reference assignment under asyncio means readers always see a whole dict.
    The held dict is NEVER mutated in place — always build new, then swap.

Two layers, same discipline as Sessions 1–6:

  LAYER A — pure / in-process helpers (StateHolder, ConnectionManager,
            assemble_health, the alert merge, readiness check). No network, no
            running server — hammered in tests/test_api.py.

  LAYER B — the FastAPI app: lifespan orchestration (startup ordering + clean
            lifecycle), the rebuild+broadcast heartbeat, and the routes. Tested
            in-process with FastAPI's TestClient (no real network/sockets).

ATLAS never executes trades (CLAUDE.md §2) — this serves *advice* only.

Run the whole service with:  python -m src.main
"""
from __future__ import annotations

import asyncio
import contextlib
import logging
from datetime import datetime, timedelta, tzinfo
from pathlib import Path

import pytz
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from config.settings import (
    JOURNAL_REPORT_DAYS,
    TELEGRAM_COMMANDS_ENABLED,
    ATR_SPIKE_PERCENTILE,
    BIAS_STRONG,
    BREAKING_STANDDOWN_MINUTES,
    BTC_SYMBOL,
    CORS_ORIGINS,
    DHAKA_TZ,
    FORCE_STANDDOWN_FILE,
    NEWS_FEED_WINDOW_MINUTES,
    NEWS_POLL_SECONDS,
    POST_EVENT_BLACKOUT_MINUTES,
    SERVED_STATE_MAX_AGE_SECONDS,
    STARTUP_READY_TIMEOUT,
    STATE_REBUILD_SECONDS,
    SURPRISE_RECENT_WINDOW_MINUTES,
    XAU_SPREAD_WIDE_BPS,
    XAU_SYMBOL,
)
from src.collectors.calendar import (
    calendar_horizon_exhausted,
    get_calendar_source,
    get_events_for_day,
    get_last_tier1_event,
    get_recent_released_events,
    refresh_calendar,
    schedule_calendar_refresh,
)
from src.collectors.derivatives import refresh_derivatives, schedule_derivatives_refresh
from src.collectors.gold_ref import refresh_gold_ref, schedule_gold_ref_refresh
from src.outputs.review import schedule_evening_review
from src.collectors.bls import schedule_bls_refresh
from src.collectors.enrichment import enrich_snapshots
from src.collectors.macro import get_macro_snapshot, refresh_all as refresh_macro, schedule_macro_refresh
from src.collectors.news import (
    get_feed_status,
    get_recent_alerts,
    poll_once,
)
from src.collectors.prices import PriceCollector
from src.engine.brain import _desk_volatility, build_atlas_state
from src.engine.session import get_day_schedule
from src.engine.surprise import compute_event_surprise
from src.outputs.discord import check_discord_config_loud
from src.outputs.outcome_log import build_outcome_report, maybe_record_prediction
from src.outputs.telegram import (
    check_and_send_event_reactions,
    check_and_send_pre_event,
    check_and_send_stance_change,
    check_telegram_config_loud,
    load_sent_pre_event_ids,
    maybe_send_catchup_brief,
    reaction_key,
    schedule_morning_brief,
)

logger = logging.getLogger(__name__)

# Built dashboard (Session 8). ``dashboard/dist`` exists only after ``npm run build``.
# When present, FastAPI serves the cockpit at "/" so the whole system runs from ONE
# process (python -m src.main). When absent (dev, or before a build), "/" falls back
# to the JSON index and the dashboard is run separately via Vite (:5173).
# api.py is src/outputs/api.py → parents[2] is the project root.
_DIST_DIR = Path(__file__).resolve().parents[2] / "dashboard" / "dist"
_DIST_INDEX = _DIST_DIR / "index.html"


# ═════════════════════════════════════════════════════════════════════════════
# Time helpers (Dhaka-aware throughout — CLAUDE.md §2; mirror the other modules)
# ═════════════════════════════════════════════════════════════════════════════
def _dhaka_tz() -> tzinfo:
    """Return the Asia/Dhaka tzinfo (pytz is bundled — Windows-safe)."""
    return pytz.timezone(DHAKA_TZ)


def _now_dhaka() -> datetime:
    """Current Dhaka-aware time (CLAUDE.md §2 — always tz-aware)."""
    return datetime.now(_dhaka_tz())


def _ensure_aware_dhaka(now: datetime) -> datetime:
    """Coerce ``now`` to an aware datetime in Dhaka time (naive → Dhaka-local)."""
    tz = _dhaka_tz()
    if now.tzinfo is None:
        return tz.localize(now)
    return now.astimezone(tz)


# ═════════════════════════════════════════════════════════════════════════════
# LAYER A — pure / in-process helpers (no network, no running server; tested hard)
# ═════════════════════════════════════════════════════════════════════════════
class StateHolder:
    """Holds the latest AtlasState behind the single-writer reference swap.

    Only the rebuild loop calls ``set``; every reader calls ``get``. There is no
    in-place mutation anywhere — a new complete dict is built and the reference is
    swapped atomically, so a reader always observes a whole, self-consistent state.
    """

    def __init__(self) -> None:
        self._state: dict | None = None
        self._last_set_at: datetime | None = None

    def set(self, state: dict) -> None:
        """Swap in a freshly-built AtlasState (single writer). Records the Dhaka time."""
        self._state = state
        self._last_set_at = _now_dhaka()

    def get(self) -> dict | None:
        """Return the current AtlasState (None until the first set())."""
        return self._state

    @property
    def last_set_at(self) -> datetime | None:
        """Dhaka-aware moment the last rebuild landed (None until first set())."""
        return self._last_set_at


class ConnectionManager:
    """Tracks active dashboard WebSocket clients and broadcasts state to them all.

    A client disconnecting mid-broadcast must not break the loop or starve the other
    clients, so ``broadcast`` isolates each send and prunes any client that errors.
    ``connect``/``disconnect`` only touch the tracking list — the route owns the
    accept()/close() handshake.
    """

    def __init__(self) -> None:
        self._clients: list = []

    def connect(self, websocket) -> None:
        """Register an already-accepted client."""
        self._clients.append(websocket)

    def disconnect(self, websocket) -> None:
        """Drop a client from tracking (idempotent — safe to call twice)."""
        if websocket in self._clients:
            self._clients.remove(websocket)

    @property
    def client_count(self) -> int:
        """Number of currently-tracked clients."""
        return len(self._clients)

    async def broadcast(self, state: dict) -> None:
        """Send ``state`` to every client; prune any that error mid-send.

        Iterates a copy of the client list (so pruning during iteration is safe),
        sends to each in isolation, and disconnects the failures AFTER the loop — one
        dead client never blocks delivery to the healthy ones (CLAUDE.md §11).
        """
        dead: list = []
        for websocket in list(self._clients):
            try:
                await websocket.send_json(state)
            except Exception:  # noqa: BLE001 — a broken client must not stop the rest
                dead.append(websocket)
        for websocket in dead:
            self.disconnect(websocket)


def served_state_age_seconds(
    last_set_at: datetime | None, now: datetime
) -> int | None:
    """Seconds since the last successful rebuild landed, or None if none ever has.

    Pure age of the held AtlasState (audit C1): the single freshness signal that
    distinguishes a live heartbeat from a wedged rebuild loop still serving the
    last-good state. Both args are coerced Dhaka-aware so naive inputs don't raise.
    """
    if last_set_at is None:
        return None
    return int(
        (_ensure_aware_dhaka(now) - _ensure_aware_dhaka(last_set_at)).total_seconds()
    )


def assemble_health(
    btc_snap: dict,
    xau_snap: dict,
    calendar_source: str,
    news_feed_status: dict,
    last_state_at: datetime | None,
    started_at: datetime | None,
    now: datetime,
    *,
    dashboard_clients: int = 0,
    state_max_age_seconds: int | None = None,
    calendar_exhausted: bool = False,
    telegram_ok: bool | None = None,
    discord_ok: bool | None = None,
) -> dict:
    """Pure operational-truth snapshot consumed by GET /api/health (CLAUDE.md §11).

    "degraded" when ANY of these is true (else "ok"):
      • a price snapshot is stale (frozen data must never read as healthy),
      • the calendar is on the hardcoded fallback (live feed down/thin),
      • any news feed is "down",
      • the SERVED state is older than ``state_max_age_seconds`` — audit C1: a wedged
        rebuild loop keeps serving the last-good state while prices stay live, so
        without this term health would falsely read "ok" over a frozen stance,
      • the calendar horizon is exhausted — audit C2: no forward events remain, so a
        LOW news-risk would be a falsely-"quiet" reading of unknown risk.

    All timing math (uptime, seconds-since) is derived from the passed-in datetimes,
    so the function is fully testable with synthetic inputs — no clock, no network.
    ``dashboard_clients`` is filled by the caller (the route passes
    manager.client_count); it defaults to 0 so unit tests need not supply it.
    ``state_max_age_seconds`` defaults to None (term OFF) so existing unit callers are
    unchanged — only the /api/health route wires in the real threshold.
    """
    now = _ensure_aware_dhaka(now)

    btc_stale = bool(btc_snap.get("is_stale", True))
    xau_stale = bool(xau_snap.get("is_stale", True))
    calendar_fallback = calendar_source == "fallback"
    any_feed_down = any(status == "down" for status in news_feed_status.values())

    uptime_seconds = (
        int((now - _ensure_aware_dhaka(started_at)).total_seconds())
        if started_at is not None
        else 0
    )

    seconds_since_state_update = served_state_age_seconds(last_state_at, now)
    if last_state_at is not None:
        last_state_update = _ensure_aware_dhaka(last_state_at).isoformat()
    else:
        last_state_update = None

    if state_max_age_seconds is None:
        state_stale = False
    elif seconds_since_state_update is None:
        state_stale = True   # never-built state is not fresh
    else:
        state_stale = seconds_since_state_update > state_max_age_seconds

    # AD6-7: a known-undeliverable Telegram (invalid creds) is a real operational
    # degradation of the primary alert channel. None (unchecked, e.g. dev/test) does
    # not degrade — only an explicit False does. Same rule for the Discord mirror:
    # §9 promises every alert on BOTH channels, so a dead mirror is a real loss.
    telegram_undeliverable = telegram_ok is False
    discord_misconfigured = discord_ok is False
    degraded = (
        btc_stale
        or xau_stale
        or calendar_fallback
        or any_feed_down
        or state_stale
        or calendar_exhausted
        or telegram_undeliverable
        or discord_misconfigured
    )

    return {
        "status": "degraded" if degraded else "ok",
        "uptime_seconds": uptime_seconds,
        "last_state_update": last_state_update,
        "seconds_since_state_update": seconds_since_state_update,
        "state_stale": state_stale,
        "prices": {
            "btc": {"price": btc_snap.get("price"), "is_stale": btc_stale},
            "xau": {"price": xau_snap.get("price"), "is_stale": xau_stale},
        },
        "calendar_source": calendar_source,
        "calendar_exhausted": calendar_exhausted,
        "news_feeds": dict(news_feed_status),
        "telegram_deliverable": telegram_ok,   # AD6-7: True / False / None (unchecked)
        "discord_configured": discord_ok,      # mirror channel, same tri-state
        "dashboard_clients": dashboard_clients,
        "now": now.isoformat(),
    }


def _breaking_item_to_alert(item: dict) -> dict:
    """Convert a dispatched breaking-news store item to a §5 ``{type, time, msg}`` alert.

    A 5/5 critical maps to DANGER, otherwise WARNING (breaking news is always at
    least a 4/5 — see ALERT_SCORE_MIN — so it never reads as INFO). The time is the
    headline's Dhaka publish time (falling back to when it was seen).
    """
    score = int(item.get("score", 0))
    headline = str(item.get("headline", "")).strip()
    source = str(item.get("source", "?"))
    when = item.get("published_dhaka") or item.get("seen_at")
    time_str = when.strftime("%H:%M") if isinstance(when, datetime) else "--:--"
    alert_type = "DANGER" if score >= 5 else "WARNING"
    # LC3: a DETECTED-but-undelivered event (both push channels down) still belongs on
    # the cockpit, honestly marked — so the trader isn't blind to it just because the
    # push failed. dispatched=True (delivered) shows the plain line.
    undelivered = item.get("alert_eligible") and not item.get("dispatched")
    suffix = " ⚠ UNDELIVERED — push channels down" if undelivered else ""
    return {
        "type": alert_type,
        "time": time_str,
        "msg": f"BREAKING [{score}/5] {headline} ({source}){suffix}",
    }


def merge_breaking_alerts(brain_alerts: list[dict], breaking_items: list[dict]) -> list[dict]:
    """Append live breaking-news alerts onto the brain's contextual feed (de-duped).

    The dashboard feed should show BOTH brain.py's own contextual alerts AND the
    real-time breaking-news alerts. brain.py stays untouched (CLAUDE.md §11) — this
    merge happens HERE in the orchestrator. ``breaking_items`` arrives newest-first
    from get_recent_alerts; each is converted and appended unless its ``msg`` already
    appears (de-duplicated by msg), so nothing is shown twice.
    """
    merged = list(brain_alerts)
    seen_msgs = {a.get("msg") for a in merged}
    for item in breaking_items:
        alert = _breaking_item_to_alert(item)
        if alert["msg"] in seen_msgs:
            continue
        seen_msgs.add(alert["msg"])
        merged.append(alert)
    return merged


def event_reaction_to_alert(reaction: dict) -> dict:
    """Convert a surprise reaction (surprise.compute_event_surprise) to a §5 alert.

    A SHOCK-level surprise is the desk's loudest scheduled signal → DANGER;
    everything else (BEAT / STRONG) → WARNING. The reaction's pre-built ``phrase``
    is the message and its Dhaka ``time`` (HH:MM) the alert time. Pure — mirrors
    _breaking_item_to_alert so it is unit-testable offline.
    """
    return {
        "type": "DANGER" if reaction["level"] == "SHOCK" else "WARNING",
        "time": reaction["time"],
        "msg": reaction["phrase"],
    }


def merge_event_reactions(alerts: list[dict], reactions: list[dict]) -> list[dict]:
    """Append surprise-reaction alerts onto the feed, de-duped by msg.

    Mirrors merge_breaking_alerts: each reaction becomes a §5 alert and is appended
    unless its ``msg`` already appears, so a reaction is never shown twice. brain.py
    stays untouched (CLAUDE.md §11) — this merge happens HERE in the orchestrator.
    """
    merged = list(alerts)
    seen_msgs = {a.get("msg") for a in merged}
    for reaction in reactions:
        alert = event_reaction_to_alert(reaction)
        if alert["msg"] in seen_msgs:
            continue
        seen_msgs.add(alert["msg"])
        merged.append(alert)
    return merged


# Stance conservatism order — a clamp may only RAISE the floor, never de-escalate.
_STANCE_RANK = {"AGGRESSIVE": 0, "CAUTIOUS": 1, "STANDDOWN": 2}


def _raise_stance_floor(state: dict, floor: str, reason: str) -> dict:
    """Raise ``state["stance"]`` to at least ``floor`` (never lowers it).

    The shared primitive behind the post-brain stance clamps (C2 / H1 / H2). If the
    current stance is already at/above ``floor`` in conservatism, nothing changes.
    When it raises to STANDDOWN it also sets ``standdown_active``/``standdown_reason``
    (which brain.py derives solely from stance == "STANDDOWN"), keeping the state
    self-consistent. Mutates + returns ``state`` (the orchestrator's fresh build).
    """
    if _STANCE_RANK.get(state.get("stance"), 0) < _STANCE_RANK[floor]:
        state["stance"] = floor
        state["stance_reason"] = reason
        if floor == "STANDDOWN":
            state["standdown_active"] = True
            state["standdown_reason"] = reason
    return state


def clamp_stance_for_breaking(
    state: dict, breaking_items: list[dict], now: datetime, standdown_minutes: int
) -> dict:
    """A live high-impact breaking alert must move the STANCE, not just sit in the feed.

    Audit H1: ``decide_stance`` never sees breaking news, so a score-5 "exchange
    hacked" DANGER could coexist with a top-line AGGRESSIVE + ``standdown_active:false``.
    Here in the orchestrator (brain.py stays pure) we clamp on the breaking items seen
    within ``standdown_minutes``:
      • any score >= 5 (DANGER) → STANDDOWN (do not trade into a live critical event),
      • else any score >= 4 (WARNING) → at least CAUTIOUS.
    Only raises the floor. Detection — not delivery — drives this, so a detected event
    still stands the desk down even if both push channels were down (audit LC3).
    """
    now = _ensure_aware_dhaka(now)
    cutoff = now - timedelta(minutes=standdown_minutes)
    scores = []
    for it in breaking_items:
        when = it.get("published_dhaka") or it.get("seen_at")
        if isinstance(when, datetime) and _ensure_aware_dhaka(when) >= cutoff:
            scores.append(int(it.get("score", 0)))
    top = max(scores, default=0)
    if top >= 5:
        _raise_stance_floor(
            state, "STANDDOWN",
            "Live critical breaking news (5/5) — stand down, do not trade into it",
        )
    elif top >= 4:
        _raise_stance_floor(
            state, "CAUTIOUS",
            "Live high-impact breaking news (4/5) — trade cautiously",
        )
    return state


def clamp_stance_for_post_release(
    state: dict, minutes_since_last_tier1: int | None, blackout_minutes: int
) -> dict:
    """Cap the stance at CAUTIOUS in the blackout window right AFTER a Tier-1 release.

    Audit M1: ``get_next_tier1_event`` is forward-only, so a JUST-released Tier-1 was
    invisible to the stance — a clean GREEN window immediately post-print could read
    AGGRESSIVE (the retail-noise whipsaw §8 warns against: "never trade the first 1-2
    candles post-release"). This is the GENERAL post-release cool-off (H2 is the
    specific SHOCK case). Escalate-only.
    """
    if (
        minutes_since_last_tier1 is not None
        and 0 <= minutes_since_last_tier1 <= blackout_minutes
    ):
        _raise_stance_floor(
            state, "CAUTIOUS",
            f"Tier-1 released {minutes_since_last_tier1}m ago — post-release blackout, "
            "wait for the 3rd candle",
        )
    return state


def clamp_stance_for_xau_only(
    state: dict, btc_strength: int, xau_strength: int, bias_strong: int
) -> dict:
    """Never let an XAU-only strong bias be the SOLE AGGRESSIVE trigger (audit M2).

    PAXG is a gold PROXY that can de-peg / carry a premium (thin-tape imbalance, a
    level shift while spot gold is flat) — a smooth premium move reads as a real
    price move on the price-based bias signals and alone could unlock rule-6
    AGGRESSIVE. With no spot-gold reference feed (v1 constraint), the conservative fix
    is to require BTC concurrence: an AGGRESSIVE reached on XAU strength while BTC is
    NOT strong is downgraded to CAUTIOUS. Graceful — BTC-driven / dual-asset
    AGGRESSIVE is untouched. Escalate-only.
    """
    if (
        state.get("stance") == "AGGRESSIVE"
        and xau_strength > bias_strong
        and btc_strength <= bias_strong
    ):
        _raise_stance_floor(
            state, "CAUTIOUS",
            "XAU-only strong bias on a proxy (PAXG) — needs BTC concurrence for "
            "AGGRESSIVE (possible de-peg/premium), trade cautiously",
        )
    return state


def assess_xau_liquidity(
    spread_bps: float | None, session_name: str, wide_bps: float
) -> dict:
    """Invariant #5: classify PAXG liquidity from the live bid/ask spread. Pure.

    ``status`` is THIN when the spread is wider than ``wide_bps``, NORMAL when not,
    UNKNOWN when there is no trustworthy quote (never a fabricated NORMAL).
    ``in_london`` says whether the current session window is a London one — gold's
    deep-liquidity hours — so the alert can say *why* it is thin.
    """
    in_london = "London" in (session_name or "")
    if spread_bps is None:
        status = "UNKNOWN"
    elif spread_bps > wide_bps:
        status = "THIN"
    else:
        status = "NORMAL"
    return {
        "status": status,
        "spread_bps": None if spread_bps is None else round(spread_bps, 2),
        "in_london": in_london,
    }


def clamp_stance_for_xau_spread(
    state: dict, liquidity: dict, xau_strength: int, bias_strong: int, now: datetime
) -> dict:
    """Invariant #5: a THIN gold book warns and stops an XAU-driven AGGRESSIVE.

    A wide PAXG spread is real slippage on the proxy (most often outside London). It
    always adds a WARNING alert naming the spread, and — when the AGGRESSIVE leans on a
    strong XAU bias — caps the stance at CAUTIOUS. A BTC-only AGGRESSIVE is untouched
    (the alert tells the trader to skip gold). Escalate-only.
    """
    if liquidity.get("status") != "THIN":
        return state
    where = "inside London" if liquidity.get("in_london") else "outside London"
    msg = (
        f"XAU spread wide — {liquidity['spread_bps']} bps ({where}): gold liquidity "
        "thin, expect slippage on PAXG — size down or skip XAU"
    )
    alerts = list(state.get("active_alerts", []))
    if msg not in {a.get("msg") for a in alerts}:
        alerts.append({"type": "WARNING", "time": f"{now:%H:%M}", "msg": msg})
    state["active_alerts"] = alerts
    if state.get("stance") == "AGGRESSIVE" and xau_strength > bias_strong:
        _raise_stance_floor(
            state, "CAUTIOUS",
            f"XAU spread {liquidity['spread_bps']} bps — thin gold book ({where}), "
            "no AGGRESSIVE on an XAU lean",
        )
    return state


def add_crowding_alert(alerts: list[dict], deriv: dict | None, now: datetime) -> list[dict]:
    """Append a WARNING when BTC derivatives positioning is crowded (accuracy #4). Pure."""
    if not deriv or deriv.get("crowding") not in ("LONGS", "SHORTS"):
        return alerts
    side = deriv["crowding"]
    detail = ", ".join(deriv.get("reasons") or [])
    risk = "long squeeze / flush risk" if side == "LONGS" else "short squeeze risk"
    msg = f"BTC crowded {side.lower()} ({detail}) — {risk}; don't chase that side"
    if msg in {a.get("msg") for a in alerts}:
        return alerts
    return [*alerts, {"type": "WARNING", "time": f"{now:%H:%M}", "msg": msg}]


def add_depeg_alert(alerts: list[dict], peg: dict | None, now: datetime) -> list[dict]:
    """Append a WARNING when PAXG has left its gold-futures baseline (accuracy #8). Pure."""
    if not peg or peg.get("status") != "DEPEG":
        return alerts
    msg = (f"PAXG off its gold peg: premium {peg['premium_pct']:+.2f}% vs GC=F "
           f"(normal {peg['baseline_pct']:+.2f}%) — a PAXG move is not a gold move; "
           f"don't trade XAU off PAXG until it re-converges")
    if msg in {a.get("msg") for a in alerts}:
        return alerts
    return [*alerts, {"type": "WARNING", "time": f"{now:%H:%M}", "msg": msg}]


def build_aggressive_checklist(state: dict) -> dict:
    """The conditions AGGRESSIVE needs, each ticked or not (accuracy #11). Pure.

    Turns "why am I CAUTIOUS?" into a visible list: the trader sees exactly which
    condition is missing. Advisory only — it never changes the stance. When every item
    is met but the stance is still not AGGRESSIVE, ``held_by`` carries the binding
    stance reason (one of the post-brain guards, e.g. spread or XAU-only).
    """
    btc = state.get("btc") or {}
    xau = state.get("xau") or {}
    vol = _desk_volatility(btc.get("atr_pct"), xau.get("atr_pct"))
    strong = [
        (name, state.get(f"{key}_bias"), state.get(f"{key}_bias_strength") or 0)
        for name, key in (("BTC", "btc"), ("XAU", "xau"))
    ]
    best = max(strong, key=lambda t: t[2] if t[1] in ("BULLISH", "BEARISH") else -1)
    has_strong = best[1] in ("BULLISH", "BEARISH") and best[2] > BIAS_STRONG
    stale = [n for n, snap in (("BTC", btc), ("XAU", xau)) if snap.get("is_stale")]
    danger = [a for a in state.get("active_alerts") or [] if a.get("type") == "DANGER"]
    minutes = state.get("next_event_minutes")
    items = [
        {"key": "session", "label": "Session GREEN", "ok": state.get("session_quality") == "GREEN",
         "detail": f"{state.get('session_name') or '—'} · {state.get('session_quality') or '—'}"},
        {"key": "news", "label": "No Tier-1 within 4h", "ok": state.get("news_risk_level") == "LOW",
         "detail": (f"{state.get('next_event_name')} in {minutes}m" if minutes is not None
                    else "none scheduled") + f" · risk {state.get('news_risk_level') or '—'}"},
        {"key": "volatility", "label": "Volatility normal",
         "ok": vol is None or vol <= ATR_SPIKE_PERCENTILE,
         "detail": "ATR n/a" if vol is None else f"ATR {vol:g}th pct (limit {ATR_SPIKE_PERCENTILE})"},
        {"key": "bias", "label": f"Strong bias (> {BIAS_STRONG})", "ok": has_strong,
         "detail": f"best {best[0]} {best[1] or '—'} {best[2]}"},
        {"key": "data", "label": "Live data", "ok": not stale,
         "detail": "all fresh" if not stale else f"{', '.join(stale)} stale"},
        {"key": "alerts", "label": "No DANGER alert", "ok": not danger,
         "detail": "clear" if not danger else danger[0].get("msg", "")[:80]},
        {"key": "standdown", "label": "No stand-down flag", "ok": not state.get("standdown_active"),
         "detail": state.get("standdown_reason") or "clear"},
    ]
    met = sum(1 for i in items if i["ok"])
    all_met = met == len(items)
    held_by = (state.get("stance_reason")
               if all_met and state.get("stance") != "AGGRESSIVE" else None)
    return {"items": items, "met": met, "total": len(items), "all_met": all_met,
            "held_by": held_by}


def clamp_stance_for_medium_news(state: dict) -> dict:
    """Cap AGGRESSIVE when the news-risk gauge already reads MEDIUM (audit L3).

    A Tier-1 at 91–240 min publishes ``news_risk_level="MEDIUM"`` (an elevated gauge
    shown to the trader) while ``decide_stance`` — which floors only at 30/90 min —
    still allowed AGGRESSIVE. That is the displayed-risk vs stance inconsistency L3
    flags. Aligning them: a MEDIUM news gauge caps the stance at CAUTIOUS (never size
    UP with a Tier-1 inside 4h). Escalate-only. (MEDIUM only ever comes from a Tier-1
    or the C2 exhaustion bump, both of which warrant caution.)
    """
    if state.get("news_risk_level") == "MEDIUM" and state.get("stance") == "AGGRESSIVE":
        _raise_stance_floor(
            state, "CAUTIOUS",
            "Tier-1 news within the session (risk MEDIUM) — reduce size, don't size up",
        )
    return state


def annotate_stance_divergence(state: dict, bias_strong: int) -> dict:
    """Flag a DIVERGENT dual-strong AGGRESSIVE in the reason string (audit L5).

    Rule 6 fires on ``max(strength) > BIAS_STRONG`` with no directional-agreement
    check, so BTC-bullish + XAU-bearish (both strong) reads "BTC & XAU biases strong"
    — which can be misread as mutual confirmation when the legs actually OPPOSE (§8
    exploits that divergence, but the wording shouldn't imply agreement). This appends
    an honest note; it never changes the stance. Pure — brain.py stays untouched.
    """
    if state.get("stance") != "AGGRESSIVE":
        return state
    btc_s = state.get("btc_bias_strength", 0)
    xau_s = state.get("xau_bias_strength", 0)
    if (
        btc_s > bias_strong
        and xau_s > bias_strong
        and {state.get("btc_bias"), state.get("xau_bias")} == {"BULLISH", "BEARISH"}
    ):
        state["stance_reason"] += (
            " — note: BTC & XAU biases DIVERGE (opposite directions), not mutual "
            "confirmation"
        )
    return state


def clamp_stance_for_surprise(state: dict, reactions: list[dict]) -> dict:
    """A released Tier-1 SHOCK surprise must not sit beside an AGGRESSIVE stance.

    Audit H2: ``event_reaction`` is computed after the stance is fixed, so a hot-CPI
    SHOCK (a directional post-print dump — CLAUDE.md §8 "never trade the first 1-2
    candles post-release") never downgraded the verdict. If any recent reaction is
    SHOCK, cap the stance at CAUTIOUS. ``reactions`` is already INLINE-filtered by the
    caller (L8: INLINE carries no edge). Only raises the floor.
    """
    if any(r.get("level") == "SHOCK" for r in reactions):
        _raise_stance_floor(
            state, "CAUTIOUS",
            "Tier-1 SHOCK surprise just released — post-print whipsaw, trade cautiously",
        )
    return state


def clamp_stance_for_override(state: dict, force_standdown: bool) -> dict:
    """Operator kill-switch (audit AD6-4): force STANDDOWN when the sentinel is active.

    ATLAS had no way for the trader to force a stand-down independent of the brain
    (a gut call, a broker outage, a headline the RSS set missed). This clamps the
    stance to STANDDOWN when the ``FORCE_STANDDOWN_FILE`` sentinel exists — read every
    rebuild, so it toggles live with no restart. Escalate-only (STANDDOWN is the top),
    so it can only ADD caution. ATLAS never trades (§2): this is advisory-only.
    """
    if force_standdown:
        _raise_stance_floor(
            state, "STANDDOWN",
            "Manual STANDDOWN override active (operator kill-switch) — stand aside",
        )
    return state


def build_source_health(
    calendar_source: str,
    calendar_exhausted: bool,
    feed_status: dict,
    telegram_ok: bool | None,
    discord_ok: bool | None = None,
) -> dict:
    """Per-source freshness the DASHBOARD can render (audit A1 / AD6-2 / D4.1).

    The operational truth already lives on /api/health, but the cockpit consumes only
    the WS AtlasState — so calendar/news/Telegram failures were invisible where the
    trader looks (a green "LIVE" pill above a fallback calendar / all-feeds-down /
    undeliverable Telegram). This additive field carries that truth onto the state so
    a compact health row can render it. Pure — mirrors the other merge/enrich seams.
      • ``calendar``   — "exhausted" (C2, worst) > "fallback" > "live".
      • ``news_feeds`` — down / total counts, so "N/M feeds down" distinguishes
                         "couldn't check" from "genuinely quiet".
      • ``telegram``   — True/False/None (None = not yet checked, e.g. dev/test).
      • ``discord``    — same tri-state for the MIRROR channel's webhook shape.
    """
    total = len(feed_status)
    down = sum(1 for s in feed_status.values() if s == "down")
    if calendar_exhausted:
        calendar = "exhausted"
    elif calendar_source == "fallback":
        calendar = "fallback"
    else:
        calendar = "live"
    return {
        "calendar": calendar,
        "news_feeds_down": down,
        "news_feeds_total": total,
        "telegram_deliverable": telegram_ok,
        "discord_configured": discord_ok,
    }


def clamp_stance_for_calendar_gap(state: dict, calendar_exhausted: bool) -> dict:
    """Never present a falsely-optimistic stance when the calendar horizon is gone.

    Audit C2: once the calendar cache holds no forward events, ``get_next_tier1_event``
    returns ``(None, None)`` → ``news_risk_level`` LOW → a GREEN strong-bias window can
    reach AGGRESSIVE — sizing up into a week that may contain an unlisted Tier-1. But
    an exhausted horizon is UNKNOWN risk, not "quiet". So when ``calendar_exhausted``:
      • raise the ``news_risk_level`` LOW floor to MEDIUM (never read as quiet), and
      • downgrade an AGGRESSIVE stance to CAUTIOUS with an honest reason.
    A stricter stance (CAUTIOUS/STANDDOWN) and an already-elevated news risk are left
    alone. Mutates + returns ``state`` — the orchestrator's fresh, not-yet-shared
    build — so brain.py stays pure (mirrors merge_breaking_alerts, CLAUDE.md §11).
    """
    if not calendar_exhausted:
        return state
    if state.get("news_risk_level") == "LOW":
        state["news_risk_level"] = "MEDIUM"
    if state.get("stance") == "AGGRESSIVE":
        state["stance"] = "CAUTIOUS"
        state["stance_reason"] = (
            "Calendar horizon exhausted — no forward events to confirm the window is "
            "clear of Tier-1 news; downgraded from AGGRESSIVE, trade cautiously"
        )
    return state


def build_today_events(
    events: list[dict], now: datetime, next_event_name: str | None
) -> list[dict]:
    """Transform calendar events into the dashboard's EventTimeline display shape.

    A SLOW, structural dashboard piece (like day_schedule) attached additively in
    the rebuild loop — brain.py stays pure (CLAUDE.md §11). Each ATLAS calendar
    event (events_2026.py / live-enriched schema) collapses to the minimal display
    dict the EventTimeline needs::

        { name, time ("HH:MM" Dhaka), tier, btc_dir, xau_dir, status }

    ``status`` is derived against ``now``:
      • "done"     — the event's Dhaka datetime is at/before now (already released).
      • "next"     — the soonest still-upcoming event whose name matches
                     ``next_event_name`` (the Tier-1 the brain is counting down to).
                     Only the FIRST match is flagged, so a duplicate name later in
                     the day stays "upcoming".
      • "upcoming" — every other still-future event.

    ``events`` is expected time-sorted (get_events_for_day guarantees it), so the
    first name match is also the soonest. None-safe: a missing direction falls back
    to "mixed" (honest — the §8 enrichment claims no edge it doesn't have).
    """
    now = _ensure_aware_dhaka(now)
    out: list[dict] = []
    next_assigned = False
    for ev in events:
        dt = _ensure_aware_dhaka(datetime.fromisoformat(ev["datetime_dhaka"]))
        if dt <= now:
            status = "done"
        elif (
            not next_assigned
            and next_event_name is not None
            and ev.get("name") == next_event_name
        ):
            status = "next"
            next_assigned = True
        else:
            status = "upcoming"
        out.append(
            {
                "name": ev.get("name"),
                "time": dt.strftime("%H:%M"),
                "tier": ev.get("tier"),
                "btc_dir": ev.get("btc_dir_if_hot", "mixed"),
                "xau_dir": ev.get("xau_dir_if_hot", "mixed"),
                "status": status,
            }
        )
    return out


def _both_symbols_ready(collector: PriceCollector) -> bool:
    """True when BOTH symbols return a real (non-zero) price and are NOT stale."""
    for symbol in (BTC_SYMBOL, XAU_SYMBOL):
        try:
            snap = collector.snapshot(symbol)
        except KeyError:
            return False
        if not snap.get("price") or snap.get("is_stale"):
            return False
    return True


async def wait_for_collector_ready(
    collector: PriceCollector, timeout: float, *, poll_interval: float = 0.5
) -> bool:
    """Poll the collector until BOTH symbols are live, or ``timeout`` seconds elapse.

    Returns True if both symbols reported a fresh price within the budget, else
    False — the caller proceeds anyway (an honest first state flagged "stale" beats
    hanging startup, CLAUDE.md §11). Uses the event loop's monotonic clock so it is
    independent of the wall clock / timezone.
    """
    loop = asyncio.get_event_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        if _both_symbols_ready(collector):
            return True
        await asyncio.sleep(poll_interval)
    return _both_symbols_ready(collector)


# ═════════════════════════════════════════════════════════════════════════════
# LAYER B — orchestration: the rebuild heartbeat + the background loops
# ═════════════════════════════════════════════════════════════════════════════
def _force_standdown_active() -> bool:
    """True when the operator kill-switch sentinel file exists (audit AD6-4).

    Read each rebuild; failure-isolated (a stat error is treated as "not forced" so a
    filesystem hiccup can never wedge the loop).
    """
    try:
        return Path(FORCE_STANDDOWN_FILE).exists()
    except Exception:  # noqa: BLE001 — a stat failure must not break the rebuild
        return False


def _build_current_state(app: FastAPI) -> dict:
    """Build ONE complete AtlasState from the live collectors + breaking-news feed.

    The single point where a new state is assembled: read both snapshots, call
    build_atlas_state (Session 3), then merge in the recent breaking-news alerts so
    the dashboard feed carries them too (brain.py untouched). dxy/us10y come from the
    optional macro collector (Yahoo / FRED) — None when unavailable or too old, which
    the dashboard renders cleanly as "—" (CLAUDE.md §6).
    """
    collector: PriceCollector = app.state.collector
    now = _now_dhaka()
    btc_snap, xau_snap = enrich_snapshots(
        collector.snapshot(BTC_SYMBOL), collector.snapshot(XAU_SYMBOL), now
    )
    macro = get_macro_snapshot(now)        # optional enrichment, fresh-gated
    state = build_atlas_state(now, btc_snap, xau_snap, dxy=macro["dxy"], us10y=macro["us10y"])
    state["macro_as_of"] = {"dxy": macro["dxy_as_of"], "us10y": macro["us10y_as_of"]}
    exhausted = calendar_horizon_exhausted(now)

    # ── C2: calendar-horizon guard. If the cache has no forward events, the stance
    #        derived a LOW news risk that is really UNKNOWN risk — never let that read
    #        as AGGRESSIVE/quiet. Clamp AFTER the (pure) brain, mirroring the merge
    #        seam so brain.py stays untouched. ──
    state = clamp_stance_for_calendar_gap(state, exhausted)

    breaking = get_recent_alerts(now, NEWS_FEED_WINDOW_MINUTES)
    state["active_alerts"] = merge_breaking_alerts(state["active_alerts"], breaking)

    # ── H1: a LIVE breaking alert must move the stance, not just append to the feed
    #        (else AGGRESSIVE could sit beside a DANGER). Detection drives it, so it
    #        holds even if both push channels were down. ──
    state = clamp_stance_for_breaking(state, breaking, now, BREAKING_STANDDOWN_MINUTES)

    # ── Additive dashboard enrichment (Session 8) ────────────────────────────
    # The dashboard needs two SLOWER structural pieces the fast AtlasState omits:
    # the full day's session windows and today's full event list. They're cheap,
    # deterministic, and already imported — computed HERE in the orchestrator so
    # brain.py stays pure (mirrors merge_breaking_alerts above, CLAUDE.md §11).
    # Flagged extensions, like cvd/is_stale from Session 2. The "active" window and
    # event statuses auto-advance every rebuild cycle — a free side effect.
    state["day_schedule"] = get_day_schedule(now)
    state["today_events"] = build_today_events(
        get_events_for_day(now), now, state["next_event_name"]
    )

    # ── Surprise-magnitude reactions (T4) ────────────────────────────────────
    # Recently-released events whose `actual` printed → SIGNED conviction reaction
    # (HOT CPI = BTC↓/XAU↑, COLD flips). INLINE prints carry no edge and are
    # dropped. Merged onto the alert feed + surfaced as `event_reaction` (most
    # recent; the list is soonest-first). Same additive seam as merge_breaking_alerts
    # — brain.py stays pure (CLAUDE.md §11).
    released = get_recent_released_events(now, SURPRISE_RECENT_WINDOW_MINUTES)
    reactions = [
        r for r in (compute_event_surprise(ev) for ev in released)
        if r and r["level"] != "INLINE"
    ]
    state["active_alerts"] = merge_event_reactions(state["active_alerts"], reactions)
    state["event_reaction"] = reactions[-1] if reactions else None
    state["event_reactions"] = reactions   # full list — drives the one-shot push

    # ── H2: a released Tier-1 SHOCK caps the stance at CAUTIOUS (post-print whipsaw). ──
    state = clamp_stance_for_surprise(state, reactions)

    # ── M1: general post-release blackout — a JUST-released Tier-1 (even without a
    #        computed surprise) caps the stance at CAUTIOUS through the retail-noise
    #        window. M2: PAXG is a proxy — an XAU-only strong bias can't alone be
    #        AGGRESSIVE (require BTC concurrence). Both escalate-only. ──
    state = clamp_stance_for_post_release(
        state, get_last_tier1_event(now)[1], POST_EVENT_BLACKOUT_MINUTES
    )
    state = clamp_stance_for_xau_only(
        state, state.get("btc_bias_strength", 0), state.get("xau_bias_strength", 0),
        BIAS_STRONG,
    )

    # ── Invariant #5: gold spread awareness — a THIN PAXG book (live bookTicker
    #        spread) warns and stops an XAU-driven AGGRESSIVE. Escalate-only. ──
    state["xau_liquidity"] = assess_xau_liquidity(
        xau_snap.get("spread_bps"), state.get("session_name", ""), XAU_SPREAD_WIDE_BPS
    )
    state = clamp_stance_for_xau_spread(
        state, state["xau_liquidity"], state.get("xau_bias_strength", 0), BIAS_STRONG, now
    )

    # ── Accuracy #4: crowded BTC derivatives positioning → a named WARNING. ──
    state["active_alerts"] = add_crowding_alert(
        state["active_alerts"], btc_snap.get("derivatives"), now
    )
    # ── Accuracy #8: PAXG off its gold peg → a named WARNING (only while spot is open —
    #    a closed market already publishes XAU NEUTRAL). ──
    if (state.get("xau_market") or {}).get("open", True):
        state["active_alerts"] = add_depeg_alert(state["active_alerts"], xau_snap.get("peg"), now)

    # ── L3: align the stance with the MEDIUM news gauge (no AGGRESSIVE with a Tier-1
    #        inside ~4h). L5: annotate a divergent dual-strong AGGRESSIVE honestly. ──
    state = clamp_stance_for_medium_news(state)
    state = annotate_stance_divergence(state, BIAS_STRONG)

    # ── AD6-4: operator kill-switch — the sentinel file forces STANDDOWN (read live,
    #        toggles with no restart). Applied LAST so it can override any verdict. ──
    state = clamp_stance_for_override(state, _force_standdown_active())

    # ── Accuracy #11: which AGGRESSIVE conditions are met (advisory, after every clamp
    #    so it explains the FINAL stance). ──
    state["aggressive_checklist"] = build_aggressive_checklist(state)

    # ── A1 / AD6-2 / D4.1: per-source health onto the state so the COCKPIT (which reads
    #        only the WS AtlasState, never /api/health) can show a fallback calendar /
    #        feeds-down / undeliverable Telegram — not just a green "LIVE" pill. ──
    state["source_health"] = build_source_health(
        calendar_source=get_calendar_source(),
        calendar_exhausted=exhausted,
        feed_status=get_feed_status(),
        telegram_ok=getattr(app.state, "telegram_ok", None),
        discord_ok=getattr(app.state, "discord_ok", None),
    )
    return state


async def _rebuild_loop(app: FastAPI) -> None:
    """The heartbeat — the ONLY writer of the shared AtlasState.

    Every STATE_REBUILD_SECONDS: build a COMPLETE new state, swap it into the holder
    (single reference assignment), and broadcast it to every WS client. One bad cycle
    is logged and skipped — it never kills the loop (CLAUDE.md §11). The first state
    is built synchronously at startup, so this loop sleeps FIRST: the next update
    lands one interval later, exactly what the dashboard expects as the heartbeat.
    """
    holder: StateHolder = app.state.holder
    manager: ConnectionManager = app.state.manager
    while True:
        try:
            await asyncio.sleep(STATE_REBUILD_SECONDS)
            state = _build_current_state(app)
            holder.set(state)              # single-writer swap — NEVER mutate in place
            await manager.broadcast(state)
            # §9 Type B: fire the pre-event warning once when a Tier-1 event nears
            # (dedup set persists on app.state). Inside the try → failure-isolated.
            await check_and_send_pre_event(app.state.sent_pre_event_ids)
            # LC1: push a stance-change alert on escalation toward caution — a trader
            # off the cockpit is otherwise never told the desk should stand down.
            app.state.last_stance = await check_and_send_stance_change(
                state["stance"], state, app.state.last_stance
            )
            # Outcome tracking: log one prediction per sample slot (observation only,
            # never raises) so the bias/stance can be graded against what price did.
            app.state.last_outcome_bucket = maybe_record_prediction(
                state, _now_dhaka(), app.state.last_outcome_bucket
            )
            # T4 follow-up: push each STRONG/SHOCK post-release read once.
            await check_and_send_event_reactions(
                state.get("event_reactions", []), app.state.sent_reaction_keys
            )
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — one bad rebuild must not kill the heartbeat
            logger.warning("rebuild cycle failed — continuing", exc_info=True)


async def _news_monitor_loop() -> None:
    """Periodic breaking-news polling (the store is silent-seeded once at startup).

    Mirrors news.run_monitor's loop body WITHOUT its leading silent seed: the lifespan
    already awaited poll_once(first_pass=True) synchronously (so the first state's feed
    is warm), and re-seeding here would mean a redundant startup fetch. Each cycle is
    failure-isolated — one bad poll is logged and the loop continues.
    """
    while True:
        try:
            await asyncio.sleep(NEWS_POLL_SECONDS)
            fired = await poll_once(first_pass=False)
            if fired:
                logger.warning("news: %d breaking alert(s) dispatched this cycle", len(fired))
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 — one bad cycle must not kill the monitor
            logger.warning("news: poll cycle error — continuing", exc_info=True)


def _silence_benign_proactor_errors(loop, context) -> None:
    """Swallow the benign Windows ProactorEventLoop connection-reset noise.

    On Windows, when a browser abruptly drops a WS/HTTP connection (TCP RST — every
    page reload, plus React StrictMode's mount/unmount/remount), asyncio's transport
    calls ``socket.shutdown()`` on an already-closed socket and the *default* handler
    logs a full "Exception in callback _call_connection_lost … ConnectionResetError:
    [WinError 10054]" traceback. The connection is already gone, so it is harmless —
    it escaped every app-level try/except precisely because it lives in asyncio's
    transport-teardown callback, not our code.

    Suppress ONLY ConnectionResetError; delegate everything else to the default
    handler so genuine loop errors still surface. This changes no control flow — the
    collector / news / WS paths log their own real failures independently.
    """
    exc = context.get("exception")
    if isinstance(exc, ConnectionResetError):
        return
    loop.default_exception_handler(context)


def _journal_state(app: FastAPI) -> tuple[dict | None, bool]:
    """(held AtlasState, fresh?) for the trade journal / Telegram /status. Fresh means
    built within SERVED_STATE_MAX_AGE_SECONDS — the same honesty gate /api/state uses,
    so a wedged rebuild loop is never stamped onto a trade as live context."""
    holder = app.state.holder
    state = holder.get()
    if state is None:
        return None, False
    age = served_state_age_seconds(holder.last_set_at, _now_dhaka())
    return state, age is not None and age <= SERVED_STATE_MAX_AGE_SECONDS


async def _shutdown_lifespan(app: FastAPI) -> None:
    """Cancel background tasks, stop the scheduler + collector, await cancellations.

    Idempotent and defensive (all reads via getattr) so it is safe on a FAILED,
    partial startup as well as on normal shutdown. Swallows CancelledError + any
    teardown error — nothing left dangling either way (CLAUDE.md §11).
    """
    logger.info("ATLAS service shutting down — cancelling background tasks…")
    collector = getattr(app.state, "collector", None)
    if collector is not None:
        collector.stop()
    tasks = getattr(app.state, "background_tasks", []) or []
    for task in tasks:
        task.cancel()
    scheduler = getattr(app.state, "scheduler", None)
    if scheduler is not None:
        with contextlib.suppress(Exception):
            scheduler.shutdown(wait=False)
    # Await every cancellation; swallow CancelledError + any teardown error.
    await asyncio.gather(*tasks, return_exceptions=True)
    logger.info("ATLAS service shutdown complete — no tasks left dangling.")


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI):
    """Own every background task's lifecycle: ordered startup, clean shutdown.

    STARTUP (before yield — the ORDER is the correctness): collector → ready-wait →
    calendar refresh → silent news seed → FIRST state built synchronously → one shared
    scheduler (calendar refresh + morning brief) → background loops (news + rebuild).
    The server only starts accepting connections AFTER a valid state exists, so
    /api/state and /ws never see None once it is up.

    TEST MODE: when ``app.state.testing`` is set, the heavy live startup is skipped
    entirely (no network) — tests pre-seed ``app.state.holder`` with a synthetic
    AtlasState. The singletons + routes still work, so the in-process TestClient is
    fully offline and deterministic.

    SHUTDOWN (after yield): cancel every background task, stop the scheduler, stop the
    collector, await the cancellations, and swallow CancelledError — nothing dangling.
    """
    # Singletons live on app.state — no module globals (CLAUDE.md §11). Tests may
    # pre-attach a holder/manager/collector before entering the TestClient context.
    if getattr(app.state, "holder", None) is None:
        app.state.holder = StateHolder()
    if getattr(app.state, "manager", None) is None:
        app.state.manager = ConnectionManager()
    app.state.started_at = _now_dhaka()
    app.state.background_tasks = []
    app.state.scheduler = None
    # §9 Type B dedup — warn each Tier-1 once. A6/LC5: seeded from the PERSISTED store
    # (past ids pruned), so a restart mid-warning-window doesn't re-send a warning.
    app.state.sent_pre_event_ids = load_sent_pre_event_ids(_now_dhaka())
    app.state.last_stance = None           # LC1: last stance pushed (None = don't alert yet)
    app.state.sent_reaction_keys = set()   # T4 follow-up: reactions already pushed
    app.state.last_outcome_bucket = None   # outcome tracking: last sample slot written

    # Quiet the benign Windows Proactor reset spam (page reloads / StrictMode churn)
    # without hiding real loop errors. Harmless on non-Windows loops too.
    with contextlib.suppress(RuntimeError):
        asyncio.get_running_loop().set_exception_handler(_silence_benign_proactor_errors)

    if getattr(app.state, "testing", False):
        # Offline test path — pre-seeded holder, no network, no loops, no scheduler.
        if getattr(app.state, "collector", None) is None:
            app.state.collector = None
        logger.info("ATLAS API in TEST mode — live startup skipped.")
        yield
        return

    # ── 1–8. STARTUP. Wrapped so a failure AFTER the collector task is created still
    #        tears everything down — the yield's finally alone only covers post-yield,
    #        so without this a throw in steps 6–8 would leak the price WS task.
    try:
        # ── 0. Telegram-cred sanity: LOUD startup check for the invalid-chat-id bug
        #       (CLAUDE.md invariant #8). Non-fatal — a misconfigured OUTPUT channel
        #       must not take down the price/dashboard service (§2/§11) — but the
        #       ERROR banner makes the otherwise-invisible silent-no-op impossible to
        #       miss. Result cached on app.state for the /api/health panel. ──
        app.state.telegram_ok = check_telegram_config_loud()
        # Same loud shape-check for the Discord MIRROR channel (webhook URL), so a
        # dead mirror is visible on the cockpit SOURCES row, not just in per-send logs.
        app.state.discord_ok = check_discord_config_loud()

        # ── 1–2. Collector: the ONLY writer of its AssetState; start streaming. ──
        app.state.collector = PriceCollector()
        collector_task = asyncio.create_task(app.state.collector.run(), name="atlas_prices")
        app.state.background_tasks.append(collector_task)

        # ── 3. Wait for both symbols live before building anything off a cold socket. ──
        ready = await wait_for_collector_ready(app.state.collector, STARTUP_READY_TIMEOUT)
        logger.info("Price collector ready=%s (BTC + PAXG seeded/live)", ready)

        # ── 4. One calendar refresh so events are live before the first build. ──
        source = await refresh_calendar(_now_dhaka())
        logger.info("Calendar refreshed at startup — source=%s", source.upper())

        # ── 5. Silent-seed the news store so poll one never alerts on the backlog and
        #       the first state's breaking-news feed is warm (Session 6 guarantee). ──
        await poll_once(first_pass=True)
        logger.info("News store silent-seeded (0 alerts on the backlog).")

        # ── 5b. Prime the OPTIONAL macro enrichment (DXY / US10Y). Bounded + isolated:
        #        a slow or dead Yahoo/FRED must never delay or break startup. ──
        try:
            await asyncio.wait_for(refresh_derivatives(), timeout=15)
        except Exception:  # noqa: BLE001 — optional enrichment
            logger.warning("derivatives prime failed — continuing without it")
        try:
            await asyncio.wait_for(
                refresh_gold_ref(lambda: app.state.collector.closes(XAU_SYMBOL)), timeout=15
            )
        except Exception:  # noqa: BLE001 — optional enrichment
            logger.warning("PAXG peg prime failed — continuing without it")
        try:
            await asyncio.wait_for(refresh_macro(), timeout=15)
        except Exception:  # noqa: BLE001 — optional source (CLAUDE.md §6)
            logger.warning("macro enrichment prime failed — continuing without it")

        # ── 6. Build the FIRST AtlasState synchronously → /api/state & /ws never see None. ──
        app.state.holder.set(_build_current_state(app))
        # Seed the LC1 baseline from the startup stance so the first REAL change is what
        # gets pushed (never an alert just for coming online).
        app.state.last_stance = app.state.holder.get()["stance"]
        # Silent-seed the reaction push: reactions already visible at boot were (or
        # should have been) pushed by the previous process — never re-push on restart.
        app.state.sent_reaction_keys = {
            reaction_key(r) for r in app.state.holder.get().get("event_reactions", [])
        }
        logger.info("First AtlasState built — server ready to serve.")

        # ── 7. ONE shared scheduler for BOTH periodic jobs (calendar + morning brief). ──
        scheduler = schedule_calendar_refresh()              # fresh Dhaka-tz scheduler…
        schedule_morning_brief(app.state.collector, scheduler)  # …both jobs on the same one
        schedule_macro_refresh(scheduler)                    # DXY 5m / US10Y 15m (optional)
        schedule_derivatives_refresh(scheduler)              # BTC funding / OI / L-S (5m)
        schedule_gold_ref_refresh(                           # PAXG vs GC=F peg (5m)
            scheduler, lambda: app.state.collector.closes(XAU_SYMBOL)
        )
        schedule_evening_review(scheduler)                   # 23:40 self-review digest
        schedule_bls_refresh(scheduler)                      # CPI/NFP actuals at release (idle otherwise)
        scheduler.start()
        app.state.scheduler = scheduler
        logger.info("Scheduler started — calendar refresh + 06:00 morning brief armed.")

        # ── A5: catch-up — if we booted AFTER 06:00 and no brief went out today
        #       (host was asleep past the misfire grace), send it now. Failure-isolated. ──
        with contextlib.suppress(Exception):
            await maybe_send_catchup_brief(app.state.collector)

        # ── 8. Remaining background loops (handles stored for clean shutdown). ──
        app.state.background_tasks.append(
            asyncio.create_task(_news_monitor_loop(), name="atlas_news")
        )
        app.state.background_tasks.append(
            asyncio.create_task(_rebuild_loop(app), name="atlas_rebuild")
        )
        logger.info("Background loops running — news monitor + rebuild heartbeat.")
        if TELEGRAM_COMMANDS_ENABLED:
            from src.outputs.telegram_commands import run_command_loop

            app.state.background_tasks.append(asyncio.create_task(
                run_command_loop(lambda: _journal_state(app)), name="atlas_tg_commands"))
    except BaseException:
        # Startup failed after tasks were created → tear them down, then re-raise so
        # uvicorn aborts cleanly (no dangling price WS task / scheduler).
        await _shutdown_lifespan(app)
        raise

    try:
        yield  # ── 9. server now accepts connections ──
    finally:
        # ── 10. Clean shutdown (cancel tasks, stop scheduler + collector). ──
        await _shutdown_lifespan(app)


async def _json_body(request: Request) -> dict:
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001 — empty / malformed body → treat as {}
        return {}
    return body if isinstance(body, dict) else {}


def _opt_float(value) -> float | None:
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if f > 0 else None


def _journal_reply(ok: bool, reply: dict) -> JSONResponse:
    """Journal action → JSON: the reply card as plain text (+ the card itself)."""
    from src.outputs.message_design import to_plain

    return JSONResponse(status_code=200 if ok else 400,
                        content={"ok": ok, "message": to_plain(reply),
                                 "headline": reply.get("headline")})


def create_app() -> FastAPI:
    """Construct the FastAPI app (routes + CORS + lifespan). Network-free at import.

    A factory so tests get isolated instances and main.py gets the served app. The
    lifespan does NOT run at construction — only when the app is actually served (or
    entered via TestClient), so importing this module touches no network.
    """
    app = FastAPI(
        title="ATLAS Trading Intelligence",
        version="0.7.0",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # ── Routes ────────────────────────────────────────────────────────────────
    @app.get("/")
    async def root():
        """Serve the built dashboard at "/" when present; else the JSON index.

        One-command mode (Session 8): after ``npm run build`` produces
        ``dashboard/dist``, the root returns the cockpit's index.html and the
        static mount below serves its assets — so ``python -m src.main`` serves the
        dashboard, the API, AND the WebSocket from one process. Without a build (dev
        with Vite on :5173), the root stays the advisory JSON index.

        Registered BEFORE the static mount, so this explicit route — and /api/*,
        /ws — always take precedence over the catch-all StaticFiles mount.
        """
        if _DIST_INDEX.is_file():
            return FileResponse(str(_DIST_INDEX))
        return JSONResponse(
            content={
                "service": "ATLAS Trading Intelligence",
                "advisory_only": True,  # ATLAS never executes trades (CLAUDE.md §2)
                "endpoints": {
                    "state": "/api/state",
                    "health": "/api/health",
                    "websocket": "/ws",
                },
                "dashboard": "run `npm run build` in dashboard/ to serve it here, "
                "or `npm run dev` for the Vite dev server (http://localhost:5173)",
            }
        )

    @app.get("/api/state")
    async def get_state(request: Request):
        """The full §5 AtlasState as JSON.

        503 if not warmed up yet (never built), OR — audit C1 — if the held state is
        stale: a wedged rebuild loop keeps the last-good dict indefinitely, so gating
        only on ``state is None`` would serve an old stance as current. When the state
        is older than SERVED_STATE_MAX_AGE_SECONDS we return 503 with the last-known
        content still attached but flagged ``stale_state:true`` — a consumer keying on
        the HTTP status stands down; one wanting a "last known" view still has it.
        """
        holder = request.app.state.holder
        state = holder.get()
        if state is None:
            return JSONResponse(status_code=503, content={"status": "warming_up"})
        age = served_state_age_seconds(holder.last_set_at, _now_dhaka())
        if age is not None and age > SERVED_STATE_MAX_AGE_SECONDS:
            return JSONResponse(
                status_code=503,
                content={**state, "stale_state": True, "seconds_since_state_update": age},
            )
        return JSONResponse(content=state)

    @app.get("/api/outcomes")
    async def get_outcomes(days: int = 14):
        """Accuracy report: graded stance/bias predictions over the last ``days`` (1–90).

        File reads run off the event loop so a large log never stalls the heartbeat.
        """
        days = max(1, min(90, days))
        return await asyncio.to_thread(build_outcome_report, _now_dhaka(), days)

    @app.get("/api/journal")
    async def get_journal(request: Request, days: int = JOURNAL_REPORT_DAYS):
        """Trade journal report: your closed trades vs ATLAS's bias/stance + open trades."""
        from src.outputs.journal_log import report_summary

        days = max(1, min(365, days))
        return await asyncio.to_thread(report_summary, _now_dhaka(), days)

    @app.post("/api/journal/trades")
    async def post_journal_open(request: Request):
        """Log a trade: {asset, side, entry?, sl?, tp?, note?}. entry defaults to the
        live ATLAS price (refused when stale)."""
        from src.outputs.journal_log import open_trade

        body = await _json_body(request)
        state, fresh = _journal_state(request.app)
        ok, reply = open_trade(str(body.get("asset", "")).lower(), str(body.get("side", "")).lower(),
                               _opt_float(body.get("entry")), _opt_float(body.get("sl")),
                               _opt_float(body.get("tp")), body.get("note") or None, state, fresh)
        return _journal_reply(ok, reply)

    @app.post("/api/journal/trades/{trade_id}/close")
    async def post_journal_close(trade_id: int, request: Request):
        """Close an open trade: {exit?, note?} (exit defaults to the live price)."""
        from src.outputs.journal_log import close_trade

        body = await _json_body(request)
        state, fresh = _journal_state(request.app)
        ok, reply = close_trade(trade_id, None, _opt_float(body.get("exit")),
                                body.get("note") or None, state, fresh)
        return _journal_reply(ok, reply)

    @app.post("/api/journal/trades/{trade_id}/cancel")
    async def post_journal_cancel(trade_id: int):
        from src.outputs.journal_log import cancel_trade

        return _journal_reply(*cancel_trade(trade_id))

    @app.get("/api/news-calibration")
    async def get_news_calibration(days: int = 30):
        """News-score calibration (accuracy #10): price move after headlines, per score."""
        from src.outputs.news_log import build_news_report

        days = max(1, min(90, days))
        return await asyncio.to_thread(build_news_report, _now_dhaka(), days)

    @app.get("/api/health")
    async def get_health(request: Request):
        """Operational truth: status, uptime, prices, calendar source, feed health."""
        app_state = request.app.state
        held = app_state.holder.get()
        # D3: report freshness from a LIVE collector snapshot, not the held state
        # (which can be up to STATE_REBUILD_SECONDS old). Fall back to held when no
        # collector exists (test mode) or a symbol is untracked.
        collector = getattr(app_state, "collector", None)
        if collector is not None:
            try:
                btc_snap = collector.snapshot(BTC_SYMBOL)
                xau_snap = collector.snapshot(XAU_SYMBOL)
            except KeyError:
                btc_snap = (held or {}).get("btc", {}) or {}
                xau_snap = (held or {}).get("xau", {}) or {}
        else:
            btc_snap = (held or {}).get("btc", {}) or {}
            xau_snap = (held or {}).get("xau", {}) or {}
        health = assemble_health(
            btc_snap=btc_snap,
            xau_snap=xau_snap,
            calendar_source=get_calendar_source(),
            news_feed_status=get_feed_status(),
            last_state_at=app_state.holder.last_set_at,
            started_at=getattr(app_state, "started_at", None),
            now=_now_dhaka(),
            dashboard_clients=app_state.manager.client_count,
            state_max_age_seconds=SERVED_STATE_MAX_AGE_SECONDS,   # C1: flag a wedged loop
            calendar_exhausted=calendar_horizon_exhausted(_now_dhaka()),  # C2
            telegram_ok=getattr(app_state, "telegram_ok", None),  # AD6-7
            discord_ok=getattr(app_state, "discord_ok", None),    # mirror channel
        )
        return JSONResponse(content=health)

    @app.websocket("/ws")
    async def ws_endpoint(websocket: WebSocket) -> None:
        """Read-only dashboard stream: send state on connect, then on every heartbeat.

        On connect, immediately send the current state (don't make the client wait a
        full cycle), then loop on receive to detect disconnect — the dashboard is
        read-only, so incoming frames are ignored / keep-alive. One client dropping
        never affects the others or the broadcast loop (the manager isolates sends).
        """
        manager: ConnectionManager = websocket.app.state.manager
        holder: StateHolder = websocket.app.state.holder
        await websocket.accept()
        try:
            # Send the current state BEFORE registering for broadcasts, so this
            # initial send can never overlap a concurrent rebuild-loop broadcast on the
            # same socket (ASGI sends are not concurrency-safe). The client joins the
            # broadcast set only AFTER its first frame is delivered — at worst it misses
            # one ~30s beat, which the next broadcast covers.
            state = holder.get()
            if state is not None:
                await websocket.send_json(state)
            manager.connect(websocket)
            while True:
                # Block until the client sends (ignored) or disconnects.
                await websocket.receive_text()
        except WebSocketDisconnect:
            manager.disconnect(websocket)
        except Exception:  # noqa: BLE001 — any client-side error just prunes this one
            manager.disconnect(websocket)
            with contextlib.suppress(Exception):
                await websocket.close()

    # ── Static dashboard mount (Session 8) ──────────────────────────────────────
    # Mounted LAST so the explicit /api/*, /ws, and "/" routes above win; this
    # catch-all only serves the built dashboard's asset files (/assets/...). Guarded
    # on dist/ existence so dev (no build) is unaffected — the API just serves JSON.
    # html=True gives SPA-style index fallback for unknown sub-paths.
    if _DIST_DIR.is_dir():
        app.mount("/", StaticFiles(directory=str(_DIST_DIR), html=True), name="dashboard")
        logger.info("Dashboard static mount active — serving %s at /", _DIST_DIR)

    return app


# Module-level app for uvicorn ("src.outputs.api:app") and main.py. Construction is
# network-free; the lifespan runs only when the app is served.
app = create_app()
