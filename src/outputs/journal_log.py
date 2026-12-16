"""ATLAS — trade journal I/O + actions (around the pure src/engine/journal.py).

Append-only JSONL at JOURNAL_PATH: one ``open`` / ``close`` / ``cancel`` event per
line, so a bad write can never corrupt earlier trades and the history is auditable.
Shared by the Telegram commands (src/outputs/telegram_commands.py) and the API.

Actions return ``(ok, card)`` — the card is the reply shown to the trader (a
success or an explanation), rendered by message_design for Telegram / Discord.

CLI:  python -m src.outputs.journal_log [days]
"""
from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytz

from config.settings import (
    DHAKA_TZ,
    JOURNAL_MIN_SAMPLES,
    JOURNAL_PATH,
    JOURNAL_REPORT_DAYS,
    JOURNAL_SCRATCH_PCT,
)
from src.engine.journal import (
    ASSET_NAMES,
    entry_context,
    journal_insights,
    next_trade_id,
    replay,
    risk_pct,
    stats_text,
    summarize_journal,
    trade_metrics,
    validate_stops,
)
from src.outputs.message_design import QUALITY_DOT, bias_value, card, stance_chip

logger = logging.getLogger(__name__)

_ALIGN_TEXT = {
    "with": "✅ WITH the bias",
    "against": "⚠️ AGAINST the bias",
    "neutral": "↔ bias neutral",
    "unknown": "❔ ATLAS state unavailable",
}


def _now() -> datetime:
    return datetime.now(pytz.timezone(DHAKA_TZ))


def fmt_price(x: float | None) -> str:
    if x is None:
        return "—"
    return f"{x:,.2f}" if x < 1000 else f"{x:,.1f}"


# ═════════════════════════════════════════════════════════════════════════════
# Storage
# ═════════════════════════════════════════════════════════════════════════════
def read_events() -> list[dict]:
    """Every event in the log. A missing file is an empty journal; a corrupt line is
    skipped with a warning (never raised)."""
    path = Path(JOURNAL_PATH)
    if not path.exists():
        return []
    events = []
    try:
        with path.open(encoding="utf-8") as f:
            for n, line in enumerate(f, 1):
                if not line.strip():
                    continue
                try:
                    events.append(json.loads(line))
                except json.JSONDecodeError:
                    logger.warning("journal: skipping corrupt line %d", n)
    except OSError as exc:
        logger.warning("journal: could not read %s (%r)", path, exc)
    return events


def append_event(event: dict) -> bool:
    """Append one event. False (logged) on failure — the caller tells the trader."""
    try:
        path = Path(JOURNAL_PATH)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(event, ensure_ascii=False) + "\n")
        return True
    except OSError as exc:
        logger.error("journal: could not write event (%r)", exc)
        return False


def load_trades() -> list[dict]:
    return replay(read_events(), JOURNAL_SCRATCH_PCT)


def _err(msg: str) -> tuple[bool, dict]:
    return False, card("📒", "JOURNAL", "notice", "Not logged", sections=[(None, [msg])],
                       time=_now())


# ═════════════════════════════════════════════════════════════════════════════
# Actions
# ═════════════════════════════════════════════════════════════════════════════
def open_trade(asset: str, side: str, entry: float | None, sl: float | None,
               tp: float | None, note: str | None, state: dict | None,
               state_fresh: bool, now: datetime | None = None) -> tuple[bool, dict]:
    """Log a new trade stamped with ATLAS's view at entry."""
    now = now or _now()
    if asset not in ASSET_NAMES or side not in ("long", "short"):
        return _err("Asset must be btc or xau and side long or short.")
    snap = (state or {}).get(asset) or {}
    source = "manual"
    if entry is None:
        live = snap.get("price")
        if not state_fresh or not live or snap.get("is_stale"):
            # Never stamp a frozen price as the fill (CLAUDE.md stale-as-live rule).
            return _err(f"ATLAS has no live {ASSET_NAMES[asset]} price right now — "
                        f"add your entry price, e.g. /{side} {asset} 97250 sl 96800")
        entry, source = float(live), "atlas"
    problem = validate_stops(side, entry, sl, tp)
    if problem:
        return _err(problem)
    events = read_events()
    tid = next_trade_id(events)
    event = {
        "event": "open", "id": tid, "ts": now.isoformat(), "asset": asset, "side": side,
        "entry": entry, "entry_source": source, "sl": sl, "tp": tp, "note": note,
        "context": entry_context(state, asset, side, state_fresh=state_fresh),
    }
    if not append_event(event):
        return _err("Could not write to the journal file — check disk space / permissions.")
    return True, opened_card({**event, "status": "open"})


