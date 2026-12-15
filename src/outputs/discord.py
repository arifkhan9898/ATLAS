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

from config.settings import (
    DISCORD_TIMEOUT,
    get_secret,
)
from src.outputs.message_design import build_breaking_card, to_discord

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

# Discord hard limit for plain content (embeds are clamped in message_design).
_CONTENT_MAX = 2000


def build_breaking_embed(item: dict) -> dict:
    """§9 Type C breaking alert as ONE Discord embed (from the shared card).

    Red for 5/5, orange otherwise; BTC/XAU/DXY inline fields; Action field; the
    source link as the embed URL; Dhaka timestamp. Pure.
    """
    return to_discord(build_breaking_card(item))["embeds"][0]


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


async def send_discord_message(content) -> bool:
    """Generic Discord sender (same failure isolation as send_discord_alert).

    ``content`` is either a ready webhook payload dict (``{"embeds": [...]}``, as
    ``message_design.to_discord`` builds for every ATLAS card) or a plain string
    (clamped to Discord's 2000-char limit). Missing URL / any error → log + False,
    never raises.
    """
    webhook_url = get_secret("DISCORD_WEBHOOK_URL")
    if not webhook_url:
        logger.warning("Discord webhook URL missing — message not sent (no-op).")
        return False

    try:
        import httpx

        async with httpx.AsyncClient(timeout=DISCORD_TIMEOUT) as client:
            payload = (content if isinstance(content, dict)
                       else {"content": str(content)[:_CONTENT_MAX]})
            resp = await client.post(webhook_url, json=payload)
        if 200 <= resp.status_code < 300:
            return True
        logger.warning(
            "Discord message failed: HTTP %s — %s", resp.status_code, resp.text[:200]
        )
        return False
    except Exception as exc:  # noqa: BLE001 — a failed send must never propagate
        logger.warning("Discord message error: %s", exc)
        return False
