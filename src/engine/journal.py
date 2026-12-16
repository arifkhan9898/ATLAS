"""ATLAS — trade journal, pure layer (no I/O, no network).

The trader logs their OWN trades (Telegram ``/long`` ``/short`` ``/close`` or the
API). Each trade is stamped at entry with what ATLAS was saying — stance, the
asset's bias, session quality, news risk — so the report can answer the one
question outcome tracking cannot: *does the trader do better when they trade
with ATLAS than against it?*

Storage is an append-only event log (``open`` / ``close`` / ``cancel`` lines,
see src/outputs/journal_log.py); ``replay`` folds it back into trades. Nothing
here places, sizes or manages a trade — ATLAS stays advisory (CLAUDE.md §2.1).
"""
from __future__ import annotations

import re
from datetime import datetime

ASSET_ALIASES = {
    "btc": "btc", "bitcoin": "btc", "btcusdt": "btc", "btcusd": "btc",
    "xau": "xau", "gold": "xau", "xauusd": "xau", "paxg": "xau", "paxgusdt": "xau",
}
ASSET_NAMES = {"btc": "BTC", "xau": "XAU"}
SIDES = ("long", "short")


# ═════════════════════════════════════════════════════════════════════════════
# Command parsing (Telegram text → structured command)
# ═════════════════════════════════════════════════════════════════════════════
def _num(token: str) -> float | None:
    try:
        value = float(token.replace(",", ""))
    except ValueError:
        return None
    return value if value > 0 else None


def parse_command(text: str) -> dict:
    """Parse one Telegram command. Always returns a dict with ``cmd``.

    ``{"cmd": "error", "error": "..."}`` on bad input (the reply explains usage).

    /long  <asset> [price] [sl X] [tp X] [note…]
    /short <asset> [price] [sl X] [tp X] [note…]
    /close [#id | asset] [price] [note…]
    /cancel <#id>   ·   /trades   ·   /journal [days]   ·   /status   ·   /help
    """
    tokens = (text or "").strip().split()
    if not tokens or not tokens[0].startswith("/"):
        return {"cmd": "ignore"}
    cmd = tokens[0][1:].split("@", 1)[0].lower()   # "/long@AtlasBot" → "long"
    args = tokens[1:]

    if cmd in SIDES:
        if not args or args[0].lower() not in ASSET_ALIASES:
            return {"cmd": "error",
                    "error": f"Usage: /{cmd} btc|xau [price] [sl X] [tp X] [note]"}
        out = {"cmd": "open", "side": cmd, "asset": ASSET_ALIASES[args[0].lower()],
               "entry": None, "sl": None, "tp": None, "note": None}
        rest = args[1:]
        if rest and _num(rest[0]) is not None:
            out["entry"] = _num(rest.pop(0))
        note: list[str] = []
        while rest:
            tok = rest.pop(0)
            key = tok.lower()
            if key in ("sl", "tp") and rest and _num(rest[0]) is not None:
                out[key] = _num(rest.pop(0))
            else:
                note.append(tok)
        out["note"] = " ".join(note) or None
        return out

    if cmd == "close":
        out = {"cmd": "close", "id": None, "asset": None, "exit": None, "note": None}
        rest = list(args)
        if rest and re.fullmatch(r"#\d+", rest[0]):
            out["id"] = int(rest.pop(0)[1:])
        elif rest and rest[0].lower() in ASSET_ALIASES:
            out["asset"] = ASSET_ALIASES[rest.pop(0).lower()]
        elif len(rest) >= 2 and rest[0].isdigit() and _num(rest[1]) is not None:
            out["id"] = int(rest.pop(0))           # "/close 3 97800" → trade #3
        if rest and _num(rest[0]) is not None:
            out["exit"] = _num(rest.pop(0))
        out["note"] = " ".join(rest) or None
        return out

    if cmd == "cancel":
        if args and re.fullmatch(r"#?\d+", args[0]):
            return {"cmd": "cancel", "id": int(args[0].lstrip("#"))}
        return {"cmd": "error", "error": "Usage: /cancel #id  (removes a trade logged by mistake)"}

    if cmd == "journal":
        days = int(args[0]) if args and args[0].isdigit() else None
        return {"cmd": "journal", "days": days}

    if cmd in ("trades", "status", "help", "start"):
        return {"cmd": "help" if cmd == "start" else cmd}
    return {"cmd": "error", "error": f"Unknown command /{cmd}. Send /help for the list."}