def _find_open(trades: list[dict], tid: int | None, asset: str | None) -> tuple[dict | None, str]:
    open_ = [t for t in trades if t["status"] == "open"]
    if tid is not None:
        match = [t for t in open_ if t["id"] == tid]
        return (match[0], "") if match else (None, f"No open trade #{tid}. Send /trades.")
    if asset:
        open_ = [t for t in open_ if t["asset"] == asset]
    if len(open_) == 1:
        return open_[0], ""
    if not open_:
        return None, "No open trade to close."
    ids = ", ".join(f"#{t['id']}" for t in open_)
    return None, f"Several open trades ({ids}) — say which: /close #id [price]"


def close_trade(tid: int | None, asset: str | None, exit_: float | None, note: str | None,
                state: dict | None, state_fresh: bool,
                now: datetime | None = None) -> tuple[bool, dict]:
    now = now or _now()
    trades = load_trades()
    trade, problem = _find_open(trades, tid, asset)
    if trade is None:
        return _err(problem)
    source = "manual"
    if exit_ is None:
        snap = (state or {}).get(trade["asset"]) or {}
        live = snap.get("price")
        if not state_fresh or not live or snap.get("is_stale"):
            return _err(f"ATLAS has no live {ASSET_NAMES[trade['asset']]} price right now — "
                        f"add your exit price, e.g. /close #{trade['id']} 97800")
        exit_, source = float(live), "atlas"
    event = {"event": "close", "id": trade["id"], "ts": now.isoformat(), "exit": exit_,
             "exit_source": source, "note": note}
    if not append_event(event):
        return _err("Could not write to the journal file — check disk space / permissions.")
    closed = next(t for t in load_trades() if t["id"] == trade["id"])
    return True, closed_card(closed, report_summary(now, JOURNAL_REPORT_DAYS)["summary"])


def cancel_trade(tid: int, now: datetime | None = None) -> tuple[bool, dict]:
    now = now or _now()
    trade = next((t for t in load_trades() if t["id"] == tid), None)
    if trade is None or trade["status"] == "cancelled":
        return _err(f"No trade #{tid} to cancel.")
    if not append_event({"event": "cancel", "id": tid, "ts": now.isoformat()}):
        return _err("Could not write to the journal file — check disk space / permissions.")
    return True, card("📒", "JOURNAL", "info", f"Trade #{tid} cancelled",
                      sections=[(None, ["Removed from your stats (still kept in the log file)."])],
                      time=now)


# ═════════════════════════════════════════════════════════════════════════════
# Report
# ═════════════════════════════════════════════════════════════════════════════
def _in_window(t: dict, since: datetime) -> bool:
    ts = t.get("exit_ts") or t.get("ts")
    try:
        return datetime.fromisoformat(ts) >= since
    except (TypeError, ValueError):
        return False


def report_summary(now: datetime, days: int) -> dict:
    """Trades closed in the last ``days`` → summary + insights + open trades."""
    trades = load_trades()
    since = now - timedelta(days=days)
    recent = [t for t in trades if t["status"] == "closed" and _in_window(t, since)]
    summary = summarize_journal(recent, JOURNAL_MIN_SAMPLES)
    return {
        "days": days,
        "generated_at": now.isoformat(),
        "summary": summary,
        "insights": journal_insights(summary),
        "open": [t for t in trades if t["status"] == "open"],
        "recent": recent[-20:],
    }


def today_stats(now: datetime) -> dict:
    """Trades opened / closed on ``now``'s Dhaka day (for the evening review)."""
    day = now.astimezone(pytz.timezone(DHAKA_TZ)).date()

    def on_day(ts: str | None) -> bool:
        try:
            return datetime.fromisoformat(ts).astimezone(pytz.timezone(DHAKA_TZ)).date() == day
        except (TypeError, ValueError):
            return False

    trades = load_trades()
    closed = [t for t in trades if t["status"] == "closed" and on_day(t.get("exit_ts"))]
    return {
        "opened": sum(t["status"] != "cancelled" and on_day(t.get("ts")) for t in trades),
        "closed": closed,
        "summary": summarize_journal(closed, JOURNAL_MIN_SAMPLES),
        "still_open": sum(t["status"] == "open" for t in trades),
    }


