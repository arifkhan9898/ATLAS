"""Session 4 tests — the Telegram Morning Brief (pure Layer A).

Hammers the formatting + derivation functions that decide what the 06:00 brief
says: day posture from the event mix, blackout windows, event / session-plan /
bias lines, the full assembled brief (posture header, the "will evolve" caveat,
the bottom line, the no-events path), and HTML escaping. Layer B is network and
is NOT exercised here, except the missing-secret no-op path of
send_telegram_message, which is forced (monkeypatched) so no real API is hit.

No network, no wall clock — all datetimes are built with a fixed +06:00 offset
(Asia/Dhaka has no DST) so they match the modules' pytz Asia/Dhaka exactly.
"""
from datetime import datetime, timedelta, timezone

import pytest

from config import settings
from src.engine.session import get_day_schedule
from src.outputs import telegram as tg

DHAKA = timezone(timedelta(hours=6))


# ── Factories ─────────────────────────────────────────────────────────────────
def event(
    name="US CPI Inflation Data (Jun)",
    dt="2026-07-14T18:30:00+06:00",
    tier=1,
    btc="bearish",
    xau="bullish",
) -> dict:
    """Build a calendar-shaped event dict (mirrors config/events_2026 schema)."""
    return {
        "event_id": "TEST_EVENT",
        "name": name,
        "datetime_dhaka": dt,
        "tier": tier,
        "affects": ["BTCUSDT", "PAXGUSDT"],
        "btc_dir_if_hot": btc,
        "xau_dir_if_hot": xau,
        "forecast": None,
        "previous": None,
    }


def atlas_state(
    btc_bias="BULLISH",
    btc_strength=68,
    btc_reason="Above VWAP, +1.2% 1h momentum",
    btc_stale=False,
    xau_bias="NEUTRAL",
    xau_strength=14,
    xau_reason="flat across signals — no clear lean",
    xau_stale=False,
    last_updated="2026-07-14T06:00:00+06:00",
) -> dict:
    """Minimal §5-shaped AtlasState slice the brief reads from."""
    return {
        "btc_bias": btc_bias,
        "btc_bias_strength": btc_strength,
        "btc_bias_reason": btc_reason,
        "xau_bias": xau_bias,
        "xau_bias_strength": xau_strength,
        "xau_bias_reason": xau_reason,
        "btc": {"is_stale": btc_stale},
        "xau": {"is_stale": xau_stale},
        "last_updated": last_updated,
    }


# A known weekday (2026-07-14 is a Tuesday) → uncapped GREEN windows for plans.
WEEKDAY_NOON = datetime(2026, 7, 14, 12, 0, tzinfo=DHAKA)


# ═════════════════════════════════════════════════════════════════════════════
# derive_day_posture
# ═════════════════════════════════════════════════════════════════════════════
def test_posture_no_events_is_clear_day():
    p = tg.derive_day_posture([])
    assert p["label"] == "CLEAR DAY"
    assert p["emoji"]
    assert "catalyst" in p["directive"].lower()


def test_posture_tier2_only_is_normal_day():
    p = tg.derive_day_posture([event(name="US PPI (Jun)", tier=2)])
    assert p["label"] == "NORMAL DAY"


def test_posture_one_tier1_is_cautious_day_and_names_event():
    p = tg.derive_day_posture([event(name="US Core PCE", tier=1)])
    assert p["label"] == "CAUTIOUS DAY"
    assert "US Core PCE" in p["directive"]
    # CAUTIOUS directive names the blackout span (18:30 event → 18:00–19:00).
    assert "18:00" in p["directive"] and "19:00" in p["directive"]


def test_posture_two_tier1_is_high_alert_day():
    p = tg.derive_day_posture(
        [event(name="US CPI", tier=1), event(name="FOMC", tier=1)]
    )
    assert p["label"] == "HIGH-ALERT DAY"
    assert "2" in p["directive"]


# ═════════════════════════════════════════════════════════════════════════════
# compute_blackout_window
# ═════════════════════════════════════════════════════════════════════════════
def test_blackout_standard_event():
    dt = datetime(2026, 7, 14, 18, 30, tzinfo=DHAKA)
    assert tg.compute_blackout_window(dt) == ("18:00", "19:00")


