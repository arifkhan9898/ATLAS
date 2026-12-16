"""ATLAS — Telegram bot commands (trade journal + /status).

Long-polls the Bot API ``getUpdates`` and answers commands ONLY from the configured
TELEGRAM_CHAT_ID — any other chat is ignored silently (the bot token alone must not
let a stranger write to the journal). Replies go out through the normal sender.

Two-layer split like the rest of ATLAS:
  LAYER A (pure): ``extract_command`` (update → text, chat/age filtered),
                  ``status_card``, ``dispatch`` (command → reply card; journal I/O
                  happens inside journal_log, never here directly).
  LAYER B (async): ``run_command_loop`` — never raises; backs off on errors and on
                  HTTP 409 (another process is polling the same bot, e.g. the server
                  AND a local PC both running ATLAS — only one may poll).
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import Callable

import pytz

from config.settings import (
    DHAKA_TZ,
    JOURNAL_REPORT_DAYS,
    TELEGRAM_API_BASE,
    TELEGRAM_COMMAND_MAX_AGE_SECONDS,
    TELEGRAM_POLL_BACKOFF_MAX,
    TELEGRAM_POLL_TIMEOUT,
    get_secret,
)
from src.engine.journal import parse_command
from src.outputs import journal_log
from src.outputs.message_design import QUALITY_DOT, bias_value, card, stance_chip, to_telegram

logger = logging.getLogger(__name__)

# (state | None, state_fresh) — supplied by the api from its StateHolder.
StateProvider = Callable[[], "tuple[dict | None, bool]"]

BOT_COMMANDS = [
    {"command": "long", "description": "Log a long: /long btc 97250 sl 96800"},
    {"command": "short", "description": "Log a short: /short xau 4010 sl 4025"},
    {"command": "close", "description": "Close a trade: /close #3 97800"},
    {"command": "trades", "description": "Open trades with live P&L"},
    {"command": "journal", "description": "Your results vs ATLAS (days optional)"},
    {"command": "status", "description": "Current ATLAS stance and bias"},
    {"command": "cancel", "description": "Remove a mistaken trade: /cancel #3"},
    {"command": "help", "description": "List the commands"},
]


def _now() -> datetime:
    return datetime.now(pytz.timezone(DHAKA_TZ))


# ═════════════════════════════════════════════════════════════════════════════
# LAYER A — pure
# ═════════════════════════════════════════════════════════════════════════════
def extract_command(update: dict, allowed_chat_id: str | None, now: datetime) -> tuple[str, str] | None:
    """Update → ("ok"|"stale", text) for a command from the allowed chat, else None."""
    msg = update.get("message") or update.get("edited_message") or {}
    text = msg.get("text") or ""
    chat = str((msg.get("chat") or {}).get("id", ""))
    if not text.startswith("/") or not allowed_chat_id or chat != str(allowed_chat_id).strip():
        return None
    sent = msg.get("date")
    if isinstance(sent, (int, float)) and now.timestamp() - sent > TELEGRAM_COMMAND_MAX_AGE_SECONDS:
        return "stale", text
    return "ok", text


def status_card(state: dict | None, state_fresh: bool, open_count: int) -> dict:
    """Current stance + bias on demand. Stale or missing state is said so plainly —
    never shown as live (CLAUDE.md audit severity rule)."""
    if not state or not state_fresh:
        return card("📡", "STATUS", "warning", "ATLAS state is STALE or unavailable",
                    sections=[(None, ["The rebuild loop or data feed is down — do not "
                                      "trade off the last known stance."])],
                    action=["Check the dashboard / server logs before acting."], time=_now())
    fields = []
    for asset, name in (("btc", "BTC"), ("xau", "XAU")):
        val = bias_value(state.get(f"{asset}_bias"), state.get(f"{asset}_bias_strength"))
        if (state.get(asset) or {}).get("is_stale"):
            val += " · STALE"
        fields.append((name, val, True))
    q = state.get("session_quality")
    lines = [state.get("stance_reason") or "",
             f"Session: {state.get('session_name')} · {QUALITY_DOT.get(q, '')} {q}"]
    if state.get("next_event_name") and state.get("next_event_minutes") is not None:
        lines.append(f"News risk {state.get('news_risk_level')} · next "
                     f"{state['next_event_name']} in {state['next_event_minutes']} min")
    ck = state.get("aggressive_checklist") or {}
    if ck.get("total"):
        lines.append(f"Path to AGGRESSIVE: {ck.get('met')}/{ck.get('total')} conditions met")
    if open_count:
        lines.append(f"📒 {open_count} open trade(s) — /trades")
    sev = {"STANDDOWN": "critical", "CAUTIOUS": "warning", "AGGRESSIVE": "ok"}.get(
        state.get("stance"), "info")
    return card("📡", "STATUS", sev, stance_chip(state.get("stance")).replace("**", ""),
                fields=fields,
                sections=[(None, [x for x in lines if x])], time=_now())


def _note(title: str, msg: str) -> dict:
    return card("📒", "JOURNAL", "notice", title, sections=[(None, [msg])], time=_now())


def dispatch(text: str, get_state: StateProvider, now: datetime | None = None) -> dict | None:
    """One command → the reply card (None = nothing to say)."""
    now = now or _now()
    cmd = parse_command(text)
    kind = cmd["cmd"]
    if kind == "ignore":
        return None
    if kind == "error":
        return _note("Didn't understand that", cmd["error"])
    if kind == "help":
        return journal_log.help_card()
    state, fresh = get_state()
    if kind == "open":
        return journal_log.open_trade(cmd["asset"], cmd["side"], cmd["entry"], cmd["sl"],
                                      cmd["tp"], cmd["note"], state, fresh, now)[1]
    if kind == "close":
        return journal_log.close_trade(cmd["id"], cmd["asset"], cmd["exit"], cmd["note"],
                                       state, fresh, now)[1]
    if kind == "cancel":
        return journal_log.cancel_trade(cmd["id"], now)[1]
    if kind == "trades":
        return journal_log.open_trades_card(journal_log.load_trades(), state, fresh)
    if kind == "journal":
        days = max(1, min(365, cmd["days"] or JOURNAL_REPORT_DAYS))
        return journal_log.journal_card(journal_log.report_summary(now, days))
    if kind == "status":
        open_count = sum(t["status"] == "open" for t in journal_log.load_trades())
        return status_card(state, fresh, open_count)
    return None


# ═════════════════════════════════════════════════════════════════════════════
# LAYER B — polling loop
# ═════════════════════════════════════════════════════════════════════════════
async def _register_commands(client, base: str) -> None:
    """Populate Telegram's '/' menu. Cosmetic — failures are ignored."""
    try:
        await client.post(f"{base}/setMyCommands", json={"commands": BOT_COMMANDS})
    except Exception:  # noqa: BLE001
        logger.info("telegram_commands: setMyCommands failed — menu not updated")


