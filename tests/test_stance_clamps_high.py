"""Audit HIGH tier — the stance must react to breaking news (H1) and released
surprises (H2), and the cockpit must see per-source health (A1/AD6-2/D4.1) + a
detected-but-undelivered breaking event (LC3).

H1: a live DANGER breaking alert could sit beside a top-line AGGRESSIVE
(decide_stance never saw breaking news). H2: a released Tier-1 SHOCK never
downgraded the stance (event_reaction is computed after the stance is fixed). Both
are fixed by post-brain clamps in the orchestrator (brain.py stays pure), sharing a
``_raise_stance_floor`` primitive that only ever escalates. ``build_source_health``
attaches calendar/news/Telegram health onto the state for the dashboard; the api
``_breaking_item_to_alert`` marks an undelivered detected event.
"""
from datetime import datetime, timedelta, timezone

import pytest

from config.settings import BREAKING_STANDDOWN_MINUTES, BTC_SYMBOL, XAU_SYMBOL
from src.collectors import news
from src.outputs import api
from src.outputs.api import (
    _breaking_item_to_alert,
    _build_current_state,
    _raise_stance_floor,
    build_source_health,
    clamp_stance_for_breaking,
    clamp_stance_for_surprise,
    create_app,
)

DHAKA = timezone(timedelta(hours=6))
NOW = datetime(2026, 6, 25, 18, 0, tzinfo=DHAKA)   # Thu London Core → GREEN


def _state(stance="AGGRESSIVE") -> dict:
    return {
        "stance": stance,
        "stance_reason": "GREEN, strong bias",
        "standdown_active": stance == "STANDDOWN",
        "standdown_reason": None,
        "news_risk_level": "LOW",
    }


# ═════════════════════════════════════════════════════════════════════════════
# _raise_stance_floor — only escalates
# ═════════════════════════════════════════════════════════════════════════════
def test_raise_floor_escalates_to_standdown_sets_flags():
    s = _raise_stance_floor(_state("AGGRESSIVE"), "STANDDOWN", "boom")
    assert s["stance"] == "STANDDOWN"
    assert s["standdown_active"] is True
    assert s["standdown_reason"] == "boom"


def test_raise_floor_does_not_lower_a_stricter_stance():
    s = _raise_stance_floor(_state("STANDDOWN"), "CAUTIOUS", "milder")
    assert s["stance"] == "STANDDOWN"          # never de-escalated
    assert s["stance_reason"] != "milder"


# ═════════════════════════════════════════════════════════════════════════════
# H1 — clamp_stance_for_breaking
# ═════════════════════════════════════════════════════════════════════════════
def _breaking(score, *, minutes_ago=1) -> dict:
    when = NOW - timedelta(minutes=minutes_ago)
    return {"score": score, "headline": "x", "source": "Reuters",
            "published_dhaka": when, "seen_at": when}


def test_breaking_score5_forces_standdown():
    s = clamp_stance_for_breaking(_state("AGGRESSIVE"), [_breaking(5)], NOW,
                                  BREAKING_STANDDOWN_MINUTES)
    assert s["stance"] == "STANDDOWN"
    assert s["standdown_active"] is True


def test_breaking_score4_caps_at_cautious():
    s = clamp_stance_for_breaking(_state("AGGRESSIVE"), [_breaking(4)], NOW,
                                  BREAKING_STANDDOWN_MINUTES)
    assert s["stance"] == "CAUTIOUS"
    assert s["standdown_active"] is False


def test_breaking_outside_window_is_ignored():
    old = _breaking(5, minutes_ago=BREAKING_STANDDOWN_MINUTES + 30)
    s = clamp_stance_for_breaking(_state("AGGRESSIVE"), [old], NOW,
                                  BREAKING_STANDDOWN_MINUTES)
    assert s["stance"] == "AGGRESSIVE"          # stale headline doesn't pin the desk


def test_breaking_none_is_noop():
    s = clamp_stance_for_breaking(_state("AGGRESSIVE"), [], NOW, BREAKING_STANDDOWN_MINUTES)
    assert s["stance"] == "AGGRESSIVE"


# ═════════════════════════════════════════════════════════════════════════════
# H2 — clamp_stance_for_surprise
# ═════════════════════════════════════════════════════════════════════════════
def test_surprise_shock_caps_aggressive_at_cautious():
    s = clamp_stance_for_surprise(_state("AGGRESSIVE"), [{"level": "SHOCK"}])
    assert s["stance"] == "CAUTIOUS"