def test_blackout_uses_settings_constants():
    # Window must equal [-STANDDOWN, +POST_EVENT] exactly (no magic numbers).
    dt = datetime(2026, 7, 14, 12, 0, tzinfo=DHAKA)
    start, end = tg.compute_blackout_window(dt)
    exp_start = (dt - timedelta(minutes=settings.STANDDOWN_MINUTES)).strftime("%H:%M")
    exp_end = (dt + timedelta(minutes=settings.POST_EVENT_BLACKOUT_MINUTES)).strftime("%H:%M")
    assert (start, end) == (exp_start, exp_end)


def test_blackout_near_midnight_clamps_to_same_day():
    # 00:00 event would start at 23:30 the previous day; clamp to "00:00" instead.
    dt = datetime(2026, 7, 30, 0, 0, tzinfo=DHAKA)
    start, end = tg.compute_blackout_window(dt)
    assert start == "00:00"
    assert end == "00:30"


def test_blackout_late_night_clamps_end_within_day():
    dt = datetime(2026, 7, 14, 23, 50, tzinfo=DHAKA)
    start, end = tg.compute_blackout_window(dt)
    assert start == "23:20"
    assert end == "23:59"  # +30m would spill to next day → clamped


# ═════════════════════════════════════════════════════════════════════════════
# format_event_line
# ═════════════════════════════════════════════════════════════════════════════
def test_event_line_pce_shows_divergence_and_blackout():
    line = tg.format_event_line(
        event(name="US Core PCE Price Index (May)", tier=1, btc="bearish", xau="bullish")
    )
    assert "🔴" in line
    assert "US Core PCE" in line
    assert "BTC 📉 bearish" in line and "XAU 📈 bullish" in line
    assert "divergence" in line
    assert "Blackout 18:00–19:00" in line


def test_event_line_tier3_has_no_divergence_no_blackout():
    line = tg.format_event_line(
        event(name="US Consumer Confidence", tier=3, btc="bearish", xau="bullish")
    )
    assert "🟡" in line
    assert "divergence" not in line         # not a CPI/PCE-family print
    assert "Blackout" not in line           # only Tier 1 gets a blackout line


def test_event_line_nfp_opposing_but_not_inflation_has_no_divergence():
    # NFP isn't CPI/PCE family → no divergence tag even with directional legs.
    line = tg.format_event_line(
        event(name="US Non-Farm Payrolls (Jun)", tier=1, btc="bearish", xau="mixed")
    )
    assert "divergence" not in line
    assert "↔ mixed" in line                 # mixed leg renders the ↔ marker


# ═════════════════════════════════════════════════════════════════════════════
# format_session_plan
# ═════════════════════════════════════════════════════════════════════════════
def test_session_plan_greens_first_reds_omitted():
    schedule = get_day_schedule(WEEKDAY_NOON)
    plan = tg.format_session_plan(schedule, [])
    # Greens are led; the dead RED zones are dropped entirely.
    assert "🟢 **09:00–11:00**  Asia Momentum" in plan
    # Back-to-back greens merge into one block.
    assert "London Open → London/NY Overlap" in plan
    assert "Dead Zone" not in plan
    assert "NY Close" not in plan
    # The green lines precede the reduced-size (yellow) line.
    assert plan.index("🟢") < plan.index("Reduced size:")


def test_session_plan_injects_labeled_blackout_for_tier1():
    schedule = get_day_schedule(WEEKDAY_NOON)
    plan = tg.format_session_plan(
        schedule, [event(name="US Core PCE", tier=1)]
    )
    assert "⛔ **18:00–19:00**  BLACKOUT · US Core PCE" in plan


def test_session_plan_no_blackout_for_tier2():
    schedule = get_day_schedule(WEEKDAY_NOON)
    plan = tg.format_session_plan(schedule, [event(name="US PPI", tier=2)])
    assert "BLACKOUT" not in plan


# ═════════════════════════════════════════════════════════════════════════════
# format_bias_line
# ═════════════════════════════════════════════════════════════════════════════
def test_bias_line_bullish_emoji_and_strength():
    line = tg.format_bias_line("BTC", "BULLISH", 68, "Above VWAP, +1.2% 1h momentum")
    assert line.startswith("🟢 **BTC**")
    assert "Bullish 68" in line              # conviction shown for directional bias
    assert "above VWAP" in line              # first clause only, lower-cased lead


def test_bias_line_bearish_emoji():
    line = tg.format_bias_line("XAU", "BEARISH", 55, "Below VWAP")
    assert "🔴" in line
    assert "Bearish" in line


