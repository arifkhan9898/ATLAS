"""Audit MEDIUM — 06:00 brief robustness (A4 retry) + honest timing (P1).

A4: the brief sent once with no retry, so a transient blip at 06:00 lost the day's
brief silently. Now a total (both-channel) failure retries up to
BRIEF_SEND_MAX_ATTEMPTS (skipped when creds are structurally invalid — nothing to
retry). P1: the brief fires MORNING_BRIEF_LEAD_MINUTES before 06:00 (lands BY 06:00)
and its caption stamps the ACTUAL build time, so a late misfire-grace send reads
honestly instead of a fixed "06:00".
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
# A4 — a transient failure retries; a valid-cred send eventually delivers
# ═════════════════════════════════════════════════════════════════════════════
def test_brief_retries_then_delivers(monkeypatch):
    monkeypatch.setattr(tg, "validate_telegram_config", lambda: (True, "ok"))
    monkeypatch.setattr(tg, "BRIEF_RETRY_DELAY_SECONDS", 0)   # no real sleep in the test
    monkeypatch.setattr(brain, "get_next_tier1_event", lambda now: (None, None))
    monkeypatch.setattr(tg, "record_alert", lambda rec: None)

    attempts = {"tg": 0}

    async def _tg(text, label=None):
        attempts["tg"] += 1
        return attempts["tg"] >= 2     # fail the 1st attempt, succeed the 2nd

    async def _dc(text):
        return False                    # Discord down → forces the retry path

    monkeypatch.setattr(tg, "send_telegram_message", _tg)
    monkeypatch.setattr(tg, "send_discord_message", _dc)

    delivered = asyncio.run(tg.generate_and_send_brief(_FakeCollector()))
    assert delivered is True
    assert attempts["tg"] == 2          # retried exactly once


def test_brief_no_retry_when_creds_invalid(monkeypatch):
    monkeypatch.setattr(tg, "validate_telegram_config", lambda: (False, "bad chat id"))
    monkeypatch.setattr(tg, "BRIEF_RETRY_DELAY_SECONDS", 0)
    monkeypatch.setattr(brain, "get_next_tier1_event", lambda now: (None, None))
    monkeypatch.setattr(tg, "record_alert", lambda rec: None)

    attempts = {"tg": 0}

    async def _tg(text, label=None):
        attempts["tg"] += 1
        return False

    async def _dc(text):
        return False

    monkeypatch.setattr(tg, "send_telegram_message", _tg)
    monkeypatch.setattr(tg, "send_discord_message", _dc)

    delivered = asyncio.run(tg.generate_and_send_brief(_FakeCollector()))
    assert delivered is False
    assert attempts["tg"] == 1          # single attempt — no retry storm on a dead channel
