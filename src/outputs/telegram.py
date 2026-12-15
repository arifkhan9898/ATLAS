"""ATLAS Module 7a (Session 4) — Telegram Morning Brief.

ONE message, sent at 06:00 Dhaka, that tells Arif what kind of trading day today
is: the day's POSTURE (the headline), the session plan with news BLACKOUTS laid
over it, the opening bias per asset, and a closing directive. It must read like a
calm human wrote it and be scannable in under 30 seconds (CLAUDE.md §9 Type A).

ATLAS never executes trades (CLAUDE.md §2) — this is a brief, not a signal.

Two layers, same discipline as Sessions 1–3:

  LAYER A — pure, synchronous, network-free formatting + derivation functions.
            They take plain inputs (today's events, a day schedule, an AtlasState)
            and return strings. Hammered in tests/test_telegram.py — no network.

  LAYER B — the async side: send_telegram_message (httpx POST, never raises),
            generate_and_send_brief (live snapshots → AtlasState → brief → send),
            and schedule_morning_brief (APScheduler cron at 06:00 Dhaka). The
            orchestrator (main.py, a later session) wires the scheduler for real.

This session builds Telegram only — Discord is Session 6, and only the Morning
Brief (Type A) ships here (Pre-Event / Breaking-News alerts come later).

Run the live send + scheduler demo with:  python -m src.outputs.telegram
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from pathlib import Path
from datetime import datetime, timedelta

import pytz

from src.collectors.calendar import (
    derive_directional_bias,
    get_events_for_day,
    get_next_tier1_event,
)
from config.settings import (
    BRIEF_RETRY_DELAY_SECONDS,
    BRIEF_SEND_MAX_ATTEMPTS,
    BTC_SYMBOL,
    DHAKA_TZ,
    EVENT_REACTION_PUSH_LEVELS,
    MORNING_BRIEF_HOUR,
    MORNING_BRIEF_LEAD_MINUTES,
    MORNING_BRIEF_MINUTE,
    POST_EVENT_BLACKOUT_MINUTES,
    PRE_EVENT_WARNING_MINUTES,
    SENT_PRE_EVENTS_PATH,
    STANDDOWN_MINUTES,
    TELEGRAM_API_BASE,
    TELEGRAM_TIMEOUT,
    XAU_SYMBOL,
    get_secret,
)
from src.engine.brain import build_atlas_state
from src.engine.session import get_day_schedule
from src.outputs.alert_log import read_alerts, record_alert
from src.outputs.discord import send_discord_message, validate_discord_config

logger = logging.getLogger(__name__)

# ── Display vocab (kept in lockstep with §5 / §7 / §8 values) ─────────────────
_TIER_EMOJI: dict[int, str] = {1: "🔴", 2: "🟠", 3: "🟡"}
_QUALITY_EMOJI: dict[str, str] = {"GREEN": "🟢", "YELLOW": "🟡", "RED": "🔴"}
_BIAS_EMOJI: dict[str, str] = {"BULLISH": "🟢", "BEARISH": "🔴", "NEUTRAL": "➡️"}
# "if hot" direction → arrow (CLAUDE.md §8 directional table).
_DIR_ARROW: dict[str, str] = {"bullish": "↑", "bearish": "↓", "mixed": "↔"}

# Inflation prints whose hot read drives the §8 BTC↓ / XAU↑ divergence.
_DIVERGENCE_KEYWORDS = ("cpi", "pce")

# A section divider (matches the §9 mock). Static template text — never escaped.
_DIVIDER = "━" * 20

# Time ranges use an en-dash; clause separators use a middle dot. Centralised so
# every line reads identically.
_RANGE = "–"   # en-dash, e.g. 18:00–19:00
_DOT = "·"     # middle dot, e.g. Bullish · above VWAP


# ═════════════════════════════════════════════════════════════════════════════
# Telegram credential validation — regression guard for the invalid-chat-id bug
# ═════════════════════════════════════════════════════════════════════════════
# CLAUDE.md DOMAIN INVARIANT #8: a Telegram chat id is a SHORT signed integer — a
# user/group id (~7–10 digits) or a supergroup/channel id like -100xxxxxxxxxx
# (~13–14 digits). Anything else — an alphanumeric bot token, a URL, the live 75-
# char blob in .env — is NOT a chat id, so every send silently no-ops and the 06:00
# brief never lands. It is INVISIBLE because send_telegram_message never raises
# (§11). These helpers make the misconfig LOUD instead of silently swallowing every
# alert, without coupling the (pure) validation to any I/O.
TELEGRAM_CHAT_ID_MAX_DIGITS = 20  # generous ceiling; real chat ids are <= ~14 digits


def is_valid_telegram_chat_id(chat_id) -> bool:
    """True iff ``chat_id`` has a Telegram chat-id shape: optional '-' then 1..MAX digits.

    Accepts int or str. Rejects None, empty/whitespace, non-numeric values (bot
    tokens, URLs), and absurdly long strings (the live bug: a 75-char value). Pure —
    no I/O, never raises.
    """
    if chat_id is None:
        return False
    s = str(chat_id).strip()
    if not s:
        return False
    body = s[1:] if s.startswith("-") else s
    return body.isdigit() and 1 <= len(body) <= TELEGRAM_CHAT_ID_MAX_DIGITS


def validate_telegram_config(*, token=..., chat_id=...) -> tuple[bool, str]:
    """Inspect the Telegram creds' SHAPE; return ``(ok, human-readable reason)``.

    Reads token / chat_id from settings.get_secret when the arg is left as the
    sentinel ``...`` (so it reflects the live .env); pass explicit values to test in
    isolation. Never raises — pure inspection for a loud startup log / health panel.
    """
    if token is ...:
        token = get_secret("TELEGRAM_BOT_TOKEN")
    if chat_id is ...:
        chat_id = get_secret("TELEGRAM_CHAT_ID")
    if not token:
        return False, "TELEGRAM_BOT_TOKEN is missing"
    if not chat_id:
        return False, "TELEGRAM_CHAT_ID is missing"
    if not is_valid_telegram_chat_id(chat_id):
        n = len(str(chat_id).strip())
        return False, (
            f"TELEGRAM_CHAT_ID is not a valid chat id (got {n} chars; a chat id is a "
            f"short signed integer of <= {TELEGRAM_CHAT_ID_MAX_DIGITS} digits). Every "
            "Telegram alert will silently no-op until this is corrected."
        )
    return True, "Telegram credentials look valid"


def assert_valid_telegram_chat_id(chat_id) -> None:
    """Fail FAST + LOUD: raise ``ValueError`` if ``chat_id`` is not a valid chat-id shape.

    The strict primitive behind the regression test and available to any caller that
    wants a hard failure rather than the graceful no-op default.
    """
    if not is_valid_telegram_chat_id(chat_id):
        got = len(str(chat_id).strip()) if chat_id is not None else 0
        raise ValueError(
            "Invalid TELEGRAM_CHAT_ID: expected a short signed integer "
            f"(<= {TELEGRAM_CHAT_ID_MAX_DIGITS} digits), got {got} chars. The bot "
            "cannot deliver — the 06:00 brief and every alert would silently no-op."
        )


def check_telegram_config_loud() -> bool:
    """Log Telegram-cred health at startup; return True iff creds can deliver.

    Non-fatal BY DESIGN (CLAUDE.md §2 / §11: a misconfigured OUTPUT channel must not
    take down the price + dashboard service). But it is UNMISSABLE — a multi-line
    ERROR banner — so the invisible silent-no-op bug (invariant #8) can never hide
    again. Callers wanting a hard stop use ``assert_valid_telegram_chat_id``.
    """
    ok, reason = validate_telegram_config()
    if ok:
        logger.info("Telegram config OK — %s", reason)
        return True
    bar = "!" * 68
    logger.error(
        "\n%s\n!! TELEGRAM MISCONFIGURED — ALERTS WILL SILENTLY NO-OP\n!! %s\n%s",
        bar, reason, bar,
    )
    return False


# ═════════════════════════════════════════════════════════════════════════════
# LAYER A — pure formatting + derivation
# ═════════════════════════════════════════════════════════════════════════════
def html_escape(text: str) -> str:
    """Escape the three HTML-significant characters for Telegram HTML parse mode.

    Applied to all DYNAMIC text (event names, bias reasons) before it enters the
    message; static template markers (emoji, dividers, labels) are safe as-is.
    ``&`` is escaped FIRST so already-escaped entities aren't double-escaped.
    """
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _parse_dhaka(dt_str: str) -> datetime:
    """Parse a stored ISO datetime (carries +06:00) into an aware datetime."""
    return datetime.fromisoformat(dt_str)


def _event_hhmm(event: dict) -> str:
    """Dhaka HH:MM of an event from its stored datetime string."""
    return _parse_dhaka(event["datetime_dhaka"]).strftime("%H:%M")


def _is_divergence_event(event: dict) -> bool:
    """True for a CPI/PCE-type print whose BTC and XAU reactions OPPOSE (§8).

    The exploitable divergence (hot → BTC down WHILE XAU up) only applies to the
    inflation family AND only when the two directions are genuinely opposed
    (one bullish, one bearish) — a "mixed" leg doesn't qualify.
    """
    name = str(event.get("name", "")).lower()
    if not any(kw in name for kw in _DIVERGENCE_KEYWORDS):
        return False
    legs = {event.get("btc_dir_if_hot"), event.get("xau_dir_if_hot")}
    return legs == {"bullish", "bearish"}


def derive_day_posture(todays_events: list[dict]) -> dict:
    """The headline: what KIND of day this is, from today's scheduled events.

    Driven by the count of Tier 1 events on the calendar today (NOT the live,
    instantaneous stance — this is the 06:00 outlook):

      • 2+ Tier 1   → "HIGH-ALERT DAY"  — multiple catalysts, trade light.
      • exactly 1   → "CAUTIOUS DAY"    — names the event, its time + blackout.
      • Tier 2/3 only → "NORMAL DAY"    — minor data, trade normally.
      • nothing     → "CLEAR DAY"       — no catalysts, trade green windows.

    Returns ``{"label", "emoji", "directive"}``. The directive is one or two
    plain sentences telling Arif how to play the day; any dynamic event name in
    it is HTML-escaped (the directive is rendered straight into the message).
    """
    events = todays_events or []
    tier1 = [e for e in events if e.get("tier") == 1]
    n1 = len(tier1)

    if n1 >= 2:
        return {
            "label": "HIGH-ALERT DAY",
            "emoji": "🔴",
            "directive": (
                f"{n1} high-impact events today — pick your spots, keep size "
                "light, and stand down through every blackout."
            ),
        }

    if n1 == 1:
        ev = tier1[0]
        when = _parse_dhaka(ev["datetime_dhaka"])
        b_start, b_end = compute_blackout_window(when)
        name = html_escape(ev["name"])
        return {
            "label": "CAUTIOUS DAY",
            "emoji": "🟠",
            "directive": (
                f"High-impact {name} at {when:%H:%M}. Trade the green windows "
                f"before it, then stand down through the blackout "
                f"({b_start}{_RANGE}{b_end})."
            ),
        }

    if events:
        name = html_escape(events[0]["name"])
        return {
            "label": "NORMAL DAY",
            "emoji": "🟡",
            "directive": (
                f"Only second-tier data today ({name}). Trade your green "
                "windows normally."
            ),
        }

    return {
        "label": "CLEAR DAY",
        "emoji": "🟢",
        "directive": "No scheduled catalysts. Trade your green windows normally.",
    }


def compute_blackout_window(event_dhaka_dt: datetime) -> tuple[str, str]:
    """Blackout span for one event as Dhaka ``(start_hhmm, end_hhmm)``.

    ``[event - STANDDOWN_MINUTES, event + POST_EVENT_BLACKOUT_MINUTES]`` — e.g. an
    18:30 event → ("18:00", "19:00"). The window is clamped to the event's own
    calendar day so a near-midnight event never wraps to a confusing previous/next
    day time (00:10 event → start clamps to "00:00", not "23:40").
    """
    start = event_dhaka_dt - timedelta(minutes=STANDDOWN_MINUTES)
    end = event_dhaka_dt + timedelta(minutes=POST_EVENT_BLACKOUT_MINUTES)

    day_start = event_dhaka_dt.replace(hour=0, minute=0, second=0, microsecond=0)
    day_end = event_dhaka_dt.replace(hour=23, minute=59, second=0, microsecond=0)
    start = max(start, day_start)
    end = min(end, day_end)
    return start.strftime("%H:%M"), end.strftime("%H:%M")


def format_event_line(event: dict) -> str:
    """One calendar event: time, name, the directional note, and (Tier 1) blackout.

        🔴 18:30  US Core PCE Price Index (May)
            BTC ↓ if hot · XAU ↑ if hot (divergence)
            Blackout 18:00–19:00

    The "(divergence)" tag is added only for CPI/PCE-type events whose BTC/XAU
    reactions oppose (§8). Only Tier 1 events carry the blackout line.
    """
    when = _event_hhmm(event)
    tier = event.get("tier", 3)
    emoji = _TIER_EMOJI.get(tier, "⚪")
    name = html_escape(event["name"])

    btc_arrow = _DIR_ARROW.get(event.get("btc_dir_if_hot"), "↔")
    xau_arrow = _DIR_ARROW.get(event.get("xau_dir_if_hot"), "↔")
    note = f"BTC {btc_arrow} if hot {_DOT} XAU {xau_arrow} if hot"
    if _is_divergence_event(event):
        note += " (divergence)"

    lines = [f"{emoji} {when}  {name}", f"    {note}"]
    if tier == 1:
        b_start, b_end = compute_blackout_window(_parse_dhaka(event["datetime_dhaka"]))
        lines.append(f"    Blackout {b_start}{_RANGE}{b_end}")
    return "\n".join(lines)


def format_session_plan(day_schedule: list[dict], todays_events: list[dict]) -> str:
    """Today's tradeable windows (Dhaka), greens led, with blackouts overlaid.

    Leads with the GREEN windows (the ones he'll actually trade, with their
    times), lists the YELLOW windows compactly by name, and omits the dead RED
    zones (00:00–06:00, 23:00–00:00) to cut noise. ``display_quality`` is used so
    the weekend cap (GREEN→YELLOW) is already reflected. A 🔴 BLACKOUT line is
    appended for each Tier 1 event, labelled with the event name.
    """
    greens = [w for w in day_schedule if w["display_quality"] == "GREEN"]
    yellows = [w for w in day_schedule if w["display_quality"] == "YELLOW"]
    # RED windows (the dead zones) are intentionally omitted.

    lines: list[str] = []
    if greens:
        listed = ", ".join(
            f"{w['name']} {w['start']}{_RANGE}{w['end']}" for w in greens
        )
        lines.append(f"{_QUALITY_EMOJI['GREEN']} Best windows: {listed}")
    else:
        # Weekend / forced-down day — no greens to lead with; say so plainly.
        lines.append(
            f"{_QUALITY_EMOJI['GREEN']} No green windows today — thin liquidity, keep size light"
        )
    if yellows:
        names = ", ".join(w["name"] for w in yellows)
        lines.append(f"{_QUALITY_EMOJI['YELLOW']} Also open: {names}")

    for ev in todays_events or []:
        if ev.get("tier") == 1:
            b_start, b_end = compute_blackout_window(_parse_dhaka(ev["datetime_dhaka"]))
            name = html_escape(ev["name"])
            lines.append(
                f"{_QUALITY_EMOJI['RED']} BLACKOUT {b_start}{_RANGE}{b_end} — {name}"
            )
    return "\n".join(lines)


def format_bias_line(
    asset_label: str,
    bias: str,
    strength: int,
    reason: str,
    is_stale: bool = False,
) -> str:
    """One opening-bias line: ``BTC  🟢 Bullish (68) · above VWAP``.

    Emoji from bias (BULLISH🟢 / BEARISH🔴 / NEUTRAL➡️). The strength number is
    shown only for a directional lean (it's the conviction; NEUTRAL has none).
    The reason is trimmed to its FIRST clause — the brief wants the gist, not the
    full sentence. A stale snapshot appends "· data stale" so a frozen read is
    never mistaken for live.
    """
    emoji = _BIAS_EMOJI.get(bias, "➡️")
    word = bias.title()  # "BULLISH" → "Bullish"

    head = f"{asset_label}  {emoji} {word}"
    if bias in ("BULLISH", "BEARISH"):
        head += f" ({strength})"

    clause = (reason or "").split(",")[0].strip()
    if clause:
        # Lower-case just the first character for the calm, mid-sentence read
        # ("Above VWAP" → "above VWAP"); acronyms like VWAP are untouched.
        clause = clause[:1].lower() + clause[1:]
        head += f" {_DOT} {html_escape(clause)}"
    if is_stale:
        head += f" {_DOT} data stale"
    return head


def _best_windows_phrase(day_schedule: list[dict]) -> str:
    """Name the day's leading green windows for the bottom line (up to two)."""
    greens = [w["name"] for w in day_schedule if w["display_quality"] == "GREEN"]
    if not greens:
        return "No green windows today"
    if len(greens) == 1:
        return f"Best window: {greens[0]}"
    return f"Best windows: {greens[0]} and {greens[1]}"


def _bottom_line(day_schedule: list[dict], todays_events: list[dict]) -> str:
    """Closing directive: best windows + news risk + the dashboard reminder."""
    windows = _best_windows_phrase(day_schedule)
    tier1 = [e for e in (todays_events or []) if e.get("tier") == 1]
    if tier1:
        plural = "s" if len(tier1) > 1 else ""
        news = f"Respect the {len(tier1)} blackout{plural} above."
    else:
        news = "No high-impact news to dodge."
    return f"{windows}. {news} Check the dashboard before every entry."


def format_morning_brief(
    atlas_state: dict,
    day_schedule: list[dict],
    todays_events: list[dict],
) -> str:
    """Assemble the whole §9 Type A brief (Telegram HTML parse mode).

    Order: title + date → day posture → today's events → session plan → opening
    bias (explicitly captioned "06:00 — will evolve" so a starting read is never
    taken as a fixed call) → bottom line. Stale snapshots are flagged on their
    bias line. None-safe: an empty event list renders the "None scheduled" line.
    """
    when = _parse_dhaka(atlas_state["last_updated"])
    posture = derive_day_posture(todays_events)
    # Audit P1: stamp the ACTUAL build/send time (from the state), not a fixed "06:00" —
    # so a misfire-grace late brief reads honestly (e.g. "06:41 — will evolve"). For a
    # normal on-time send this is ~"06:00".
    brief_time = f"{when:%H:%M}"

    btc = atlas_state.get("btc", {})
    xau = atlas_state.get("xau", {})

    lines: list[str] = [
        "🌅 <b>ATLAS MORNING BRIEF</b>",
        f"{when:%A} {_DOT} {when:%d %b %Y} {_DOT} Dhaka",
        "",
        _DIVIDER,
        f"{posture['emoji']} <b>{posture['label']}</b>",
        posture["directive"],
        _DIVIDER,
        "",
        "📅 <b>TODAY'S EVENTS</b>",
    ]

    if todays_events:
        lines.extend(format_event_line(ev) for ev in todays_events)
    else:
        lines.append("None scheduled — no high-impact catalysts.")

    lines += [
        "",
        "⚡ <b>SESSION PLAN (Dhaka)</b>",
        format_session_plan(day_schedule, todays_events),
        "",
        f"📊 <b>OPENING BIAS ({brief_time} — will evolve)</b>",
        format_bias_line(
            "BTC",
            atlas_state["btc_bias"],
            atlas_state["btc_bias_strength"],
            atlas_state["btc_bias_reason"],
            is_stale=bool(btc.get("is_stale")),
        ),
        format_bias_line(
            "XAU",
            atlas_state["xau_bias"],
            atlas_state["xau_bias_strength"],
            atlas_state["xau_bias_reason"],
            is_stale=bool(xau.get("is_stale")),
        ),
        "",
        _DIVIDER,
        "📌 <b>BOTTOM LINE</b>",
        _bottom_line(day_schedule, todays_events),
    ]
    return "\n".join(lines)


# ═════════════════════════════════════════════════════════════════════════════
# LAYER B — send, generate, schedule
# ═════════════════════════════════════════════════════════════════════════════
def _dhaka_now() -> datetime:
    """Current Dhaka-aware time (CLAUDE.md §2 — always tz-aware)."""
    return datetime.now(pytz.timezone(DHAKA_TZ))


async def send_telegram_message(text: str, *, label: str = "message") -> bool:
    """POST one HTML message to the Telegram Bot API. Never raises.

    Reads the token / chat id via settings.get_secret at call time; if either is
    missing it logs and no-ops (returns False) so a send without credentials
    degrades gracefully. Any network / HTTP error is caught, logged as a WARNING,
    and returns False — a failed send must never crash the caller.

    ``label`` names the message type in the log lines so this SINGLE generic sender
    reads honestly for every caller (e.g. "Morning Brief", "breaking alert"). It has
    no effect on the payload or the send itself — log text only.
    """
    token = get_secret("TELEGRAM_BOT_TOKEN")
    chat_id = get_secret("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        logger.warning("Telegram token/chat_id missing — %s not sent (no-op).", label)
        return False

    url = f"{TELEGRAM_API_BASE}/bot{token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    try:
        import httpx  # lazy import — keeps the pure layer network-free

        async with httpx.AsyncClient(timeout=TELEGRAM_TIMEOUT) as client:
            resp = await client.post(url, json=payload)
        if resp.status_code == 200:
            logger.info("Telegram %s sent (%d chars).", label, len(text))
            return True
        logger.warning(
            "Telegram send failed: HTTP %s — %s", resp.status_code, resp.text[:300]
        )
        return False
    except Exception as exc:  # noqa: BLE001 — a failed send must not propagate
        logger.warning("Telegram send error: %s", exc)
        return False


def _html_to_plain(html: str) -> str:
    """Strip HTML tags + unescape entities for the plain-text (Discord) mirror.

    The Telegram brief is HTML; Discord renders plain text, so drop the tags and
    reverse html_escape (&amp; LAST so an escaped "&lt;" isn't double-decoded).
    """
    text = re.sub(r"<[^>]+>", "", html)
    return text.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")


def format_partial_brief_notice(failed_channel: str, delivered_channel: str,
                                attempts: int) -> str:
    """Ops notice for a PARTIAL brief delivery — plain text, safe on both channels.

    Sent through the channel that DID deliver when the other missed the Morning Brief
    after its retries: a single-channel loss at 06:00 is otherwise invisible (absence
    reads as a quiet morning, not a failure — the exact 2026-07-03 incident). Plain
    text with no <, >, or & so the one string survives Telegram's HTML parse mode
    and Discord unchanged.
    """
    plural = "attempts" if attempts != 1 else "attempt"
    return (
        f"⚠ MORNING BRIEF DELIVERY GAP\n"
        f"Today's brief FAILED on {failed_channel} after {attempts} {plural} — "
        f"it WAS delivered here on {delivered_channel}.\n"
        f"Action: read the brief here; treat {failed_channel} as unreliable until "
        f"its next alert arrives."
    )


async def _send_with_retry(send_once, channel: str, max_attempts: int) -> bool:
    """Bounded PER-CHANNEL retry for one brief send. ``send_once`` must never raise.

    Audit A4, per-channel form (2026-07-03): the original loop retried only on a
    TOTAL both-channel failure, so one channel's success suppressed the other's
    retries — a single transient Telegram timeout at 06:00 lost the primary
    channel's brief with zero retries. Each channel now recovers independently.
    """
    for attempt in range(max_attempts):
        if attempt > 0:
            logger.warning("Morning Brief: %s retry %d/%d after a failed send",
                           channel, attempt + 1, max_attempts)
            await asyncio.sleep(BRIEF_RETRY_DELAY_SECONDS)
        if await send_once():
            return True
    return False


async def generate_and_send_brief(collector) -> bool:
    """Build the brief from LIVE state and send it to BOTH channels. True if any delivered.

    Assembles the full AtlasState + day schedule + today's events for the current Dhaka
    day, sends the HTML version to Telegram and a plain-text mirror to Discord (§9 —
    "Discord mirrors all three"), and records it to the alert log. Stale / unavailable
    snapshots don't block the send (CLAUDE.md §11 graceful degradation).
    """
    now = _dhaka_now()
    from src.collectors.enrichment import enrich_snapshots   # lazy: avoids an import cycle

    btc_snap, xau_snap = enrich_snapshots(
        collector.snapshot(BTC_SYMBOL), collector.snapshot(XAU_SYMBOL), now
    )

    state = build_atlas_state(now=now, btc_snapshot=btc_snap, xau_snapshot=xau_snap)
    day_schedule = get_day_schedule(now)
    todays_events = get_events_for_day(now)

    text = format_morning_brief(state, day_schedule, todays_events)
    plain = _html_to_plain(text)

    # Audit A4 (per-channel): each channel retries its OWN transient failures up to
    # BRIEF_SEND_MAX_ATTEMPTS — §9 promises the brief on BOTH channels, so Discord
    # succeeding must not swallow Telegram's retries (or vice versa). Structurally
    # invalid creds still get exactly one attempt (nothing to retry gains).
    tg_attempts = BRIEF_SEND_MAX_ATTEMPTS if validate_telegram_config()[0] else 1
    dc_attempts = BRIEF_SEND_MAX_ATTEMPTS if validate_discord_config()[0] else 1
    tg_ok, dc_ok = await asyncio.gather(
        _send_with_retry(lambda: send_telegram_message(text, label="Morning Brief"),
                         "Telegram", tg_attempts),
        _send_with_retry(lambda: send_discord_message(plain), "Discord", dc_attempts),
    )

    # Exactly one channel missed the brief → say so through the one that worked
    # (single attempt, advisory — the senders never raise).
    notice_sent = None
    if tg_ok != dc_ok:
        failed, attempts = ("Telegram", tg_attempts) if not tg_ok else ("Discord", dc_attempts)
        delivered_on = "Discord" if not tg_ok else "Telegram"
        logger.warning("Morning Brief: %s failed after %d attempt(s) — notifying via %s",
                       failed, attempts, delivered_on)
        notice = format_partial_brief_notice(failed, delivered_on, attempts)
        if tg_ok:
            notice_sent = await send_telegram_message(notice, label="brief delivery-gap notice")
        else:
            notice_sent = await send_discord_message(notice)

    record = {
        "type": "MORNING_BRIEF",
        "delivered": tg_ok or dc_ok,
        "channels": {"telegram": tg_ok, "discord": dc_ok},
    }
    if tg_ok != dc_ok:
        record["partial"] = True
        record["notice_sent"] = notice_sent
    record_alert(record)
    return tg_ok or dc_ok


# ═════════════════════════════════════════════════════════════════════════════
# Pre-Event Warning (§9 Type B) — fires once ~45 min before a Tier-1 event
# ═════════════════════════════════════════════════════════════════════════════
def load_sent_pre_event_ids(now: datetime | None = None) -> set:
    """Load the persisted warned pre-event ids as a SET, pruning past events (A6/LC5).

    Persistence is ``{event_id: event_datetime_iso}``; on load we keep only ids whose
    event is still future/current (past ones are useless — get_next_tier1_event won't
    return them — so pruning bounds the store). Returns an empty set on any error or a
    missing file (never raises). The rebuild loop keeps this set in memory and
    ``check_and_send_pre_event`` persists each new warn, so a restart mid-window no
    longer re-sends a warning it already delivered.
    """
    if now is None:
        now = _dhaka_now()
    try:
        path = Path(SENT_PRE_EVENTS_PATH)
        if not path.exists():
            return set()
        raw = json.loads(path.read_text(encoding="utf-8"))
        kept = set()
        for event_id, dt_iso in raw.items():
            try:
                if _parse_dhaka(dt_iso) >= now:   # still ahead → keep; past → prune
                    kept.add(event_id)
            except (ValueError, TypeError):
                continue
        return kept
    except Exception as exc:  # noqa: BLE001 — a load failure must never break startup
        logger.warning("pre-event store: load failed (%r) — starting empty", exc)
        return set()


def _persist_pre_event_sent(event_id: str, event_dt_iso: str) -> None:
    """Append one warned (event_id → event datetime) to the persist file. NEVER raises."""
    try:
        path = Path(SENT_PRE_EVENTS_PATH)
        path.parent.mkdir(parents=True, exist_ok=True)
        store: dict = {}
        if path.exists():
            try:
                store = json.loads(path.read_text(encoding="utf-8"))
            except (ValueError, OSError):
                store = {}
        store[event_id] = event_dt_iso
        path.write_text(json.dumps(store, ensure_ascii=False), encoding="utf-8")
    except Exception as exc:  # noqa: BLE001 — persistence must never break a send
        logger.warning("pre-event store: save failed (%r) — ignored", exc)


def should_send_pre_event(minutes, event_id, sent_ids) -> bool:
    """True when a Tier-1 event is inside the [0, PRE_EVENT_WARNING_MINUTES] window and
    hasn't been warned yet (deduped by event_id — the warning fires exactly once)."""
    return (
        minutes is not None
        and 0 <= minutes <= PRE_EVENT_WARNING_MINUTES
        and event_id is not None
        and event_id not in sent_ids
    )


def _event_dir_line(name: str) -> str:
    """One "If hot" line for an event, with the §8 divergence flagged."""
    btc_dir, xau_dir = derive_directional_bias(name)
    divergence = {btc_dir, xau_dir} == {"bullish", "bearish"}
    return (f"If hot: BTC {btc_dir} · XAU {xau_dir}"
            + (" — DIVERGENCE (the exploitable BTC-down / XAU-up split)" if divergence else ""))


def simultaneous_tier1_events(event: dict, day_events: list[dict]) -> list[dict]:
    """Audit A7: the OTHER Tier-1 events printing in the SAME slot as ``event``.

    get_next_tier1_event returns one ``min``; a genuine same-time collision (e.g. GDP
    Advance + Core PCE, which BEA now releases together) must be named too. Pure.
    """
    slot = event.get("datetime_dhaka")
    own_id = event.get("event_id") or event.get("name")
    return [
        e for e in day_events
        if e.get("tier") == 1
        and e.get("datetime_dhaka") == slot
        and (e.get("event_id") or e.get("name")) != own_id
    ]


def format_pre_event_warning(
    event: dict, minutes: int, now: datetime, co_events: list[dict] | None = None
) -> str:
    """§9 Type B Pre-Event Warning — PLAIN text (sent to both channels).

    Names the event, minutes until + Dhaka time, tier, the expected-if-hot BTC/XAU
    directions (the §8 CPI/PCE divergence flagged), and the explicit standdown window.
    ``co_events`` (A7) are other Tier-1 events in the same slot — each is named with
    its own directions so a simultaneous release is never silently dropped.
    """
    co_events = co_events or []
    name = event.get("name", "event")
    tier = event.get("tier", 1)
    event_time = ""
    dt_str = event.get("datetime_dhaka")
    if dt_str:
        try:
            event_time = datetime.fromisoformat(str(dt_str)).strftime("%H:%M")
        except (ValueError, TypeError):
            event_time = ""
    standdown_at = now + timedelta(minutes=max(0, minutes - STANDDOWN_MINUTES))
    when = f" in {minutes} min" + (f" — {event_time} Dhaka" if event_time else "")
    if not co_events:
        lines = ["⚠️ ATLAS PRE-EVENT WARNING", f"{name} (Tier {tier}){when}",
                 _event_dir_line(name)]
    else:
        lines = ["⚠️ ATLAS PRE-EVENT WARNING",
                 f"{1 + len(co_events)} Tier-1 releases at once{when}:"]
        for e in [event, *co_events]:
            e_name = e.get("name", "event")
            lines.append(f"• {e_name} (Tier {e.get('tier', 1)}) — {_event_dir_line(e_name)}")
        lines.append("Simultaneous prints can conflict — expect a whipsaw on the release.")
    lines += [
        f"Stand down from {standdown_at:%H:%M} through the print.",
        "Wait for the 3rd candle; never trade the first 1-2 (retail noise).",
        "ATLAS · advisory only",
    ]
    return "\n".join(lines)


async def check_and_send_pre_event(sent_ids: set) -> bool:
    """Send the §9 Type B warning ONCE when a Tier-1 event enters the warning window.

    ``sent_ids`` is a caller-owned set of already-warned event_ids that persists across
    calls, so the warning fires exactly once per event. Sends to Telegram + Discord,
    records it, and marks it sent. Returns True if a warning went out. Never raises.
    Directions come from the calendar event (§8), so no live collector is needed.
    """
    now = _dhaka_now()
    event, minutes = get_next_tier1_event(now)
    if event is None:
        return False
    event_id = event.get("event_id") or event.get("name")
    if not should_send_pre_event(minutes, event_id, sent_ids):
        return False
    try:
        event_day = datetime.fromisoformat(str(event.get("datetime_dhaka")))
        co_events = simultaneous_tier1_events(event, get_events_for_day(event_day))
    except (ValueError, TypeError):
        co_events = []
    text = format_pre_event_warning(event, minutes, now, co_events)
    tg_ok = await send_telegram_message(html_escape(text), label="Pre-Event Warning")
    dc_ok = await send_discord_message(text)
    # A6/LC5: persist the warn so a restart in-window doesn't re-send it. A7: the
    # simultaneous events were named in this warning → mark them warned too.
    for e in [event, *co_events]:
        e_id = e.get("event_id") or e.get("name")
        sent_ids.add(e_id)
        _persist_pre_event_sent(e_id, e.get("datetime_dhaka", ""))
    record_alert({
        "type": "PRE_EVENT",
        "delivered": tg_ok or dc_ok,
        "channels": {"telegram": tg_ok, "discord": dc_ok},
        "headline": " + ".join(e.get("name", "") for e in [event, *co_events]),
        "minutes": minutes,
    })
    return tg_ok or dc_ok


# ═════════════════════════════════════════════════════════════════════════════
# Stance-Change Alert (§ audit LC1) — push when the desk should stand down/reduce
# ═════════════════════════════════════════════════════════════════════════════
# Only three things were ever pushed (Type A brief, Type B pre-event, Type C
# breaking); a STANCE change itself — CAUTIOUS→STANDDOWN from a session-RED / ATR
# spike / stale feed — fired NO alert, so a trader not watching the cockpit was
# never told to stand down. This closes that gap. Escalation-only, to avoid
# "resumed trading" + threshold-flap spam (a de-escalation is visible on the
# dashboard; the SAFETY-relevant direction is what gets pushed).
_STANCE_ESCALATION_RANK = {"AGGRESSIVE": 0, "CAUTIOUS": 1, "STANDDOWN": 2}
_STANCE_EMOJI = {"AGGRESSIVE": "🟢", "CAUTIOUS": "⚠️", "STANDDOWN": "🛑"}


def should_push_stance_change(old: str | None, new: str | None) -> bool:
    """True only on an ESCALATION toward caution (conservatism rank increases).

    Skips the first cycle (``old`` None), a no-change, and de-escalations — so the
    desk is actively told when it should stand down / reduce, without spamming on the
    all-clear or on a borderline flap. Pure.
    """
    if old is None or new is None or old == new:
        return False
    return _STANCE_ESCALATION_RANK.get(new, 0) > _STANCE_ESCALATION_RANK.get(old, 0)


def format_stance_change(old: str, new: str, state: dict) -> str:
    """Render the stance-change alert as PLAIN text (sent to both channels).

    Names the transition + the binding reason, the current session, and the per-asset
    bias one-liners, so the message is self-contained (a trader not on the cockpit
    still gets the full picture). Pure — no I/O.
    """
    emoji = _STANCE_EMOJI.get(new, "•")
    lines = [
        f"{emoji} ATLAS STANCE CHANGE — {old} → {new}",
        state.get("stance_reason", ""),
        f"Session: {state.get('session_name', '?')} ({state.get('session_quality', '?')})",
        f"BTC {state.get('btc_bias', '?')} {state.get('btc_bias_strength', '')} · "
        f"XAU {state.get('xau_bias', '?')} {state.get('xau_bias_strength', '')}".strip(),
        "ATLAS · advisory only",
    ]
    return "\n".join(line for line in lines if line)


async def send_stance_change_alert(old: str, new: str, state: dict) -> bool:
    """Push the stance-change alert to Telegram + Discord; record it. Never raises.

    Mirrors check_and_send_pre_event's delivery + logging shape. Returns True iff at
    least one channel delivered.
    """
    text = format_stance_change(old, new, state)
    tg_ok = await send_telegram_message(html_escape(text), label="Stance Change")
    dc_ok = await send_discord_message(text)
    record_alert({
        "type": "STANCE_CHANGE",
        "delivered": tg_ok or dc_ok,
        "channels": {"telegram": tg_ok, "discord": dc_ok},
        "from": old,
        "to": new,
        "headline": f"{old} -> {new}",
    })
    return tg_ok or dc_ok


async def check_and_send_stance_change(
    new_stance: str, state: dict, last_stance: str | None
) -> str:
    """Push a stance-change alert on escalation; return the stance to remember next.

    The rebuild loop calls this each cycle and stores the return as its new
    ``last_stance``. Escalation → push (LC1); otherwise a no-op. Never raises.
    """
    if should_push_stance_change(last_stance, new_stance):
        await send_stance_change_alert(last_stance, new_stance, state)
    return new_stance


# ═════════════════════════════════════════════════════════════════════════════
# Post-release reaction push (T4 follow-up) — the graded actual-vs-forecast read
# ═════════════════════════════════════════════════════════════════════════════
def reaction_key(reaction: dict) -> str:
    """Stable identity for one released event's reaction (event_id|release time)."""
    return f"{reaction.get('event_id') or reaction.get('name')}|{reaction.get('datetime_dhaka')}"


def should_push_event_reaction(reaction: dict, sent_keys: set) -> bool:
    """Push once, and only for STRONG/SHOCK conviction (BEAT/INLINE stay feed-only)."""
    return (
        reaction.get("level") in EVENT_REACTION_PUSH_LEVELS
        and reaction_key(reaction) not in sent_keys
    )


def format_event_reaction_alert(reaction: dict) -> str:
    """Plain-text post-release read (both channels): the graded print + §8 legs + action."""
    level = reaction.get("level", "")
    lines = [
        "📊 ATLAS POST-RELEASE READ" + (" — SHOCK" if level == "SHOCK" else ""),
        f"{reaction.get('name', 'event')} printed {reaction.get('time', '')} Dhaka",
        reaction.get("phrase", ""),
    ]
    if reaction.get("divergence"):
        lines.append("DIVERGENCE — BTC and XAU expected to move in OPPOSITE directions.")
    if level == "SHOCK":
        lines.append("SHOCK print — stance capped at CAUTIOUS; expect whipsaw.")
    lines += [
        "Confirmation, not a trigger: wait for the 3rd candle before acting.",
        "ATLAS · advisory only",
    ]
    return "\n".join(lines)


async def check_and_send_event_reactions(reactions: list[dict], sent_keys: set) -> int:
    """Push each new STRONG/SHOCK reaction once to Telegram + Discord. Never raises.

    ``sent_keys`` is caller-owned (app.state), silent-seeded at startup with the
    reactions already visible so a restart never re-pushes. Returns how many went out.
    """
    sent = 0
    for reaction in reactions or []:
        try:
            if not should_push_event_reaction(reaction, sent_keys):
                continue
            text = format_event_reaction_alert(reaction)
            tg_ok = await send_telegram_message(html_escape(text), label="Event Reaction")
            dc_ok = await send_discord_message(text)
            sent_keys.add(reaction_key(reaction))
            record_alert({
                "type": "EVENT_REACTION",
                "delivered": tg_ok or dc_ok,
                "channels": {"telegram": tg_ok, "discord": dc_ok},
                "headline": reaction.get("phrase", ""),
                "level": reaction.get("level"),
            })
            sent += int(tg_ok or dc_ok)
        except Exception as exc:  # noqa: BLE001 — one bad reaction never breaks the loop
            logger.warning("event reaction push failed (%r) — skipped", exc)
    return sent


def brief_delivered_today(now: datetime) -> bool:
    """True if a Morning Brief was DELIVERED on ``now``'s Dhaka calendar day (A5).

    Reads the persistent alert log (Dhaka-stamped) for a delivered MORNING_BRIEF today.
    Failure-isolated — on any read error returns False (better a possible duplicate
    catch-up brief than a silently-missed one).
    """
    today = now.date()
    try:
        for rec in read_alerts():
            if rec.get("type") != "MORNING_BRIEF" or not rec.get("delivered"):
                continue
            try:
                if _parse_dhaka(rec["ts"]).date() == today:
                    return True
            except (KeyError, ValueError, TypeError):
                continue
    except Exception as exc:  # noqa: BLE001
        logger.warning("brief catch-up: log read failed (%r)", exc)
    return False


async def maybe_send_catchup_brief(collector) -> bool:
    """Send the day's brief on startup if it's past 06:00 and none went out yet (A5).

    Closes the misfire-grace gap: a host asleep/down through 06:00 that wakes after the
    1h grace would otherwise silently skip the day's brief. If it is already past the
    06:00 target today and no delivered MORNING_BRIEF is on record for today, send one
    now. Never raises (generate_and_send_brief is failure-isolated).
    """
    now = _dhaka_now()
    target_minute = MORNING_BRIEF_HOUR * 60 + MORNING_BRIEF_MINUTE
    if now.hour * 60 + now.minute < target_minute:
        return False                       # 06:00 hasn't happened yet today
    if brief_delivered_today(now):
        return False                       # already sent — the cron handled it
    logger.info("brief catch-up: no 06:00 brief on record for today — sending now.")
    return await generate_and_send_brief(collector)


def schedule_morning_brief(collector, scheduler=None):
    """Register a daily 06:00-Dhaka generate_and_send_brief job; return the scheduler.

    Configured but NOT started — the caller (the demo here, main.py later) calls
    ``.start()`` inside a running event loop. Uses a Dhaka-timezone cron trigger
    so the fire time is correct regardless of the host clock.

    Pass an existing AsyncIOScheduler to register the job on the ONE shared ATLAS
    scheduler (Session 7 orchestration — mirrors schedule_calendar_refresh), or omit
    it to get a fresh Dhaka-tz scheduler (the standalone Session 4 demo path).
    """
    from apscheduler.schedulers.asyncio import AsyncIOScheduler
    from apscheduler.triggers.cron import CronTrigger

    tz = pytz.timezone(DHAKA_TZ)
    if scheduler is None:
        scheduler = AsyncIOScheduler(timezone=tz)
    # Audit P1: fire MORNING_BRIEF_LEAD_MINUTES before the target so the brief lands BY
    # 06:00 (it completes seconds after firing). Modular so a lead past midnight wraps.
    _fire = (MORNING_BRIEF_HOUR * 60 + MORNING_BRIEF_MINUTE - MORNING_BRIEF_LEAD_MINUTES) % (24 * 60)
    _fire_hour, _fire_minute = divmod(_fire, 60)
    scheduler.add_job(
        generate_and_send_brief,
        trigger=CronTrigger(
            hour=_fire_hour, minute=_fire_minute, timezone=tz
        ),
        args=[collector],
        id="atlas_morning_brief",
        name="ATLAS Morning Brief",
        replace_existing=True,
        misfire_grace_time=3600,  # tolerate a late wake-up (e.g. laptop asleep at 06:00)
    )
    return scheduler


# ═════════════════════════════════════════════════════════════════════════════
# Manual live demo:  python -m src.outputs.telegram
# ═════════════════════════════════════════════════════════════════════════════
async def _demo() -> None:  # pragma: no cover — live network demo, not unit-tested
    """Start the collector, seed (~20s), send ONE real brief, then prove the cron.

    1. Spin up the Session 2 PriceCollector and let it seed + connect.
    2. Print the rendered brief to the console, then send it for real — confirm it
       lands in Telegram and reads cleanly in under 30 seconds.
    3. Build the 06:00 scheduler, start it, and print the next fire time to prove
       the trigger mechanism works without waiting until morning.
    """
    import asyncio

    from src.collectors.prices import PriceCollector

    collector = PriceCollector()
    task = asyncio.create_task(collector.run())
    scheduler = None
    try:
        print("Seeding + connecting to Binance (~20s)…")
        await asyncio.sleep(20)

        # Render locally first so the demo shows the message even with no creds.
        now = _dhaka_now()
        state = build_atlas_state(
            now=now,
            btc_snapshot=collector.snapshot(BTC_SYMBOL),
            xau_snapshot=collector.snapshot(XAU_SYMBOL),
        )
        text = format_morning_brief(
            state, get_day_schedule(now), get_events_for_day(now)
        )
        print("\n=== rendered Morning Brief (HTML) ===\n")
        print(text)

        print("\n=== sending to Telegram… ===")
        ok = await generate_and_send_brief(collector)
        print("send result:", "OK ✅" if ok else "FAILED ❌ (check .env token/chat_id)")

        # Prove the scheduler without waiting for 06:00: start it, read next fire.
        scheduler = schedule_morning_brief(collector)
        scheduler.start()
        job = scheduler.get_job("atlas_morning_brief")
        print(f"\nScheduler armed — next Morning Brief fires at: {job.next_run_time}")
    finally:
        if scheduler is not None:
            scheduler.shutdown(wait=False)
        collector.stop()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


if __name__ == "__main__":  # pragma: no cover
    import asyncio
    import sys

    # Dhaka copy carries em-dashes, arrows, box-drawing — make Windows consoles
    # UTF-8 safe (stderr too, for the WARNING/INFO log lines).
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass

    # S3: one shared call — sets up logging AND quiets the token-leaking httpx logger.
    from src.logging_config import configure_logging
    configure_logging(logging.INFO)
    try:
        asyncio.run(_demo())
    except KeyboardInterrupt:
        pass
