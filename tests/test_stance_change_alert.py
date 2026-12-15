"""Audit fix LC1 — a stance CHANGE is pushed to Telegram + Discord.

AUDIT_REPORT.md LC1: only Type A/B/C were ever pushed; a CAUTIOUS→STANDDOWN
transition from session-RED / ATR spike / stale data fired NO alert, so a trader
off the cockpit was never told to stand down. The fix pushes on ESCALATION toward
caution (rank up), skipping first-cycle / no-change / de-escalation (which are
visible on the dashboard and would otherwise spam).
"""
import asyncio

import pytest

from src.outputs import telegram as tg


def _state(stance="STANDDOWN") -> dict:
    return {
        "stance": stance,
        "stance_reason": "Session quality RED — dead/illiquid window, stand aside",
        "session_name": "NY Close", "session_quality": "RED",
        "btc_bias": "NEUTRAL", "btc_bias_strength": 20,
        "xau_bias": "NEUTRAL", "xau_bias_strength": 15,
    }


# ═════════════════════════════════════════════════════════════════════════════
# should_push_stance_change — escalation only
# ═════════════════════════════════════════════════════════════════════════════
@pytest.mark.parametrize("old,new,expected", [
    ("AGGRESSIVE", "CAUTIOUS", True),      # escalation
    ("CAUTIOUS", "STANDDOWN", True),       # escalation
    ("AGGRESSIVE", "STANDDOWN", True),     # escalation (two steps)
    ("STANDDOWN", "CAUTIOUS", False),      # de-escalation — not pushed
    ("CAUTIOUS", "AGGRESSIVE", False),     # all-clear — not pushed
    ("CAUTIOUS", "CAUTIOUS", False),       # no change
    (None, "STANDDOWN", False),            # first cycle — never alert on startup
    ("STANDDOWN", None, False),            # defensive
])
def test_should_push_stance_change(old, new, expected):
    assert tg.should_push_stance_change(old, new) is expected


# ═════════════════════════════════════════════════════════════════════════════
# format_stance_change — self-contained content
# ═════════════════════════════════════════════════════════════════════════════
def test_format_stance_change_names_transition_and_reason():
    text = tg.format_stance_change("AGGRESSIVE", "STANDDOWN", _state())
    assert "AGGRESSIVE → STANDDOWN" in text
    assert "RED" in text                    # the binding reason is carried
    assert "advisory only" in text
    assert "BTC" in text and "XAU" in text and "⚪ Neutral" in text


# ═════════════════════════════════════════════════════════════════════════════
# send_stance_change_alert — both channels, records, never raises
# ═════════════════════════════════════════════════════════════════════════════
def test_send_stance_change_delivers_and_records(monkeypatch):
    sent = {}

    async def _tg(text, label=None):
        sent["tg"] = text
        return True

    async def _dc(text):
        sent["dc"] = text
        return True

    logged = {}
    monkeypatch.setattr(tg, "send_telegram_message", _tg)
    monkeypatch.setattr(tg, "send_discord_message", _dc)
    monkeypatch.setattr(tg, "record_alert", lambda rec: logged.update(rec))

    ok = asyncio.run(tg.send_stance_change_alert("AGGRESSIVE", "STANDDOWN", _state()))
    assert ok is True
    assert "STANDDOWN" in sent["tg"] and "STANDDOWN" in str(sent["dc"])
    assert logged["type"] == "STANCE_CHANGE"
    assert logged["from"] == "AGGRESSIVE" and logged["to"] == "STANDDOWN"


def test_send_stance_change_never_raises_on_channel_failure(monkeypatch):
    async def _boom_tg(text, label=None):
        return False   # send_telegram_message itself never raises → returns False

    async def _boom_dc(text):
        return False

    monkeypatch.setattr(tg, "send_telegram_message", _boom_tg)
    monkeypatch.setattr(tg, "send_discord_message", _boom_dc)
    monkeypatch.setattr(tg, "record_alert", lambda rec: None)

    ok = asyncio.run(tg.send_stance_change_alert("AGGRESSIVE", "STANDDOWN", _state()))
    assert ok is False   # nothing delivered, but no exception


# ═════════════════════════════════════════════════════════════════════════════
# check_and_send_stance_change — pushes on escalation, updates the remembered stance
# ═════════════════════════════════════════════════════════════════════════════
def test_check_pushes_on_escalation_and_returns_new(monkeypatch):
    calls = []

    async def _spy(old, new, state):
        calls.append((old, new))
        return True

    monkeypatch.setattr(tg, "send_stance_change_alert", _spy)

    result = asyncio.run(tg.check_and_send_stance_change("STANDDOWN", _state(), "AGGRESSIVE"))
    assert result == "STANDDOWN"            # returns the stance to remember
    assert calls == [("AGGRESSIVE", "STANDDOWN")]


def test_check_no_push_on_deescalation(monkeypatch):
    calls = []

    async def _spy(old, new, state):
        calls.append((old, new))
        return True

    monkeypatch.setattr(tg, "send_stance_change_alert", _spy)

    result = asyncio.run(
        tg.check_and_send_stance_change("AGGRESSIVE", _state("AGGRESSIVE"), "STANDDOWN")
    )
    assert result == "AGGRESSIVE"           # remembered, but…
    assert calls == []                       # …no push on the all-clear


def test_check_no_push_first_cycle(monkeypatch):
    calls = []

    async def _spy(old, new, state):
        calls.append((old, new))
        return True

    monkeypatch.setattr(tg, "send_stance_change_alert", _spy)
    result = asyncio.run(tg.check_and_send_stance_change("STANDDOWN", _state(), None))
    assert result == "STANDDOWN"
    assert calls == []                       # first observation never alerts
