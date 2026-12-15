"""Audit MEDIUM — 06:00 brief robustness (A4 retry, per-channel) + honest timing (P1).

A4 (per-channel form, 2026-07-03): the original retry fired only on a TOTAL
both-channel failure, so Discord succeeding suppressed Telegram's retries — a single
transient Telegram timeout at 06:00 lost the primary channel's brief with zero
retries (observed live on EC2). Each channel now retries its own failures up to
BRIEF_SEND_MAX_ATTEMPTS (structurally invalid creds still get exactly one attempt),
and a PARTIAL delivery pushes a delivery-gap notice through the channel that worked.
P1: the brief fires MORNING_BRIEF_LEAD_MINUTES before 06:00 (lands BY 06:00) and its
caption stamps the ACTUAL build time, so a late misfire-grace send reads honestly
instead of a fixed "06:00".
"""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from config import settings
from src.engine import brain
from src.outputs import telegram as tg

DHAKA = timezone(timedelta(hours=6))


def _snap(price=100.0):
    return {"price": price, "change_1h": 0.0, "change_24h": 0.0, "atr_pct": 40.0,
            "vwap": price, "above_vwap": True, "spark": [price, price], "cvd": 0.0,
            "is_stale": False, "last_update": "2026-07-14T06:00:00+06:00"}


class _FakeCollector:
    def __init__(self):
        self._by = {settings.BTC_SYMBOL: _snap(103.0), settings.XAU_SYMBOL: _snap(2000.0)}

    def snapshot(self, symbol):
        return self._by[symbol]


def _state(last_updated: str) -> dict:
    return {
        "last_updated": last_updated,
        "btc": _snap(103.0), "xau": _snap(2000.0),
        "btc_bias": "BULLISH", "btc_bias_strength": 55, "btc_bias_reason": "up",
        "xau_bias": "NEUTRAL", "xau_bias_strength": 30, "xau_bias_reason": "flat",
        "stance": "CAUTIOUS", "stance_reason": "moderate",
        "session_name": "Asia Open", "session_quality": "YELLOW",
    }


# ═════════════════════════════════════════════════════════════════════════════
# P1 — the caption stamps the ACTUAL build time (honest for a late brief)
# ═════════════════════════════════════════════════════════════════════════════
def test_caption_shows_actual_time_on_time():
    brief = tg.format_morning_brief(_state("2026-07-14T06:00:00+06:00"), [], [])
    assert "OPENING BIAS (06:00 — will evolve)" in brief


def test_caption_shows_actual_time_when_late():
    # A misfire-grace late send (state built 06:41) must NOT claim "06:00".
    brief = tg.format_morning_brief(_state("2026-07-14T06:41:00+06:00"), [], [])
    assert "OPENING BIAS (06:41 — will evolve)" in brief
    assert "(06:00 — will evolve)" not in brief


# ═════════════════════════════════════════════════════════════════════════════
# P1 — the cron fires MORNING_BRIEF_LEAD_MINUTES before 06:00
# ═════════════════════════════════════════════════════════════════════════════
def test_brief_cron_fires_before_target():
    sched = tg.schedule_morning_brief(collector=None)
    job = sched.get_job("atlas_morning_brief")
    trig = str(job.trigger)
    # 06:00 − 2 min lead → 05:58.
    assert "hour='5'" in trig and "minute='58'" in trig


# ═════════════════════════════════════════════════════════════════════════════
# A4 (per-channel) — each channel retries its OWN transient failures
# ═════════════════════════════════════════════════════════════════════════════
def _wire(monkeypatch, tg_send, dc_send, *, tg_valid=True, dc_valid=True):
    """Common harness: valid-by-default configs, zero retry delay, captured log."""
    records = []
    monkeypatch.setattr(tg, "validate_telegram_config", lambda: (tg_valid, "test"))
    monkeypatch.setattr(tg, "validate_discord_config", lambda: (dc_valid, "test"))
    monkeypatch.setattr(tg, "BRIEF_RETRY_DELAY_SECONDS", 0)   # no real sleep in the test
    monkeypatch.setattr(brain, "get_next_tier1_event", lambda now: (None, None))
    monkeypatch.setattr(tg, "record_alert", records.append)
    monkeypatch.setattr(tg, "send_telegram_message", tg_send)
    monkeypatch.setattr(tg, "send_discord_message", dc_send)
    return records


def test_brief_retries_then_delivers(monkeypatch):
    # Telegram fails once then recovers; Discord fine → both delivered, no notice.
    calls = {"tg": 0, "dc": 0}

    async def _tg(text, label=None):
        calls["tg"] += 1
        return calls["tg"] >= 2         # fail the 1st attempt, succeed the 2nd

    async def _dc(text):
        calls["dc"] += 1
        return True

    records = _wire(monkeypatch, _tg, _dc)
    delivered = asyncio.run(tg.generate_and_send_brief(_FakeCollector()))
    assert delivered is True
    assert calls["tg"] == 2             # retried exactly once
    assert calls["dc"] == 1             # Discord's success didn't inherit tg's retries
    assert records[-1]["channels"] == {"telegram": True, "discord": True}
    assert "partial" not in records[-1]