# ═════════════════════════════════════════════════════════════════════════════
# Cards
# ═════════════════════════════════════════════════════════════════════════════
def _context_lines(ctx: dict, asset: str) -> list[str]:
    if not ctx.get("state_fresh"):
        return ["❔ ATLAS state was unavailable or stale — graded as 'unknown'."]
    lines = [f"{stance_chip(ctx.get('stance'))} — {ctx.get('stance_reason') or ''}".rstrip(" —"),
             f"{ASSET_NAMES[asset]} bias {bias_value(ctx.get('bias'), ctx.get('bias_strength'))}"
             f"  →  {_ALIGN_TEXT[ctx.get('alignment', 'unknown')]}"]
    session = ctx.get("session_name")
    if session:
        q = ctx.get("session_quality")
        lines.append(f"Session: {session} · {QUALITY_DOT.get(q, '')} {q or ''}".rstrip())
    if ctx.get("next_event_name") and ctx.get("next_event_minutes") is not None:
        lines.append(f"News risk {ctx.get('news_risk_level')} · next "
                     f"{ctx['next_event_name']} in {ctx['next_event_minutes']} min")
    if ctx.get("price_stale"):
        lines.append("⚠ ATLAS price for this asset was stale at entry.")
    return lines


def opened_card(t: dict) -> dict:
    ctx = t.get("context") or {}
    against = ctx.get("alignment") == "against" or ctx.get("stance") == "STANDDOWN"
    fields = [("Entry", fmt_price(t["entry"]) + (" (ATLAS live)" if t.get("entry_source") == "atlas"
                                                  else ""), True),
              ("Stop", fmt_price(t.get("sl")), True),
              ("Target", fmt_price(t.get("tp")), True)]
    rp = risk_pct(t["side"], t["entry"], t.get("sl"))
    if rp is not None:
        fields.append(("Risk", f"{rp:.2f}% to stop", True))
    sections = [("🧭 ATLAS AT ENTRY", _context_lines(ctx, t["asset"]))]
    if t.get("note"):
        sections.append((None, [f"📝 {t['note']}"]))
    if ctx.get("stance") == "STANDDOWN":
        action = ["ATLAS says STAND DOWN — this trade breaks the plan. Smallest size, hard stop."]
    elif ctx.get("alignment") == "against":
        action = ["You're trading against the ATLAS bias — keep size small and respect the stop."]
    else:
        action = ["Manage the plan, not the P&L. Close it with /close #%d [price]." % t["id"]]
    if t.get("sl") is None:
        action.append("No stop logged — add one next time so the journal can measure R.")
    return card("📒", f"TRADE #{t['id']} OPENED", "warning" if against else "ok",
                f"{t['side'].upper()} {ASSET_NAMES[t['asset']]} @ {fmt_price(t['entry'])}",
                fields=fields, sections=sections, action=action,
                time=datetime.fromisoformat(t["ts"]))


def _held(minutes: int | None) -> str:
    if minutes is None:
        return "—"
    h, m = divmod(int(minutes), 60)
    d, h = divmod(h, 24)
    return f"{d}d {h}h" if d else f"{h}h {m:02d}m" if h else f"{m}m"


def closed_card(t: dict, summary: dict) -> dict:
    ctx = t.get("context") or {}
    icon = {"win": "✅ WIN", "loss": "❌ LOSS", "scratch": "➖ SCRATCH"}[t["result"]]
    head = f"{t['side'].upper()} {ASSET_NAMES[t['asset']]}  {t['pnl_pct']:+.2f}%"
    if t.get("r") is not None:
        head += f" · {t['r']:+.2f}R"
    lines = [f"{fmt_price(t['entry'])} → {fmt_price(t['exit'])} · held {_held(t.get('held_minutes'))}",
             f"At entry: {stance_chip(ctx.get('stance'))} · {_ALIGN_TEXT[ctx.get('alignment', 'unknown')]}"]
    if t.get("exit_note"):
        lines.append(f"📝 {t['exit_note']}")
    sev = {"win": "ok", "loss": "warning", "scratch": "info"}[t["result"]]
    return card("📒", f"TRADE #{t['id']} CLOSED", sev, head, tag=icon,
                sections=[(None, lines),
                          (f"📊 LAST {JOURNAL_REPORT_DAYS} DAYS", [stats_text(summary.get("all"))])],
                action=["Log the lesson while it's fresh — what would you repeat, what would you cut?"],
                time=datetime.fromisoformat(t["exit_ts"]))


