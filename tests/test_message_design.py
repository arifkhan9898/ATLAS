"""Delivery-message redesign — the shared card system (Telegram HTML + Discord embed)."""
import re
from datetime import datetime

import pytz

from config import settings
from src.outputs import message_design as md

DHAKA = pytz.timezone("Asia/Dhaka")
T = DHAKA.localize(datetime(2026, 12, 15, 18, 30))


def _card(**kw):
    base = dict(tag="TAG **x**", sections=[("📅 SECTION", ["line **bold** & <tag>"])],
                fields=[("BTC", "📈 bullish", True), ("XAU", "📉 bearish", True)],
                action=["Do **this**."], time=T)
    base.update(kw)
    return md.card("🚨", "KIND", "critical", "Head & <line>", **base)


# ── chips ────────────────────────────────────────────────────────────────────
def test_bias_and_stance_chips():
    assert md.bias_value("BULLISH", 64) == "🟢 Bullish 64"
    assert md.bias_value("NEUTRAL", 12) == "⚪ Neutral"          # no conviction number
    assert md.bias_chip("BTC", "BEARISH", 55) == "🔴 **BTC** Bearish 55"
    assert md.stance_chip("STANDDOWN") == "🔴 **STANDDOWN**"
    assert md.dir_word("mixed") == "↔ mixed"
    assert md.is_divergence("bearish", "bullish") and not md.is_divergence("bullish", "bullish")
    assert md.impact_bar(3).count("█") == 3


# ── Telegram renderer ────────────────────────────────────────────────────────
def test_telegram_layout_escaping_and_bold():
    txt = md.to_telegram(_card())
    lines = txt.split("\n")
    assert lines[0].startswith("🚨 <b>ATLAS · KIND</b>") and "TAG <b>x</b>" in lines[0]
    assert lines[1] == "<b>Head &amp; &lt;line&gt;</b>"
    assert txt.count(md.DIVIDER) == 2                       # exactly two rules
    assert "line <b>bold</b> &amp; &lt;tag&gt;" in txt      # escaped, then bolded
    assert "<blockquote>▶ Do <b>this</b>.</blockquote>" in txt
    assert lines[-1] == "<i>ATLAS · advisory only · 18:30 Dhaka</i>"
    # Only Telegram's whitelisted tags ever appear.
    assert set(re.findall(r"</?([a-z]+)", txt)) <= {"b", "i", "blockquote", "a"}


def test_telegram_long_card_trims_lines_not_tags():
    many = [f"**row {i}** " + "x" * 60 for i in range(200)]
    txt = md.to_telegram(_card(sections=[("BIG", many)]))
    assert len(txt) <= 4096
    assert txt.count("<b>") == txt.count("</b>")             # no split tag
    assert "…" in txt and txt.endswith("Dhaka</i>")          # footer survives


def test_telegram_link_is_escaped():
    txt = md.to_telegram(_card(url='https://x.com/a?b=1&c="2"'))
    assert '<a href="https://x.com/a?b=1&amp;c=&quot;2&quot;">Read source →</a>' in txt


# ── Discord renderer ─────────────────────────────────────────────────────────
def test_discord_embed_shape_colour_and_limits():
    emb = md.to_discord(_card(url="https://x.com/a"))["embeds"][0]
    assert emb["title"].startswith("🚨 ATLAS · KIND") and "**" not in emb["title"]
    assert emb["description"].startswith("**Head & <line>**")   # markdown, not HTML
    assert emb["color"] == settings.DISCORD_COLOR_CRITICAL
    assert [f["name"] for f in emb["fields"]] == ["BTC", "XAU", "▶ Action"]
    assert emb["url"] == "https://x.com/a"
    assert emb["timestamp"] == T.isoformat()
    assert emb["footer"]["text"] == "ATLAS · advisory only · 18:30 Dhaka"
    huge = md.to_discord(_card(sections=[(None, ["y" * 5000])],
                               fields=[("F", "z" * 2000, False)] * 30))["embeds"][0]
    assert len(huge["description"]) <= 4096 and len(huge["fields"]) <= 25
    assert all(len(f["value"]) <= 1024 for f in huge["fields"])


def test_severity_palette():
    for sev, col in [("warning", settings.DISCORD_COLOR_HIGH), ("info", settings.DISCORD_COLOR_INFO),
                     ("notice", settings.DISCORD_COLOR_NOTICE), ("ok", settings.DISCORD_COLOR_OK)]:
        assert md.to_discord(md.card("x", "K", sev, "h"))["embeds"][0]["color"] == col


def test_plain_has_no_markup():
    txt = md.to_plain(_card())
    assert "**" not in txt and "<b>" not in txt and "▶ Do this." in txt


# ── breaking card ────────────────────────────────────────────────────────────
def test_breaking_card_carries_source_link_time_and_divergence():
    item = {"headline": "Hot CPI", "source": "Reuters", "score": 5, "link": "https://r.com/x",
            "direction": {"btc": "bearish", "xau": "bullish", "dxy": "bullish",
                          "theme": "hot inflation"},
            "published_dhaka": T}
    c = md.build_breaking_card(item)
    assert c["severity"] == "critical" and c["url"] == "https://r.com/x"
    txt = md.to_telegram(c)
    assert "Hot Inflation · Reuters · 18:30 Dhaka" in txt and "DIVERGENCE" in txt
    assert "Read source →" in txt and "3rd candle" in txt
    assert md.build_breaking_card({**item, "score": 4, "link": "javascript:x"})["url"] is None


def test_morning_brief_carries_stance_line():
    from src.engine.session import get_day_schedule
    from src.outputs import telegram as tg
    state = {"stance": "CAUTIOUS", "stance_reason": "Yellow session", "btc_bias": "BULLISH",
             "btc_bias_strength": 64, "btc_bias_reason": "Above VWAP", "xau_bias": "NEUTRAL",
             "xau_bias_strength": 5, "xau_bias_reason": "flat", "btc": {}, "xau": {},
             "last_updated": T.isoformat()}
    brief = tg.format_morning_brief(state, get_day_schedule(T), [])
    assert "STANCE AT" in brief and "<b>CAUTIOUS</b>" in brief
