"""ATLAS — one visual system for every pushed message (Telegram + Discord).

Every alert type builds ONE structured *card* (pure dict) and renders it twice:

  • ``to_telegram`` → Telegram HTML (bold header, sections, ▶ action blockquote,
    italic footer). ALL dynamic text is escaped here, so builders pass raw strings.
  • ``to_discord``  → a Discord webhook payload ``{"embeds": [...]}`` with a
    severity colour, inline BTC/XAU/DXY fields, an Action field, a timestamp and
    the same footer — the mirror is a first-class message, not stripped HTML.

Card shape::

    {
      "emoji": "⚠️", "kind": "PRE-EVENT WARNING", "severity": "warning",
      "tag": "🔴 TIER 1",              # optional badge after the title
      "headline": "CPI m/m in 45 min — 19:30 Dhaka",
      "sections": [(title | None, [line, ...]), ...],
      "fields": [(name, value, inline), ...],   # BTC / XAU / DXY etc.
      "action": [line, ...],                    # what to do — always last
      "url": "https://…" | None, "url_label": "Read source",
      "time": datetime | None,                  # Dhaka-aware; footer + timestamp
    }

Inline ``**bold**`` in any text renders as <b> on Telegram and stays ** on Discord.
Pure and network-free.
"""
from __future__ import annotations

import re
from datetime import datetime

from config.settings import (
    DISCORD_COLOR_CRITICAL,
    DISCORD_COLOR_HIGH,
    DISCORD_COLOR_INFO,
    DISCORD_COLOR_NOTICE,
    DISCORD_COLOR_OK,
)

# ── Severity palette (one meaning on both channels; values in settings) ─────
SEVERITY_COLOR = {
    "critical": DISCORD_COLOR_CRITICAL,   # STANDDOWN, score-5 news, SHOCK print
    "warning": DISCORD_COLOR_HIGH,        # pre-event, score-4 news, STRONG print, CAUTIOUS
    "info": DISCORD_COLOR_INFO,           # morning brief, evening review
    "notice": DISCORD_COLOR_NOTICE,       # delivery-gap / ops notices
    "ok": DISCORD_COLOR_OK,               # reserved (positive confirmations)
}

DIVIDER = "━" * 18
FOOTER = "ATLAS · advisory only"

BIAS_DOT = {"BULLISH": "🟢", "BEARISH": "🔴", "NEUTRAL": "⚪"}
STANCE_DOT = {"AGGRESSIVE": "🟢", "CAUTIOUS": "🟠", "STANDDOWN": "🔴"}
QUALITY_DOT = {"GREEN": "🟢", "YELLOW": "🟡", "RED": "🔴"}
TIER_DOT = {1: "🔴", 2: "🟠", 3: "🟡"}
DIR_WORD = {"bullish": "📈 bullish", "bearish": "📉 bearish", "mixed": "↔ mixed"}

# Discord hard limits (clamped so a long payload is never rejected).
_D_TITLE, _D_DESC, _D_FIELD_NAME, _D_FIELD_VALUE = 256, 4096, 256, 1024
_T_MAX = 4096  # Telegram message limit


# ═════════════════════════════════════════════════════════════════════════════
# Shared phrase helpers — the SAME wording on every message
# ═════════════════════════════════════════════════════════════════════════════
def bias_value(bias: str | None, strength) -> str:
    """``🟢 Bullish 64`` — strength only for a directional lean."""
    b = (bias or "NEUTRAL").upper()
    text = f"{BIAS_DOT.get(b, '⚪')} {b.title()}"
    if b in ("BULLISH", "BEARISH") and isinstance(strength, (int, float)):
        text += f" {int(strength)}"
    return text


def bias_chip(asset: str, bias: str | None, strength) -> str:
    """``🟢 **BTC** Bullish 64`` — the same bias wording, labelled with its asset."""
    dot, _, rest = bias_value(bias, strength).partition(" ")
    return f"{dot} **{asset}** {rest}"