# ═════════════════════════════════════════════════════════════════════════════
# Entry context + trade maths
# ═════════════════════════════════════════════════════════════════════════════
def alignment(side: str, bias: str | None) -> str:
    """with / against / neutral — the trade's direction vs ATLAS's bias for that asset."""
    if bias == "BULLISH":
        return "with" if side == "long" else "against"
    if bias == "BEARISH":
        return "with" if side == "short" else "against"
    return "neutral"


def entry_context(state: dict | None, asset: str, side: str, *, state_fresh: bool) -> dict:
    """Snapshot of what ATLAS said at entry. Honest when there is no fresh state:
    ``state_fresh=False`` is recorded, and such trades are graded under "unknown"."""
    if not state:
        return {"state_fresh": False, "alignment": "unknown"}
    other = "xau" if asset == "btc" else "btc"
    snap = state.get(asset) or {}
    checklist = state.get("aggressive_checklist") or {}
    bias = state.get(f"{asset}_bias")
    return {
        "state_fresh": bool(state_fresh),
        "stance": state.get("stance"),
        "stance_reason": state.get("stance_reason"),
        "session_name": state.get("session_name"),
        "session_quality": state.get("session_quality"),
        "news_risk_level": state.get("news_risk_level"),
        "next_event_name": state.get("next_event_name"),
        "next_event_minutes": state.get("next_event_minutes"),
        "standdown_active": bool(state.get("standdown_active")),
        "bias": bias,
        "bias_strength": state.get(f"{asset}_bias_strength"),
        "other_bias": state.get(f"{other}_bias"),
        "checklist_met": checklist.get("met"),
        "checklist_total": checklist.get("total"),
        "atlas_price": snap.get("price"),
        "price_stale": bool(snap.get("is_stale")),
        "alignment": alignment(side, bias) if state_fresh else "unknown",
    }


def trade_metrics(side: str, entry: float, exit_: float, sl: float | None,
                  scratch_pct: float) -> dict:
    """Direction-signed % P&L, R multiple (when a valid stop exists) and result."""
    sign = 1 if side == "long" else -1
    pnl_pct = (exit_ - entry) / entry * 100 * sign
    r = None
    if sl is not None:
        risk = (entry - sl) * sign
        if risk > 0:
            r = (exit_ - entry) * sign / risk
    result = "win" if pnl_pct > scratch_pct else "loss" if pnl_pct < -scratch_pct else "scratch"
    return {"pnl_pct": round(pnl_pct, 4), "r": None if r is None else round(r, 3),
            "result": result}


def risk_pct(side: str, entry: float, sl: float | None) -> float | None:
    """Distance to the stop as % of entry (None without a valid stop)."""
    if sl is None:
        return None
    risk = (entry - sl) * (1 if side == "long" else -1)
    return round(risk / entry * 100, 3) if risk > 0 else None


def validate_stops(side: str, entry: float, sl: float | None, tp: float | None) -> str | None:
    """A stop on the wrong side of entry is almost always a typo — reject it."""
    if sl is not None and ((side == "long" and sl >= entry) or (side == "short" and sl <= entry)):
        return f"Stop {sl:g} is on the wrong side of a {side} entry at {entry:g}."
    if tp is not None and ((side == "long" and tp <= entry) or (side == "short" and tp >= entry)):
        return f"Target {tp:g} is on the wrong side of a {side} entry at {entry:g}."
    return None


# ═════════════════════════════════════════════════════════════════════════════
# Event log → trades
# ═════════════════════════════════════════════════════════════════════════════
def replay(events: list[dict], scratch_pct: float) -> list[dict]:
    """Fold open/close/cancel events into trades (oldest first). Malformed or
    out-of-order events are skipped, never raised on."""
    trades: dict[int, dict] = {}
    for ev in events:
        kind, tid = ev.get("event"), ev.get("id")
        if not isinstance(tid, int):
            continue
        if kind == "open" and tid not in trades:
            trades[tid] = {**{k: v for k, v in ev.items() if k != "event"}, "status": "open"}
        elif kind == "close" and trades.get(tid, {}).get("status") == "open":
            t = trades[tid]
            try:
                metrics = trade_metrics(t["side"], float(t["entry"]), float(ev["exit"]),
                                        t.get("sl"), scratch_pct)
                held = (datetime.fromisoformat(ev["ts"]) - datetime.fromisoformat(t["ts"]))
            except (KeyError, TypeError, ValueError, ZeroDivisionError):
                continue
            t.update(status="closed", exit=float(ev["exit"]), exit_ts=ev["ts"],
                     exit_source=ev.get("exit_source"), exit_note=ev.get("note"),
                     held_minutes=round(held.total_seconds() / 60), **metrics)
        elif kind == "cancel" and tid in trades:
            trades[tid]["status"] = "cancelled"
    return [trades[k] for k in sorted(trades)]