def test_surprise_non_shock_is_noop():
    for level in ("BEAT", "STRONG"):
        s = clamp_stance_for_surprise(_state("AGGRESSIVE"), [{"level": level}])
        assert s["stance"] == "AGGRESSIVE"


def test_surprise_does_not_lower_standdown():
    s = clamp_stance_for_surprise(_state("STANDDOWN"), [{"level": "SHOCK"}])
    assert s["stance"] == "STANDDOWN"


# ═════════════════════════════════════════════════════════════════════════════
# build_source_health — the cockpit's per-source freshness
# ═════════════════════════════════════════════════════════════════════════════
def test_source_health_live_all_ok():
    h = build_source_health("live", False, {"CNBC": "ok", "Reuters": "ok"}, True)
    assert h == {"calendar": "live", "news_feeds_down": 0, "news_feeds_total": 2,
                 "telegram_deliverable": True,
                 "discord_configured": None}   # mirror-channel cell: unchecked here


def test_source_health_flags_fallback_downs_and_undeliverable_telegram():
    h = build_source_health("fallback", False, {"CNBC": "ok", "Reuters": "down"}, False)
    assert h["calendar"] == "fallback"
    assert h["news_feeds_down"] == 1 and h["news_feeds_total"] == 2
    assert h["telegram_deliverable"] is False


def test_source_health_exhausted_beats_fallback_and_none_telegram():
    h = build_source_health("fallback", True, {}, None)
    assert h["calendar"] == "exhausted"        # C2 severity wins over 'fallback'
    assert h["telegram_deliverable"] is None    # not checked (dev/test)


# ═════════════════════════════════════════════════════════════════════════════
# LC3 — the api marks a detected-but-undelivered breaking event
# ═════════════════════════════════════════════════════════════════════════════
def test_breaking_item_alert_marks_undelivered():
    item = {"score": 5, "headline": "Exchange hacked", "source": "Reuters",
            "published_dhaka": NOW, "alert_eligible": True, "dispatched": False}
    alert = _breaking_item_to_alert(item)
    assert alert["type"] == "DANGER"
    assert "UNDELIVERED" in alert["msg"]


def test_breaking_item_alert_delivered_is_plain():
    item = {"score": 5, "headline": "Exchange hacked", "source": "Reuters",
            "published_dhaka": NOW, "alert_eligible": True, "dispatched": True}
    alert = _breaking_item_to_alert(item)
    assert "UNDELIVERED" not in alert["msg"]


# ═════════════════════════════════════════════════════════════════════════════
# Integration — a live score-5 breaking item drives the whole state to STANDDOWN
# ═════════════════════════════════════════════════════════════════════════════
class _FakeCollector:
    def __init__(self, btc, xau):
        self._by = {BTC_SYMBOL: btc, XAU_SYMBOL: xau}

    def snapshot(self, symbol):
        return self._by[symbol]


def _snap(price, *, change_1h=0.0, change_24h=0.0, vwap=None, cvd=0.0, atr_pct=40.0):
    vwap = price if vwap is None else vwap
    return {"price": price, "change_1h": change_1h, "change_24h": change_24h,
            "atr_pct": atr_pct, "vwap": vwap, "above_vwap": price >= vwap,
            "spark": [vwap, price], "cvd": cvd, "is_stale": False,
            "last_update": NOW.isoformat()}


def test_build_current_state_standdown_on_live_breaking(monkeypatch):
    # Strong BTC bias + GREEN → would be AGGRESSIVE, but a live 5/5 breaking alert…
    monkeypatch.setattr(api, "_now_dhaka", lambda: NOW)
    monkeypatch.setattr(news, "_recent_store", [{
        "norm": "hack", "headline": "Binance hacked, $2B drained", "source": "Reuters",
        "score": 5, "tier": 1, "direction": {"btc": "bearish", "xau": "bullish"},
        "published_dhaka": NOW, "seen_at": NOW,
        "alert_eligible": True, "dispatched": True,
    }])

    app = create_app()
    app.state.collector = _FakeCollector(
        _snap(105.0, change_1h=3.0, change_24h=8.0, vwap=100.0, cvd=50.0),
        _snap(2000.0),
    )
    state = _build_current_state(app)

    assert state["stance"] == "STANDDOWN"                 # …forces stand-down
    assert state["standdown_active"] is True
    assert "source_health" in state                        # A1/D4.1 field attached
    assert any("Binance hacked" in a["msg"] for a in state["active_alerts"])