def stance_chip(stance: str | None) -> str:
    s = (stance or "?").upper()
    return f"{STANCE_DOT.get(s, '⚪')} **{s}**"


def dir_word(direction: str | None) -> str:
    return DIR_WORD.get(direction or "mixed", DIR_WORD["mixed"])


def impact_bar(score: int) -> str:
    score = max(0, min(5, int(score)))
    return "█" * score + "░" * (5 - score)


def is_divergence(btc_dir: str | None, xau_dir: str | None) -> bool:
    return {btc_dir, xau_dir} == {"bullish", "bearish"}


DIVERGENCE_LINE = "⚡ **DIVERGENCE** — BTC and gold expected to move in opposite directions"


def card(emoji: str, kind: str, severity: str, headline: str, *, tag: str | None = None,
         sections=None, fields=None, action=None, url: str | None = None,
         url_label: str = "Read source", time: datetime | None = None) -> dict:
    """Assemble a card dict (see module docstring)."""
    return {"emoji": emoji, "kind": kind, "severity": severity, "tag": tag,
            "headline": headline, "sections": list(sections or []),
            "fields": list(fields or []), "action": list(action or []),
            "url": url, "url_label": url_label, "time": time}


# ═════════════════════════════════════════════════════════════════════════════
# Renderers
# ═════════════════════════════════════════════════════════════════════════════
def _esc(text: str) -> str:
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


_BOLD = re.compile(r"\*\*(.+?)\*\*")


def _tg(text: str) -> str:
    """Escape, then turn **x** into <b>x</b>."""
    return _BOLD.sub(r"<b>\1</b>", _esc(text))


def _plain(text: str) -> str:
    return _BOLD.sub(r"\1", str(text))


def _footer(c: dict) -> str:
    t = c.get("time")
    return f"{FOOTER} · {t:%H:%M} Dhaka" if isinstance(t, datetime) else FOOTER


def to_telegram(c: dict) -> str:
    """Card → Telegram HTML (parse_mode=HTML).

    Layout: title (+tag) · bold headline · ━ · fields line · sections (blank-line
    separated) · ━ · ▶ action blockquote · source link · italic footer.

    Over Telegram's 4096 limit, whole section lines are dropped from the end
    (marked "…") so a cut can never split an HTML tag — a malformed message
    would be rejected outright by Telegram.
    """
    text = _render_telegram(c)
    if len(text) <= _T_MAX:
        return text
    sections = [(t, list(lines)) for t, lines in c["sections"]]
    while len(text) > _T_MAX and any(lines for _, lines in sections):
        idx = max(i for i, (_, lines) in enumerate(sections) if lines)
        sections[idx][1].pop()
        trimmed = [(t, lines + (["…"] if i == idx else [])) for i, (t, lines) in enumerate(sections)]
        text = _render_telegram({**c, "sections": trimmed})
    return text if len(text) <= _T_MAX else _render_telegram({**c, "sections": [], "fields": []})


def _render_telegram(c: dict) -> str:
    title = f"{c['emoji']} <b>ATLAS · {_esc(c['kind'])}</b>"
    if c.get("tag"):
        title += f"   {_tg(c['tag'])}"
    out = [title, f"<b>{_tg(c['headline'])}</b>"]
    body: list[list[str]] = []
    inline = [f for f in c["fields"] if f[2]]
    block = [f for f in c["fields"] if not f[2]]
    if inline:
        body.append(["   ".join(f"<b>{_esc(n)}</b> {_tg(v)}" for n, v, _ in inline)])
    if block:
        body.append([f"<b>{_esc(n)}:</b> {_tg(v)}" for n, v, _ in block])
    for title_, lines in c["sections"]:
        chunk = [f"<b>{_tg(title_)}</b>"] if title_ else []
        body.append(chunk + [_tg(line) for line in lines])
    if body:
        out.append(DIVIDER)
        for k, chunk in enumerate(body):
            if k:
                out.append("")          # blank line between blocks
            out += chunk
    if c["action"]:
        out.append(DIVIDER)
        out.append("<blockquote>" + "\n".join("▶ " + _tg(a) for a in c["action"]) + "</blockquote>")
    if c.get("url"):
        href = _esc(c["url"]).replace('"', "&quot;")
        out.append(f'<a href="{href}">{_esc(c["url_label"])} →</a>')
    out.append(f"<i>{_esc(_footer(c))}</i>")
    return "\n".join(out)


