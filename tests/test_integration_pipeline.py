"""Audit-extension — end-to-end pipeline integration.

Wires the real modules together (no network, deterministic ``now`` + synthetic
snapshots): the four data sources → brain.build_atlas_state → BOTH consumers of
that state — the Telegram Morning Brief (§9 Type A) and the dashboard AtlasState
(§5, JSON-serialised over the WS). One NORMAL-day path proves the happy case;
then each documented FAILURE MODE is driven and its graceful-degradation contract
asserted (CLAUDE.md §11 + the ATLAS-severity rule: stale/failed data must never be
presented as live).

The calendar (the sole nondeterministic input to build_atlas_state) is stubbed via
monkeypatch; the price collector is a tiny in-memory fake; httpx is stubbed so the
Telegram send path is exercised without a real API call.
"""
import asyncio
import json
from datetime import datetime, timedelta, timezone

import pytest

from config import settings
from src.engine import brain
from src.outputs import api, telegram as tg

DHAKA = timezone(timedelta(hours=6))
GREEN_NOW = datetime(2026, 6, 25, 18, 0, tzinfo=DHAKA)   # Thu, London Core → GREEN


# ── Synthetic building blocks ────────────────────────────────────────────────
def snap(price=100.0, vwap=100.0, change_1h=0.0, change_24h=0.0, cvd=0.0,
         atr_pct=50.0, is_stale=False) -> dict:
    return {
        "price": price, "change_1h": change_1h, "change_24h": change_24h,
        "atr_pct": atr_pct, "vwap": vwap, "above_vwap": price > vwap,
        "spark": [price, price], "cvd": cvd, "is_stale": is_stale,
        "last_update": "2026-06-25T18:00:00+06:00",
    }


class FakeCollector:
    """Minimal PriceCollector stand-in: .snapshot(symbol) returns a fixed dict."""
    def __init__(self, btc, xau):
        self._by_symbol = {settings.BTC_SYMBOL: btc, settings.XAU_SYMBOL: xau}

    def snapshot(self, symbol):
        return self._by_symbol[symbol]


class _FakeResp:
    def __init__(self, status_code=200, text="ok"):
        self.status_code = status_code
        self.text = text


class _FakeAsyncClient:
    """httpx.AsyncClient stand-in that records the last POST and returns a fixed resp."""
    last_post = None

    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, url, **kwargs):
        type(self).last_post = {"url": url, "kwargs": kwargs}
        return _FakeResp()


def _event(name="US CPI", tier=1, minutes_from=None, now=GREEN_NOW):
    ev = {"name": name, "tier": tier, "event_id": f"{name}-id",
          "btc_dir": "bearish", "xau_dir": "bullish"}
    if minutes_from is not None:
        ev["datetime_dhaka"] = (now + timedelta(minutes=minutes_from)).isoformat()
    return ev


# ═════════════════════════════════════════════════════════════════════════════
# NORMAL DAY — all four sources healthy → coherent state, brief, dashboard
# ═════════════════════════════════════════════════════════════════════════════
def test_normal_day_full_pipeline(monkeypatch):
    # calendar: one Tier-1 event comfortably away (3h) → no headwind on the stance.
    monkeypatch.setattr(brain, "get_next_tier1_event",
                        lambda now: (_event("US CPI", 1), 180))

    btc = snap(price=103, vwap=100, change_1h=1.5, change_24h=5, cvd=25)
    xau = snap(price=100.5, vwap=100, change_1h=0.3, change_24h=1.0)

    # ── data sources → brain ──
    state = brain.build_atlas_state(now=GREEN_NOW, btc_snapshot=btc, xau_snapshot=xau)

    # §5 schema the dashboard depends on
    for key in ("session_name", "session_quality", "stance", "stance_reason",
                "btc_bias", "xau_bias", "news_risk_level", "active_alerts",
                "btc", "xau", "last_updated"):
        assert key in state
    assert state["session_quality"] == "GREEN"
    assert state["stance"] in ("AGGRESSIVE", "CAUTIOUS")     # healthy GREEN window
    assert state["next_event_name"] == "US CPI"
    assert state["btc"]["is_stale"] is False

    # ── brain state → dashboard (JSON round-trip proves WS-serialisable) ──
    served = json.loads(json.dumps(state))
    assert served["stance"] == state["stance"]

    # ── brain state → Telegram brief (§9 Type A sections present) ──
    from src.engine.session import get_day_schedule
    from src.collectors.calendar import get_events_for_day
    brief = tg.format_morning_brief(state, get_day_schedule(GREEN_NOW),
                                    get_events_for_day(GREEN_NOW))
    assert "MORNING BRIEF" in brief
    assert "SESSION PLAN" in brief and "OPENING BIAS" in brief
    assert "BTC" in brief and "XAU" in brief   # both assets carried into the brief


