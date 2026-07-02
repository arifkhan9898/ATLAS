"""Discord webhook validation + the SOURCES-row DISCORD cell (all offline).

Mirrors the Telegram invariant-#8 guard suite: pure shape validators, the loud
non-fatal startup check, and the two surfaces the result reaches — the state's
``source_health`` (cockpit) and /api/health (degrades on explicit False only).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from src.outputs.api import assemble_health, build_source_health
from src.outputs.discord import (
    check_discord_config_loud,
    is_valid_discord_webhook_url,
    validate_discord_config,
)

_VALID_URL = "https://discord.com/api/webhooks/123456789012345678/" + "a" * 68

_DHAKA = timezone(timedelta(hours=6))
_NOW = datetime(2026, 7, 2, 12, 0, tzinfo=_DHAKA)

_FRESH_SNAP = {"price": 61000.0, "is_stale": False}


# ── Pure validator ────────────────────────────────────────────────────────────

def test_valid_webhook_shapes_accepted():
    assert is_valid_discord_webhook_url(_VALID_URL)
    assert is_valid_discord_webhook_url(
        "https://discordapp.com/api/webhooks/123456789012345678/" + "B-x_9" * 10
    )
    assert is_valid_discord_webhook_url("  " + _VALID_URL + "  ")  # whitespace tolerated


@pytest.mark.parametrize(
    "bad",
    [
        None,
        "",
        123,
        "https://discord.com/channels/1/2",                     # a channel URL, not a webhook
        "http://discord.com/api/webhooks/123456789012345678/" + "a" * 68,   # not https
        "https://discord.com/api/webhooks/123456789012345678",  # token missing
        "https://discord.com/api/webhooks/notanid/" + "a" * 68,  # non-numeric id
        "https://evil.example.com/api/webhooks/123456789012345678/" + "a" * 68,
        "https://discord.com/api/webhooks/123456789012345678/short",  # truncated paste
    ],
)
def test_invalid_webhook_shapes_rejected(bad):
    assert not is_valid_discord_webhook_url(bad)


# ── Config inspection + loud check ────────────────────────────────────────────

def test_validate_missing_and_malformed_and_valid():
    ok, reason = validate_discord_config(webhook_url=None)
    assert not ok and "missing" in reason
    ok, reason = validate_discord_config(webhook_url="https://discord.com/oops")
    assert not ok and "no-op" in reason
    ok, _ = validate_discord_config(webhook_url=_VALID_URL)
    assert ok


def test_check_loud_never_raises_and_returns_bool(monkeypatch):
    monkeypatch.delenv("DISCORD_WEBHOOK_URL", raising=False)
    assert check_discord_config_loud() is False


# ── source_health carries the tri-state ──────────────────────────────────────

def test_source_health_carries_discord_tristate():
    for value in (True, False, None):
        health = build_source_health(
            calendar_source="live",
            calendar_exhausted=False,
            feed_status={"CNBC": "ok"},
            telegram_ok=True,
            discord_ok=value,
        )
        assert health["discord_configured"] is value


def test_source_health_discord_defaults_to_unchecked():
    health = build_source_health(
        calendar_source="live",
        calendar_exhausted=False,
        feed_status={"CNBC": "ok"},
        telegram_ok=True,
    )
    assert health["discord_configured"] is None


# ── /api/health semantics: explicit False degrades, None does not ────────────

def _healthy_kwargs():
    return dict(
        btc_snap=dict(_FRESH_SNAP),
        xau_snap=dict(_FRESH_SNAP),
        calendar_source="live",
        news_feed_status={"CNBC": "ok"},
        last_state_at=_NOW,
        started_at=_NOW - timedelta(hours=1),
        now=_NOW,
        telegram_ok=True,
    )


def test_health_ok_when_discord_unchecked_or_true():
    assert assemble_health(**_healthy_kwargs())["status"] == "ok"
    health = assemble_health(**_healthy_kwargs(), discord_ok=True)
    assert health["status"] == "ok"
    assert health["discord_configured"] is True


def test_health_degrades_on_explicit_discord_false():
    health = assemble_health(**_healthy_kwargs(), discord_ok=False)
    assert health["status"] == "degraded"
    assert health["discord_configured"] is False