def test_bias_line_neutral_emoji_no_strength():
    line = tg.format_bias_line("XAU", "NEUTRAL", 12, "flat across signals — no clear lean")
    assert "⚪" in line
    assert "Neutral" in line
    assert "12" not in line                  # NEUTRAL has no conviction number


def test_bias_line_stale_appends_note():
    line = tg.format_bias_line("BTC", "BULLISH", 68, "Above VWAP", is_stale=True)
    assert "data stale" in line


# ═════════════════════════════════════════════════════════════════════════════
# format_morning_brief
# ═════════════════════════════════════════════════════════════════════════════
def test_morning_brief_full_render_has_all_sections():
    schedule = get_day_schedule(WEEKDAY_NOON)
    events = [event(name="US Core PCE Price Index (Jun)", tier=1)]
    brief = tg.format_morning_brief(atlas_state(), schedule, events)

    assert "ATLAS · MORNING BRIEF" in brief
    assert "CAUTIOUS DAY" in brief                 # posture header (1 Tier 1)
    assert "TODAY'S EVENTS" in brief
    assert "US Core PCE" in brief
    assert "SESSION PLAN" in brief
    assert "OPENING BIAS (06:00 — will evolve)" in brief   # the honesty caveat
    assert "<blockquote>▶" in brief                 # action block
    assert "advisory only" in brief                # standard footer
    assert "Check the dashboard before every entry." in brief


def test_morning_brief_no_events_prints_none_scheduled():
    schedule = get_day_schedule(WEEKDAY_NOON)
    brief = tg.format_morning_brief(atlas_state(), schedule, [])
    assert "None scheduled — no high-impact catalysts." in brief
    assert "CLEAR DAY" in brief


def test_morning_brief_flags_stale_bias():
    schedule = get_day_schedule(WEEKDAY_NOON)
    brief = tg.format_morning_brief(atlas_state(btc_stale=True), schedule, [])
    assert "data stale" in brief


# ═════════════════════════════════════════════════════════════════════════════
# html_escape
# ═════════════════════════════════════════════════════════════════════════════
def test_html_escape_handles_all_three_chars():
    assert tg.html_escape("Tom & Jerry <b>x</b>") == "Tom &amp; Jerry &lt;b&gt;x&lt;/b&gt;"


def test_html_escape_ampersand_first_no_double_escape():
    # '&' must be escaped before '<'/'>' so we never produce '&amp;lt;'.
    assert tg.html_escape("a & b") == "a &amp; b"
    assert "&amp;lt;" not in tg.html_escape("<")


def test_event_line_escapes_dynamic_name():
    # Event lines are raw card text; escaping happens once, in the renderer.
    brief = tg.format_morning_brief(
        atlas_state(), get_day_schedule(WEEKDAY_NOON), [event(name="Risk & <War>", tier=1)]
    )
    assert "&amp;" in brief
    assert "&lt;War&gt;" in brief
    assert "<War>" not in brief


# ═════════════════════════════════════════════════════════════════════════════
# send_telegram_message — missing-secret no-op (forced; never hits the network)
# ═════════════════════════════════════════════════════════════════════════════
def test_send_missing_secret_is_noop_returns_false(monkeypatch):
    import asyncio

    # Force creds absent regardless of the local .env so no API call is made.
    monkeypatch.setattr(tg, "get_secret", lambda name: None)
    result = asyncio.run(tg.send_telegram_message("hello"))
    assert result is False


# ═════════════════════════════════════════════════════════════════════════════
# send_telegram_message — the log line names the message TYPE (``label``).
# Regression: this generic sender is reused for the breaking-news (Type C) alert,
# so its success/no-creds logs must NOT hard-code "Morning Brief" (which read as a
# mislabel when a breaking alert was sent). httpx is stubbed → no real network.
# ═════════════════════════════════════════════════════════════════════════════
class _FakeOkResponse:
    status_code = 200
    text = "ok"


class _FakeAsyncClient:
    """Minimal async-context httpx.AsyncClient stand-in that 200s every POST."""

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def post(self, *args, **kwargs):
        return _FakeOkResponse()