def open_trades_card(trades: list[dict], state: dict | None, state_fresh: bool) -> dict:
    open_ = [t for t in trades if t["status"] == "open"]
    if not open_:
        return card("📒", "OPEN TRADES", "info", "No open trades",
                    sections=[(None, ["Log one with /long btc 97250 sl 96800"])], time=_now())
    lines = []
    for t in open_:
        line = (f"**#{t['id']}** {t['side'].upper()} {ASSET_NAMES[t['asset']]} @ "
                f"{fmt_price(t['entry'])}  · SL {fmt_price(t.get('sl'))}")
        snap = (state or {}).get(t["asset"]) or {}
        live = snap.get("price")
        if state_fresh and live and not snap.get("is_stale"):
            m = trade_metrics(t["side"], t["entry"], float(live), t.get("sl"), JOURNAL_SCRATCH_PCT)
            line += f"  · now {m['pnl_pct']:+.2f}%" + (f" / {m['r']:+.2f}R" if m["r"] is not None else "")
        else:
            line += "  · live P&L unavailable (ATLAS price stale)"
        lines.append(line)
    return card("📒", "OPEN TRADES", "info", f"{len(open_)} open", sections=[(None, lines)],
                action=["Close with /close #id [price] — price defaults to ATLAS live."],
                time=_now())


def journal_card(report: dict) -> dict:
    s = report["summary"]
    sections = [("📊 OVERALL", [stats_text(s["all"])])]
    labels = {"with": "✅ With bias", "against": "⚠️ Against bias", "neutral": "↔ Neutral bias",
              "unknown": "❔ Unknown"}
    al = s.get("by_alignment") or {}
    if al:
        sections.append(("🧭 VS ATLAS BIAS",
                         [f"{labels.get(k, k)}: {stats_text(v)}" for k, v in al.items()]))
    st = s.get("by_stance") or {}
    if st:
        sections.append(("🎯 BY STANCE AT ENTRY",
                         [f"{stance_chip(k) if k != 'unknown' else '❔ unknown'}: {stats_text(v)}"
                          for k, v in st.items()]))
    sq = s.get("by_session_quality") or {}
    if sq:
        sections.append(("⏰ BY SESSION",
                         [f"{QUALITY_DOT.get(k, '❔')} {k}: {stats_text(v)}" for k, v in sq.items()]))
    if report.get("open"):
        sections.append((None, [f"{len(report['open'])} trade(s) still open — /trades"]))
    action = report.get("insights") or ["Log every trade — the comparison only means something "
                                        f"after ~{JOURNAL_MIN_SAMPLES} closed trades."]
    return card("📒", "TRADE JOURNAL", "info", f"Last {report['days']} days", sections=sections,
                action=action, time=datetime.fromisoformat(report["generated_at"]))


def help_card() -> dict:
    lines = [
        "**/long btc 97250 sl 96800 tp 98500 note** — log a long (price optional = ATLAS live)",
        "**/short xau 4010 sl 4025** — log a short",
        "**/close #3 97800** — close trade 3 (or /close btc, price optional)",
        "**/cancel #3** — remove a trade logged by mistake",
        "**/trades** — open trades with live P&L",
        "**/journal 30** — your results vs ATLAS's bias and stance",
        "**/status** — ATLAS's current stance and bias",
    ]
    return card("📒", "COMMANDS", "info", "Trade journal + status",
                sections=[(None, lines)],
                action=["ATLAS never places trades — this only records the ones you take."],
                time=_now())


__all__ = [
    "append_event", "cancel_trade", "close_trade", "help_card", "journal_card", "load_trades",
    "open_trade", "open_trades_card", "read_events", "report_summary", "today_stats",
]


if __name__ == "__main__":
    from src.outputs.message_design import to_plain

    days = int(sys.argv[1]) if len(sys.argv) > 1 else JOURNAL_REPORT_DAYS
    print(to_plain(journal_card(report_summary(_now(), days))))