def next_trade_id(events: list[dict]) -> int:
    ids = [e["id"] for e in events if isinstance(e.get("id"), int)]
    return max(ids, default=0) + 1


# ═════════════════════════════════════════════════════════════════════════════
# Report
# ═════════════════════════════════════════════════════════════════════════════
def _stats(trades: list[dict], min_samples: int) -> dict:
    wins = sum(t["result"] == "win" for t in trades)
    losses = sum(t["result"] == "loss" for t in trades)
    rs = [t["r"] for t in trades if t.get("r") is not None]
    pnl = [t["pnl_pct"] for t in trades]
    return {
        "n": len(trades), "wins": wins, "losses": losses,
        "scratches": len(trades) - wins - losses,
        "win_rate": round(wins / (wins + losses), 4) if wins + losses else None,
        "avg_pnl_pct": round(sum(pnl) / len(pnl), 4) if pnl else None,
        "n_r": len(rs),
        "avg_r": round(sum(rs) / len(rs), 3) if rs else None,
        "total_r": round(sum(rs), 3) if rs else None,
        "low_sample": len(trades) < min_samples,
    }


def _bucket(trades: list[dict], key, min_samples: int) -> dict:
    groups: dict[str, list[dict]] = {}
    for t in trades:
        groups.setdefault(str(key(t)), []).append(t)
    return {k: _stats(v, min_samples) for k, v in sorted(groups.items())}


def summarize_journal(trades: list[dict], min_samples: int) -> dict:
    """Closed trades → overall stats + the comparisons that matter."""
    closed = [t for t in trades if t.get("status") == "closed"]
    ctx = lambda t: t.get("context") or {}  # noqa: E731
    return {
        "all": _stats(closed, min_samples),
        "by_alignment": _bucket(closed, lambda t: ctx(t).get("alignment", "unknown"), min_samples),
        "by_stance": _bucket(closed, lambda t: ctx(t).get("stance") or "unknown", min_samples),
        "by_session_quality": _bucket(closed, lambda t: ctx(t).get("session_quality") or "unknown",
                                      min_samples),
        "by_asset": _bucket(closed, lambda t: t.get("asset"), min_samples),
        "by_side": _bucket(closed, lambda t: t.get("side"), min_samples),
    }


def stats_text(s: dict | None) -> str:
    """'58% win (7/12) · +0.42R avg · +5.0R total · small sample'."""
    if not s or not s.get("n"):
        return "no closed trades"
    decided = s["wins"] + s["losses"]
    wr = "—" if s["win_rate"] is None else f"{s['win_rate'] * 100:.0f}%"
    text = f"{wr} win ({s['wins']}/{decided})"
    if s.get("avg_r") is not None:
        text += f" · {s['avg_r']:+.2f}R avg · {s['total_r']:+.1f}R total"
    elif s.get("avg_pnl_pct") is not None:
        text += f" · {s['avg_pnl_pct']:+.2f}% avg"
    if s.get("low_sample"):
        text += " · small sample"
    return text


def _full_r(s: dict) -> bool:
    return s.get("avg_r") is not None and s["n_r"] == s["n"]


def journal_insights(summary: dict) -> list[str]:
    """Plain-language takeaways; only stated when both sides have trades."""
    lines: list[str] = []
    al = summary.get("by_alignment") or {}
    w, a = al.get("with"), al.get("against")
    if w and a:
        key = "avg_r" if _full_r(w) and _full_r(a) else "avg_pnl_pct"  # same unit both sides
        sw, sa = w.get(key), a.get(key)
        if sw is not None and sa is not None:
            verdict = ("you do better WITH the ATLAS bias" if sw > sa
                       else "trading against the bias is working for you — so far")
            small = " (small sample — keep logging)" if w["low_sample"] or a["low_sample"] else ""
            lines.append(f"{verdict[0].upper()}{verdict[1:]}{small}.")
    st = summary.get("by_stance") or {}
    sd = st.get("STANDDOWN")
    if sd and sd["n"]:
        lines.append(f"{sd['n']} trade(s) taken during STANDDOWN: {stats_text(sd)}.")
    return lines