def to_discord(c: dict) -> dict:
    """Card → Discord webhook payload ``{"embeds": [embed]}``."""
    title = f"{c['emoji']} ATLAS · {c['kind']}" + (f"  {_plain(c['tag'])}" if c.get("tag") else "")
    desc = [f"**{_plain(c['headline'])}**"]
    for title_, lines in c["sections"]:
        desc.append("")
        if title_:
            desc.append(f"**{_plain(title_)}**")
        desc += [str(line) for line in lines]
    fields = [{"name": str(n)[:_D_FIELD_NAME], "value": (str(v) or "—")[:_D_FIELD_VALUE],
               "inline": bool(i)} for n, v, i in c["fields"]]
    if c["action"]:
        fields.append({"name": "▶ Action", "value": "\n".join(c["action"])[:_D_FIELD_VALUE],
                       "inline": False})
    embed = {
        "title": title[:_D_TITLE],
        "description": "\n".join(desc)[:_D_DESC],
        "color": SEVERITY_COLOR.get(c["severity"], SEVERITY_COLOR["info"]),
        "fields": fields[:25],
        "footer": {"text": _footer(c)},
    }
    if c.get("url"):
        embed["url"] = c["url"]
    if isinstance(c.get("time"), datetime) and c["time"].tzinfo is not None:
        embed["timestamp"] = c["time"].isoformat()
    return {"embeds": [embed]}


def to_plain(c: dict) -> str:
    """Card → plain text (logs / any channel without formatting)."""
    lines = [f"{c['emoji']} ATLAS · {c['kind']}" + (f"  {_plain(c['tag'])}" if c.get("tag") else ""),
             _plain(c["headline"])]
    for n, v, _ in c["fields"]:
        lines.append(f"{n}: {v}")
    for title_, body in c["sections"]:
        if title_:
            lines.append(_plain(title_))
        lines += [_plain(x) for x in body]
    lines += ["▶ " + _plain(a) for a in c["action"]]
    if c.get("url"):
        lines.append(c["url"])
    lines.append(_footer(c))
    return "\n".join(lines)


# ═════════════════════════════════════════════════════════════════════════════
# Breaking news card (shared by news.py → Telegram and discord.py → embed)
# ═════════════════════════════════════════════════════════════════════════════
def build_breaking_card(item: dict) -> dict:
    """§9 Type C — headline, impact, source/time, BTC/XAU/DXY, action, source link."""
    score = int(item.get("score", 0))
    direction = item.get("direction") or {}
    when = item.get("published_dhaka") or item.get("seen_at")
    when = when if isinstance(when, datetime) else None
    theme = direction.get("theme", "general")
    meta = f"{theme.title()} · {item.get('source', '?')}" + (f" · {when:%H:%M} Dhaka" if when else "")
    lines = [meta]
    if is_divergence(direction.get("btc"), direction.get("xau")):
        lines.append(DIVERGENCE_LINE)
    link = item.get("link") or None
    return card(
        "🚨", "BREAKING", "critical" if score >= 5 else "warning",
        str(item.get("headline", "")),
        tag=f"IMPACT {score}/5 {impact_bar(score)}",
        fields=[("BTC", dir_word(direction.get("btc")), True),
                ("XAU", dir_word(direction.get("xau")), True),
                ("DXY", dir_word(direction.get("dxy")), True)],
        sections=[(None, lines)],
        action=["Wait for the 3rd candle — don't chase the first spike."],
        url=link if isinstance(link, str) and link.startswith("http") else None,
        time=when,
    )