def test_send_success_log_uses_label_not_morning_brief(monkeypatch, caplog):
    import asyncio
    import logging

    import httpx

    # Creds present (so we reach the send) but the network is stubbed out.
    monkeypatch.setattr(tg, "get_secret", lambda name: "x")
    monkeypatch.setattr(httpx, "AsyncClient", _FakeAsyncClient)

    with caplog.at_level(logging.INFO, logger="src.outputs.telegram"):
        ok = asyncio.run(tg.send_telegram_message("body", label="breaking alert"))

    assert ok is True
    assert "Telegram breaking alert sent" in caplog.text
    assert "Morning Brief" not in caplog.text


def test_send_default_label_and_morning_brief_label(monkeypatch, caplog):
    import asyncio
    import logging

    import httpx

    monkeypatch.setattr(tg, "get_secret", lambda name: "x")
    monkeypatch.setattr(httpx, "AsyncClient", _FakeAsyncClient)

    with caplog.at_level(logging.INFO, logger="src.outputs.telegram"):
        asyncio.run(tg.send_telegram_message("a"))                         # default
        asyncio.run(tg.send_telegram_message("b", label="Morning Brief"))  # Type A

    assert "Telegram message sent" in caplog.text       # default neutral label
    assert "Telegram Morning Brief sent" in caplog.text  # Type A still correct


def test_send_missing_secret_warning_names_label(monkeypatch, caplog):
    import asyncio
    import logging

    monkeypatch.setattr(tg, "get_secret", lambda name: None)
    with caplog.at_level(logging.WARNING, logger="src.outputs.telegram"):
        result = asyncio.run(tg.send_telegram_message("x", label="breaking alert"))

    assert result is False
    assert "breaking alert not sent" in caplog.text
    assert "brief not sent" not in caplog.text


# ═════════════════════════════════════════════════════════════════════════════
# Part 3 — full category coverage: morning-brief Discord mirror + Pre-Event (B)
# ═════════════════════════════════════════════════════════════════════════════
def test_html_to_plain_strips_tags_and_unescapes():
    assert tg._html_to_plain("<b>ATLAS</b> — S&amp;P 500 &lt;up&gt;") == "ATLAS — S&P 500 <up>"


def test_should_send_pre_event_window_and_dedup():
    sent = set()
    assert tg.should_send_pre_event(30, "CPI_1", sent) is True    # inside 45-min window, new
    assert tg.should_send_pre_event(45, "CPI_1", sent) is True    # inclusive boundary
    assert tg.should_send_pre_event(60, "CPI_1", sent) is False   # outside the window
    assert tg.should_send_pre_event(None, "CPI_1", sent) is False
    sent.add("CPI_1")
    assert tg.should_send_pre_event(30, "CPI_1", sent) is False   # already warned → dedup


def test_format_pre_event_warning_has_core_fields_and_divergence():
    now = datetime(2026, 7, 1, 18, 0, tzinfo=DHAKA)
    event = {"name": "US Core CPI m/m", "tier": 1,
             "datetime_dhaka": "2026-07-01T18:42:00+06:00", "event_id": "CPI_x"}
    text = tg.format_pre_event_warning(event, 42, now)
    assert "PRE-EVENT WARNING" in text
    assert "US Core CPI m/m" in text and "42 min" in text
    assert "Stand down" in text
    assert "DIVERGENCE" in text          # CPI → BTC bearish / XAU bullish oppose (§8)


def test_generate_and_send_brief_mirrors_to_both_channels(monkeypatch):
    import asyncio

    tgs, dcs, logged = [], [], []

    async def fake_tg(text, *, label="x"):
        tgs.append(text)
        return True

    async def fake_dc(content):
        dcs.append(content)
        return True

    monkeypatch.setattr(tg, "send_telegram_message", fake_tg)
    monkeypatch.setattr(tg, "send_discord_message", fake_dc)
    monkeypatch.setattr(tg, "record_alert", lambda r: logged.append(r))

    class _Col:
        def snapshot(self, sym):
            return {"price": 100.0, "change_1h": 0.0, "change_24h": 0.0, "atr_pct": 50.0,
                    "vwap": 100.0, "above_vwap": False, "spark": [], "cvd": 0.0,
                    "is_stale": False, "last_update": "2026-07-01T18:00:00+06:00"}

    assert asyncio.run(tg.generate_and_send_brief(_Col())) is True
    assert len(tgs) == 1 and len(dcs) == 1               # BOTH channels received it
    assert logged and logged[0]["type"] == "MORNING_BRIEF"
    assert logged[0]["channels"] == {"telegram": True, "discord": True}


