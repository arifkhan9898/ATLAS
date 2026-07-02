"""Audit MEDIUM — calendar block-risk (P2) + news per-feed backoff (P3).

P2: the faireconomy calendar fetch sent no headers (httpx default UA), a known 403
trigger; a silent block degrades to the C2/C3-risky fallback. Now a browser-like UA
+ hourly cadence. P3: a failing RSS feed was retried at the fixed 120s cadence with no
backoff; now it's skipped for an escalating cooldown, resetting on the first success.
"""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from config import settings
from config.settings import (
    BROWSER_USER_AGENT,
    NEWS_FEED_BACKOFF_BASE_SECONDS,
    NEWS_FEED_BACKOFF_MAX_SECONDS,
)
from src.collectors import calendar as cal
from src.collectors import news

DHAKA = timezone(timedelta(hours=6))
NOW = datetime(2026, 6, 25, 18, 0, tzinfo=DHAKA)


# ═════════════════════════════════════════════════════════════════════════════
# P2 — the calendar fetch sends a browser-like User-Agent
# ═════════════════════════════════════════════════════════════════════════════
class _CapturingClient:
    captured_headers = None

    def __init__(self, *a, **k):
        type(self).captured_headers = k.get("headers")

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def get(self, url):
        class _R:
            status_code = 200

            @staticmethod
            def json():
                return []
        return _R()


def test_calendar_fetch_sends_browser_user_agent(monkeypatch):
    import httpx

    monkeypatch.setattr(httpx, "AsyncClient", _CapturingClient)
    asyncio.run(cal.fetch_live_calendar())
    ua = (_CapturingClient.captured_headers or {}).get("User-Agent", "")
    assert ua == BROWSER_USER_AGENT
    assert "Mozilla" in ua                       # a browser agent, not python-httpx


def test_calendar_cadence_raised_to_hourly():
    assert settings.CALENDAR_REFRESH_MINUTES >= 60   # P2: hourly, not every 30 min


# ═════════════════════════════════════════════════════════════════════════════
# P3 — per-feed backoff: escalating cooldown, reset on success
# ═════════════════════════════════════════════════════════════════════════════
def test_feed_due_until_it_fails():
    assert news._feed_is_due("X", NOW) is True       # never failed → due
    news._mark_feed_down("X", NOW)
    assert news._feed_is_due("X", NOW) is False       # in cooldown now
    assert news._feed_is_due("X", NOW + timedelta(seconds=NEWS_FEED_BACKOFF_BASE_SECONDS + 1)) is True
    assert news._feed_status["X"] == "down"


def test_feed_backoff_escalates():
    news._mark_feed_down("Y", NOW)                    # streak 1 → base
    first = news._feed_cooldown_until["Y"]
    news._mark_feed_down("Y", NOW)                    # streak 2 → 2× base
    second = news._feed_cooldown_until["Y"]
    assert (second - NOW).total_seconds() > (first - NOW).total_seconds()


def test_feed_backoff_capped():
    for _ in range(20):                              # drive the streak way up
        news._mark_feed_down("Z", NOW)
    assert (news._feed_cooldown_until["Z"] - NOW).total_seconds() <= NEWS_FEED_BACKOFF_MAX_SECONDS


def test_feed_success_clears_cooldown():
    news._mark_feed_down("W", NOW)
    assert news._feed_is_due("W", NOW) is False
    news._mark_feed_ok("W")
    assert news._feed_is_due("W", NOW) is True         # cooldown + streak cleared
    assert news._feed_status["W"] == "ok"
    assert "W" not in news._feed_fail_streak
