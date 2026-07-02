"""ATLAS Module 7b (Session 6) — Discord webhook output (the MIRROR channel).

Telegram is primary (Session 4); Discord mirrors the same alerts via an incoming
webhook (CLAUDE.md §9 — "Discord mirrors all three via webhook"). This session
ships the breaking-news (Type C) mirror as a rich EMBED, which reads far better
than plain text and matches the "detailed, strategy-specific" bar. A plain-content
sender is included too, so later sessions can mirror the Morning Brief (Type A) and
Pre-Event (Type B) without new plumbing.

Like the Telegram sender, BOTH functions NEVER raise (CLAUDE.md §11 graceful
degradation): a missing webhook URL logs and no-ops, and any network / HTTP error
is caught and returns False — a failed mirror must never crash the dispatcher or
take Telegram down with it.

The webhook URL is a secret read at call time via settings.get_secret
(DISCORD_WEBHOOK_URL — Channel Settings → Integrations → Webhooks → New Webhook).
This module imports ONLY config (no engine/collector deps) so there is no import
cycle with news.py, which imports send_discord_alert from here.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime

from config.settings import (
    DISCORD_COLOR_CRITICAL,
    DISCORD_COLOR_HIGH,
    DISCORD_TIMEOUT,
    get_secret,
)

logger = logging.getLogger(__name__)


# ═════════════════════════════════════════════════════════════════════════════
# Discord webhook validation — the SOURCES-row cell (mirrors telegram.py's
# invariant-#8 guards: pure shape inspection + a loud, non-fatal startup check)
# ═════════════════════════════════════════════════════════════════════════════
# A real incoming webhook is https://discord.com/api/webhooks/<snowflake>/<token>
# (discordapp.com legacy + ptb./canary. clients accepted). Anything else — a
# channel URL, a bot token, a truncated paste — makes every mirror send a silent
# no-op (send_* never raises, §11), invisible exactly like the Telegram bug.
_DISCORD_WEBHOOK_RE = re.compile(
    r"^https://(?:ptb\.|canary\.)?discord(?:app)?\.com/api/webhooks/\d{15,25}/[A-Za-z0-9_\-]{30,}$"
)


def is_valid_discord_webhook_url(url) -> bool:
    """True iff ``url`` has the incoming-webhook shape. Pure — no I/O, never raises."""
    if not url or not isinstance(url, str):
        return False
    return bool(_DISCORD_WEBHOOK_RE.match(url.strip()))


def validate_discord_config(*, webhook_url=...) -> tuple[bool, str]:
    """Inspect the webhook URL's SHAPE; return ``(ok, human-readable reason)``.

    Reads DISCORD_WEBHOOK_URL from settings.get_secret when the arg is left as the
    sentinel ``...`` (so it reflects the live .env); pass an explicit value to test
    in isolation. Never raises — pure inspection for the startup log / health panel.
    """
    if webhook_url is ...:
        webhook_url = get_secret("DISCORD_WEBHOOK_URL")
    if not webhook_url:
        return False, "DISCORD_WEBHOOK_URL is missing"
    if not is_valid_discord_webhook_url(webhook_url):
        return False, (
            "DISCORD_WEBHOOK_URL is not an incoming-webhook URL "
            "(expected https://discord.com/api/webhooks/<id>/<token>). Every Discord "
            "mirror will silently no-op until this is corrected."
        )
    return True, "Discord webhook looks valid"


def check_discord_config_loud() -> bool:
    """Log Discord-webhook health at startup; return True iff the mirror can deliver.

    Non-fatal BY DESIGN (§2/§11: a misconfigured OUTPUT channel must not take down
    the price + dashboard service) but unmissable — mirrors check_telegram_config_loud
    so a dead mirror channel can never hide behind Telegram still working.
    """
    ok, reason = validate_discord_config()
    if ok:
        logger.info("Discord config OK — %s", reason)
        return True
    bar = "!" * 68
    logger.error(
        "\n%s\n!! DISCORD MISCONFIGURED — MIRROR ALERTS WILL SILENTLY NO-OP\n!! %s\n%s",
        bar, reason, bar,
    )
    return False

# Direction → "arrow word" (CLAUDE.md §9 Type C: bullish 📈, bearish 📉, mixed ➡️).
_DIR_ARROW_WORD: dict[str, str] = {
    "bullish": "📈 Bullish",
    "bearish": "📉 Bearish",
    "mixed": "➡️ Mixed",
}

# Discord hard limits we clamp to so a long headline never gets the POST rejected.
_EMBED_TITLE_MAX = 256
_CONTENT_MAX = 2000


def _arrow_word(direction: dict, key: str) -> str:
    """Arrow-word for one leg of an inferred-direction dict (defaults to mixed)."""
    return _DIR_ARROW_WORD.get(direction.get(key), _DIR_ARROW_WORD["mixed"])


def _is_divergence(direction: dict) -> bool:
    """True when BTC and XAU legs OPPOSE — the exploitable §8 divergence."""
    return {direction.get("btc"), direction.get("xau")} == {"bullish", "bearish"}


def _event_hhmm(item: dict) -> str:
    """Dhaka HH:MM for the embed timestamp (published time, falling back to seen)."""
    when = item.get("published_dhaka") or item.get("seen_at")
    return when.strftime("%H:%M") if isinstance(when, datetime) else "--:--"


def build_breaking_embed(item: dict) -> dict:
    """Render the §9 Type C breaking alert as a Discord embed dict.

    Colour is keyed to severity: 5/5 → critical red, otherwise high orange. The
    theme carries a "· divergence" tag whenever BTC/XAU oppose, so the most
    exploitable pattern (hot CPI → BTC down / gold up) is impossible to miss. Pure /
    side-effect-free so it can be eyeballed in the demo or asserted in a test without
    a webhook.
    """
    score = int(item.get("score", 0))
    direction = item.get("direction", {})
    theme = direction.get("theme", "general")
    if _is_divergence(direction):
        theme = f"{theme} · divergence"

    color = DISCORD_COLOR_CRITICAL if score >= 5 else DISCORD_COLOR_HIGH
    return {
        "title": str(item.get("headline", ""))[:_EMBED_TITLE_MAX],
        "color": color,
        "fields": [
            {"name": "Impact", "value": f"{score}/5 · {theme}", "inline": True},
            {"name": "Source", "value": f"{item.get('source', '?')} · {_event_hhmm(item)} Dhaka", "inline": True},
            {"name": "BTC", "value": _arrow_word(direction, "btc"), "inline": True},
            {"name": "XAU", "value": _arrow_word(direction, "xau"), "inline": True},
            {"name": "DXY", "value": _arrow_word(direction, "dxy"), "inline": True},
            {"name": "Action", "value": "Wait for 3rd candle — don't chase the spike", "inline": False},
        ],
        "footer": {"text": "ATLAS · advisory only"},
    }


async def send_discord_alert(item: dict) -> bool:
    """POST one breaking-news EMBED to the Discord webhook. Never raises.

    Missing DISCORD_WEBHOOK_URL → log + no-op (returns False) so the dispatcher
    degrades gracefully when Discord isn't configured. Returns True on a 2xx, else
    logs a WARNING and returns False. Any network / HTTP exception is swallowed.
    """
    webhook_url = get_secret("DISCORD_WEBHOOK_URL")
    if not webhook_url:
        logger.warning("Discord webhook URL missing — alert not mirrored (no-op).")
        return False

    payload = {"embeds": [build_breaking_embed(item)]}
    try:
        import httpx  # lazy import — module stays dependency-light for importers

        async with httpx.AsyncClient(timeout=DISCORD_TIMEOUT) as client:
            resp = await client.post(webhook_url, json=payload)
        if 200 <= resp.status_code < 300:
            logger.info("Discord alert mirrored (%d/5).", int(item.get("score", 0)))
            return True
        logger.warning(
            "Discord send failed: HTTP %s — %s", resp.status_code, resp.text[:200]
        )
        return False
    except Exception as exc:  # noqa: BLE001 — a failed mirror must never propagate
        logger.warning("Discord send error: %s", exc)
        return False


async def send_discord_message(content: str) -> bool:
    """Plain-content fallback sender (same failure isolation as send_discord_alert).

    Lets later sessions mirror the Morning Brief / Pre-Event alerts (Types A/B) to
    Discord per §9 without new plumbing. Content is clamped to Discord's 2000-char
    limit. Missing URL / any error → log + False, never raises.
    """
    webhook_url = get_secret("DISCORD_WEBHOOK_URL")
    if not webhook_url:
        logger.warning("Discord webhook URL missing — message not sent (no-op).")
        return False

    try:
        import httpx

        async with httpx.AsyncClient(timeout=DISCORD_TIMEOUT) as client:
            resp = await client.post(webhook_url, json={"content": str(content)[:_CONTENT_MAX]})
        if 200 <= resp.status_code < 300:
            return True
        logger.warning(
            "Discord message failed: HTTP %s — %s", resp.status_code, resp.text[:200]
        )
        return False
    except Exception as exc:  # noqa: BLE001 — a failed send must never propagate
        logger.warning("Discord message error: %s", exc)
        return False