def test_check_and_send_pre_event_fires_once_then_dedups(monkeypatch):
    import asyncio

    sends, logged = [], []
    event = {"name": "US Core CPI m/m", "tier": 1,
             "datetime_dhaka": "2026-07-01T18:42:00+06:00", "event_id": "CPI_x"}
    monkeypatch.setattr(tg, "get_next_tier1_event", lambda now: (event, 30))

    async def fake_tg(text, *, label="x"):
        sends.append(("tg", text))
        return True

    async def fake_dc(content):
        sends.append(("dc", content))
        return True

    monkeypatch.setattr(tg, "send_telegram_message", fake_tg)
    monkeypatch.setattr(tg, "send_discord_message", fake_dc)
    monkeypatch.setattr(tg, "record_alert", lambda r: logged.append(r))

    sent_ids = set()
    assert asyncio.run(tg.check_and_send_pre_event(sent_ids)) is True
    assert [s[0] for s in sends] == ["tg", "dc"]         # BOTH channels
    assert "CPI_x" in sent_ids and logged[0]["type"] == "PRE_EVENT"

    # Same event still in-window → deduped, nothing more sent.
    assert asyncio.run(tg.check_and_send_pre_event(sent_ids)) is False
    assert len(sends) == 2                                # unchanged


# ── A7: simultaneous Tier-1 events are all named ─────────────────────────────
def test_simultaneous_tier1_events_finds_same_slot_only():
    gdp = {"event_id": "GDP_1", "name": "US GDP Advance (Q1)", "tier": 1,
           "datetime_dhaka": "2027-04-29T18:30:00+06:00"}
    pce = {"event_id": "PCE_1", "name": "US Core PCE Price Index (Mar)", "tier": 1,
           "datetime_dhaka": "2027-04-29T18:30:00+06:00"}
    fomc = {"event_id": "FOMC_1", "name": "FOMC Rate Decision", "tier": 1,
            "datetime_dhaka": "2027-04-29T00:00:00+06:00"}
    ppi = {"event_id": "PPI_1", "name": "US PPI", "tier": 2,
           "datetime_dhaka": "2027-04-29T18:30:00+06:00"}
    assert tg.simultaneous_tier1_events(gdp, [gdp, pce, fomc, ppi]) == [pce]


def test_format_pre_event_warning_names_every_simultaneous_event():
    now = datetime(2027, 4, 29, 18, 0, tzinfo=DHAKA)
    gdp = {"event_id": "GDP_1", "name": "US GDP Advance (Q1)", "tier": 1,
           "datetime_dhaka": "2027-04-29T18:30:00+06:00"}
    pce = {"event_id": "PCE_1", "name": "US Core PCE Price Index (Mar)", "tier": 1,
           "datetime_dhaka": "2027-04-29T18:30:00+06:00"}
    text = tg.format_pre_event_warning(gdp, 30, now, [pce])
    assert "2 Tier-1 releases at once" in text
    assert "US GDP Advance (Q1)" in text and "US Core PCE Price Index (Mar)" in text
    assert "DIVERGENCE" in text          # the PCE leg still carries the §8 split
    assert "Stand down" in text


def test_check_and_send_pre_event_marks_co_events_warned(monkeypatch):
    import asyncio

    gdp = {"event_id": "GDP_1", "name": "US GDP Advance (Q1)", "tier": 1,
           "datetime_dhaka": "2027-04-29T18:30:00+06:00"}
    pce = {"event_id": "PCE_1", "name": "US Core PCE Price Index (Mar)", "tier": 1,
           "datetime_dhaka": "2027-04-29T18:30:00+06:00"}
    sends, logged = [], []
    monkeypatch.setattr(tg, "get_next_tier1_event", lambda now: (gdp, 30))
    monkeypatch.setattr(tg, "get_events_for_day", lambda d: [gdp, pce])

    async def fake_tg(text, *, label="x"):
        sends.append(text)
        return True

    async def fake_dc(content):
        return True

    monkeypatch.setattr(tg, "send_telegram_message", fake_tg)
    monkeypatch.setattr(tg, "send_discord_message", fake_dc)
    monkeypatch.setattr(tg, "record_alert", lambda r: logged.append(r))
    sent_ids = set()
    assert asyncio.run(tg.check_and_send_pre_event(sent_ids)) is True
    assert {"GDP_1", "PCE_1"} <= sent_ids
    assert "Core PCE" in sends[0]
    assert "+" in logged[0]["headline"]