def test_single_channel_failure_retries_and_notifies(monkeypatch):
    # THE 2026-07-03 incident: Telegram times out, Discord delivers. Telegram must
    # burn ALL its attempts (old code gave it zero retries once Discord succeeded),
    # and the trader must hear about the gap on Discord.
    calls = {"tg": 0, "dc": []}

    async def _tg(text, label=None):
        calls["tg"] += 1
        return False                    # every attempt times out

    async def _dc(text):
        calls["dc"].append(text)
        return True

    records = _wire(monkeypatch, _tg, _dc)
    delivered = asyncio.run(tg.generate_and_send_brief(_FakeCollector()))
    assert delivered is True
    assert calls["tg"] == settings.BRIEF_SEND_MAX_ATTEMPTS   # full retry budget spent
    assert len(calls["dc"]) == 2                             # the brief + the gap notice
    assert "DELIVERY GAP" in str(calls["dc"][1]) and "Telegram" in str(calls["dc"][1])
    rec = records[-1]
    assert rec["channels"] == {"telegram": False, "discord": True}
    assert rec["partial"] is True and rec["notice_sent"] is True


def test_partial_failure_notice_via_telegram(monkeypatch):
    # Mirror direction: Discord dead, Telegram fine → notice arrives on Telegram.
    calls = {"tg": [], "dc": 0}

    async def _tg(text, label=None):
        calls["tg"].append(text)
        return True

    async def _dc(text):
        calls["dc"] += 1
        return False

    records = _wire(monkeypatch, _tg, _dc)
    assert asyncio.run(tg.generate_and_send_brief(_FakeCollector())) is True
    assert calls["dc"] == settings.BRIEF_SEND_MAX_ATTEMPTS
    assert len(calls["tg"]) == 2
    assert "DELIVERY GAP" in calls["tg"][1] and "Discord" in calls["tg"][1]
    assert records[-1]["partial"] is True


def test_both_fail_no_notice(monkeypatch):
    # A total failure has no working channel to notify — record honestly, no notice.
    calls = {"tg": 0, "dc": 0}

    async def _tg(text, label=None):
        calls["tg"] += 1
        return False

    async def _dc(text):
        calls["dc"] += 1
        return False

    records = _wire(monkeypatch, _tg, _dc)
    assert asyncio.run(tg.generate_and_send_brief(_FakeCollector())) is False
    assert calls["tg"] == settings.BRIEF_SEND_MAX_ATTEMPTS
    assert calls["dc"] == settings.BRIEF_SEND_MAX_ATTEMPTS
    rec = records[-1]
    assert rec["delivered"] is False
    assert rec["channels"] == {"telegram": False, "discord": False}
    assert "partial" not in rec


def test_brief_no_retry_when_creds_invalid(monkeypatch):
    # Structurally invalid creds → exactly one attempt per bad channel (nothing to
    # retry gains); a config failure must never become a retry storm.
    calls = {"tg": 0, "dc": 0}

    async def _tg(text, label=None):
        calls["tg"] += 1
        return False

    async def _dc(text):
        calls["dc"] += 1
        return False

    _wire(monkeypatch, _tg, _dc, tg_valid=False, dc_valid=False)
    delivered = asyncio.run(tg.generate_and_send_brief(_FakeCollector()))
    assert delivered is False
    assert calls["tg"] == 1
    assert calls["dc"] == 1


# ═════════════════════════════════════════════════════════════════════════════
# Pure — format_partial_brief_notice
# ═════════════════════════════════════════════════════════════════════════════
def test_partial_notice_names_both_channels():
    note = tg.format_partial_brief_notice("Telegram", "Discord", 3)
    assert "Telegram" in note and "Discord" in note
    assert "3 attempts" in note


def test_partial_notice_singular_attempt():
    note = tg.format_partial_brief_notice("Discord", "Telegram", 1)
    assert "1 attempt" in note and "attempts" not in note


def test_partial_notice_is_parse_mode_safe():
    # Telegram gets well-formed HTML (only whitelisted tags); Discord gets an embed.
    import re
    note = tg.format_partial_brief_notice("Telegram", "Discord", 3)
    tags = set(re.findall(r"</?([a-z]+)", note))
    assert tags <= {"b", "i", "blockquote"}
    assert "&" not in note.replace("&amp;", "").replace("&lt;", "").replace("&gt;", "")
    emb = tg.to_discord(tg.build_partial_brief_card("Telegram", "Discord", 3))["embeds"][0]
    assert "<" not in emb["description"] and "DELIVERY GAP" in emb["title"]