async def run_command_loop(get_state: StateProvider) -> None:
    """Poll getUpdates forever and answer commands. Never raises (except cancel)."""
    from src.outputs.telegram import send_telegram_message

    token = get_secret("TELEGRAM_BOT_TOKEN")
    chat_id = get_secret("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        logger.warning("telegram_commands: token/chat id missing — commands disabled.")
        return
    import httpx

    base = f"{TELEGRAM_API_BASE}/bot{token}"
    offset: int | None = None
    failures = 0
    async with httpx.AsyncClient(timeout=TELEGRAM_POLL_TIMEOUT + 10) as client:
        await _register_commands(client, base)
        logger.info("Telegram commands listening (/long /short /close /trades /journal /status).")
        while True:
            try:
                params = {"timeout": TELEGRAM_POLL_TIMEOUT, "allowed_updates": '["message"]'}
                if offset is not None:
                    params["offset"] = offset
                resp = await client.get(f"{base}/getUpdates", params=params)
                if resp.status_code == 409:
                    raise RuntimeError("409 conflict — another ATLAS (or webhook) is polling "
                                       "this bot; only one process may answer commands")
                if resp.status_code != 200:
                    raise RuntimeError(f"HTTP {resp.status_code}")
                failures = 0
                for update in resp.json().get("result", []):
                    offset = update["update_id"] + 1
                    hit = extract_command(update, chat_id, _now())
                    if hit is None:
                        continue
                    status, text = hit
                    if status == "stale":
                        reply = _note("Ignored — sent while ATLAS was offline",
                                      f"'{text[:60]}' is older than "
                                      f"{TELEGRAM_COMMAND_MAX_AGE_SECONDS // 60} min, so it wasn't "
                                      "logged with today's context. Send it again if still valid.")
                    else:
                        try:
                            reply = dispatch(text, get_state)
                        except Exception:  # noqa: BLE001 — one bad command never kills the loop
                            logger.exception("telegram_commands: handler failed for %r", text[:60])
                            reply = _note("Something went wrong", "That command failed — "
                                          "nothing was logged. Check the server log.")
                    if reply is not None:
                        await send_telegram_message(to_telegram(reply), label="command reply")
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                failures += 1
                delay = min(TELEGRAM_POLL_BACKOFF_MAX, 2 ** min(failures, 8))
                logger.warning("telegram_commands: poll failed (%s) — retry in %ss", exc, delay)
                await asyncio.sleep(delay)