def test_normal_day_health_is_ok(monkeypatch):
    h = api.assemble_health(
        btc_snap=snap(is_stale=False), xau_snap=snap(is_stale=False),
        calendar_source="live", news_feed_status={"CNBC": "up"},
        last_state_at=GREEN_NOW, started_at=GREEN_NOW - timedelta(minutes=5),
        now=GREEN_NOW,
    )
    assert h["status"] == "ok"
    assert h["prices"]["btc"]["is_stale"] is False


# ═════════════════════════════════════════════════════════════════════════════
# FAILURE MODE 1 — stale prices (frozen feed) must NEVER read as live
# ═════════════════════════════════════════════════════════════════════════════
def test_failmode_stale_prices_flagged_everywhere(monkeypatch):
    monkeypatch.setattr(brain, "get_next_tier1_event", lambda now: (None, None))
    btc = snap(price=103, vwap=100, change_1h=2, change_24h=6, cvd=20, is_stale=True)
    xau = snap(is_stale=True)

    state = brain.build_atlas_state(now=GREEN_NOW, btc_snapshot=btc, xau_snapshot=xau)
    # stance stays conservative despite the perfect-looking bias
    assert state["stance"] == "CAUTIOUS"
    assert state["btc"]["is_stale"] is True            # dashboard shows STALE badge

    # health reports degraded, not ok (ATLAS-severity rule)
    h = api.assemble_health(btc_snap=btc, xau_snap=xau, calendar_source="live",
                            news_feed_status={}, last_state_at=GREEN_NOW,
                            started_at=GREEN_NOW, now=GREEN_NOW)
    assert h["status"] == "degraded"

    # brief honestly flags the stale bias
    from src.engine.session import get_day_schedule
    from src.collectors.calendar import get_events_for_day
    brief = tg.format_morning_brief(state, get_day_schedule(GREEN_NOW),
                                    get_events_for_day(GREEN_NOW))
    assert "stale" in brief.lower()


# ═════════════════════════════════════════════════════════════════════════════
# FAILURE MODE 2 — no calendar events (fallback / empty) must not crash
# ═════════════════════════════════════════════════════════════════════════════
def test_failmode_no_calendar_events(monkeypatch):
    monkeypatch.setattr(brain, "get_next_tier1_event", lambda now: (None, None))
    state = brain.build_atlas_state(now=GREEN_NOW, btc_snapshot=snap(), xau_snapshot=snap())
    assert state["next_event_name"] is None
    assert state["next_event_minutes"] is None
    assert state["news_risk_level"] == "LOW"
    assert state["stance"] in ("AGGRESSIVE", "CAUTIOUS", "STANDDOWN")


def test_failmode_calendar_fallback_marks_health_degraded():
    h = api.assemble_health(btc_snap=snap(), xau_snap=snap(),
                            calendar_source="fallback", news_feed_status={"CNBC": "up"},
                            last_state_at=GREEN_NOW, started_at=GREEN_NOW, now=GREEN_NOW)
    assert h["status"] == "degraded"
    assert h["calendar_source"] == "fallback"


# ═════════════════════════════════════════════════════════════════════════════
# FAILURE MODE 3 — missing Telegram creds: brief send no-ops, never raises
# ═════════════════════════════════════════════════════════════════════════════
def test_failmode_missing_telegram_creds_noop(monkeypatch):
    monkeypatch.setattr(tg, "get_secret", lambda name: None)   # no token/chat_id

    async def _no_discord(text):
        return False
    monkeypatch.setattr(tg, "send_discord_message", _no_discord)
    monkeypatch.setattr(brain, "get_next_tier1_event", lambda now: (None, None))

    collector = FakeCollector(snap(price=103, change_1h=2), snap())
    # generate_and_send_brief must complete and return False (nothing delivered),
    # NOT raise — graceful degradation (CLAUDE.md §11).
    delivered = asyncio.run(tg.generate_and_send_brief(collector))
    assert delivered is False


# ═════════════════════════════════════════════════════════════════════════════
# FAILURE MODE 4 — Telegram HTTP error (e.g. 403 blocked) returns False, no raise
# ═════════════════════════════════════════════════════════════════════════════
def test_failmode_telegram_http_error_returns_false(monkeypatch):
    import httpx

    class _ErrClient(_FakeAsyncClient):
        async def post(self, url, **kwargs):
            return _FakeResp(status_code=403, text="Forbidden: bot was blocked")

    monkeypatch.setattr(tg, "get_secret", lambda name: "123456789")  # valid-looking
    monkeypatch.setattr(httpx, "AsyncClient", _ErrClient)
    ok = asyncio.run(tg.send_telegram_message("hi", label="test"))
    assert ok is False


def test_failmode_telegram_network_exception_returns_false(monkeypatch):
    import httpx

    class _BoomClient(_FakeAsyncClient):
        async def post(self, url, **kwargs):
            raise httpx.ConnectError("no route to host")

    monkeypatch.setattr(tg, "get_secret", lambda name: "123456789")
    monkeypatch.setattr(httpx, "AsyncClient", _BoomClient)
    ok = asyncio.run(tg.send_telegram_message("hi"))
    assert ok is False


# ═════════════════════════════════════════════════════════════════════════════
# FAILURE MODE 5 — breaking-news feed down: still merges cleanly into the dashboard
# ═════════════════════════════════════════════════════════════════════════════
def test_failmode_news_feed_down_health_degraded():
    h = api.assemble_health(btc_snap=snap(), xau_snap=snap(), calendar_source="live",
                            news_feed_status={"CNBC": "up", "Reuters": "down"},
                            last_state_at=GREEN_NOW, started_at=GREEN_NOW, now=GREEN_NOW)
    assert h["status"] == "degraded"
    assert h["news_feeds"]["Reuters"] == "down"


def test_news_breaking_alert_merges_into_dashboard_feed(monkeypatch):
    # A dispatched breaking item flows through the api merge into the §5 alert feed.
    monkeypatch.setattr(brain, "get_next_tier1_event", lambda now: (None, None))
    state = brain.build_atlas_state(now=GREEN_NOW, btc_snapshot=snap(), xau_snapshot=snap())

    breaking = [{
        "score": 5, "headline": "Fed cuts rates by 50bps", "source": "Fed",
        "published_dhaka": GREEN_NOW,
    }]
    merged = api.merge_breaking_alerts(state["active_alerts"], breaking)
    assert any("Fed cuts rates" in a["msg"] for a in merged)
    assert any(a["type"] == "DANGER" for a in merged)   # score 5 → DANGER
    # de-dup: merging the same item twice adds nothing
    merged2 = api.merge_breaking_alerts(merged, breaking)
    assert len(merged2) == len(merged)


# ═════════════════════════════════════════════════════════════════════════════
# FAILURE MODE 6 — partial / None price fields must not crash the brain
# ═════════════════════════════════════════════════════════════════════════════
def test_failmode_none_price_fields_are_safe(monkeypatch):
    monkeypatch.setattr(brain, "get_next_tier1_event", lambda now: (None, None))
    partial = {
        "price": None, "change_1h": None, "change_24h": None, "atr_pct": None,
        "vwap": None, "above_vwap": False, "spark": [], "cvd": None,
        "is_stale": True, "last_update": None,
    }
    state = brain.build_atlas_state(now=GREEN_NOW, btc_snapshot=partial, xau_snapshot=partial)
    assert state["stance"] in ("AGGRESSIVE", "CAUTIOUS", "STANDDOWN")
    # JSON-serialisable even with the None fields (dashboard WS contract)
    json.dumps(state)


# ═════════════════════════════════════════════════════════════════════════════
# Cross-cutting — the full brief send path DELIVERS with good creds (mocked httpx)
# ═════════════════════════════════════════════════════════════════════════════
def test_brief_send_path_delivers_with_valid_creds(monkeypatch):
    import httpx

    monkeypatch.setattr(tg, "get_secret", lambda name: "123456789")
    monkeypatch.setattr(httpx, "AsyncClient", _FakeAsyncClient)

    async def _ok_discord(text):
        return True
    monkeypatch.setattr(tg, "send_discord_message", _ok_discord)
    monkeypatch.setattr(brain, "get_next_tier1_event", lambda now: (None, None))

    collector = FakeCollector(snap(price=103, change_1h=2, change_24h=6, cvd=20), snap())
    delivered = asyncio.run(tg.generate_and_send_brief(collector))
    assert delivered is True
    # the payload actually carried a chat_id + HTML parse mode to the Bot API
    post = _FakeAsyncClient.last_post
    assert post is not None
    assert post["kwargs"]["json"]["chat_id"] == "123456789"
    assert post["kwargs"]["json"]["parse_mode"] == "HTML"
    assert "/bot" in post["url"] and post["url"].endswith("/sendMessage")
