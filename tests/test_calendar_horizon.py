"""Audit fix C2 — an exhausted calendar horizon must not read as 'quiet'.

AUDIT_REPORT.md C2: the hardcoded fallback ends 2026-12-23. Past that (or on any
all-past cache), if the live feed is also down/thin, ``get_next_tier1_event`` →
``(None, None)`` → ``news_risk_level`` LOW → a GREEN strong-bias window reaches rule
6 AGGRESSIVE — the desk is told to size up into a week that may actually contain an
unlisted Tier-1, with no standdown and no health signal. Nothing distinguished
"genuinely quiet" from "calendar exhausted".

The fix:
  • ``calendar.calendar_horizon_exhausted(now)`` — True when the cache has NO event
    after ``now`` (the whole schedule is in the past → we cannot confirm the near
    future is clear).
  • ``api.clamp_stance_for_calendar_gap(state, exhausted)`` — downgrades AGGRESSIVE →
    CAUTIOUS and raises ``news_risk_level`` LOW → MEDIUM (unknown risk, never quiet);
    applied in ``_build_current_state`` so brain.py stays pure.
  • ``assemble_health(..., calendar_exhausted=…)`` → surfaces + degrades.
"""
from datetime import datetime, timedelta, timezone

import pytest

from config.settings import BTC_SYMBOL, XAU_SYMBOL
from src.collectors import calendar as cal
from src.outputs import api
from src.outputs.api import (
    _build_current_state,
    assemble_health,
    clamp_stance_for_calendar_gap,
    create_app,
)

DHAKA = timezone(timedelta(hours=6))
# Thu 2026-06-25 18:00 Dhaka = London Core → base GREEN (a strong bias could reach
# AGGRESSIVE here if the calendar were NOT exhausted).
GREEN_NOW = datetime(2026, 6, 25, 18, 0, tzinfo=DHAKA)


def _past_event() -> dict:
    """A Tier-1 event a day BEFORE GREEN_NOW → the cache holds no future event."""
    return {
        "name": "Old CPI", "tier": 1,
        "datetime_dhaka": "2026-06-24T18:30:00+06:00",
        "btc_dir_if_hot": "bearish", "xau_dir_if_hot": "bullish",
    }


def _future_event() -> dict:
    return {
        "name": "Next CPI", "tier": 1,
        "datetime_dhaka": "2026-06-26T18:30:00+06:00",
        "btc_dir_if_hot": "bearish", "xau_dir_if_hot": "bullish",
    }


# ═════════════════════════════════════════════════════════════════════════════
# calendar_horizon_exhausted — pure
# ═════════════════════════════════════════════════════════════════════════════
def test_horizon_exhausted_true_when_all_events_past(monkeypatch):
    monkeypatch.setattr(cal, "_calendar_cache", [_past_event()])
    assert cal.calendar_horizon_exhausted(GREEN_NOW) is True


def test_horizon_not_exhausted_with_a_future_event(monkeypatch):
    monkeypatch.setattr(cal, "_calendar_cache", [_past_event(), _future_event()])
    assert cal.calendar_horizon_exhausted(GREEN_NOW) is False


def test_horizon_exhausted_true_on_empty_cache(monkeypatch):
    monkeypatch.setattr(cal, "_calendar_cache", [])
    assert cal.calendar_horizon_exhausted(GREEN_NOW) is True


def test_default_hardcoded_cache_not_exhausted_this_year():
    # As of a mid-2026 date the hardcoded list (through 2026-12-23) still has future
    # events → not exhausted (guards against the clamp firing in normal operation).
    assert cal.calendar_horizon_exhausted(GREEN_NOW) is False


# ═════════════════════════════════════════════════════════════════════════════
# clamp_stance_for_calendar_gap — pure
# ═════════════════════════════════════════════════════════════════════════════
def test_clamp_downgrades_aggressive_and_raises_news_risk():
    state = {"stance": "AGGRESSIVE", "stance_reason": "GREEN, strong bias",
             "news_risk_level": "LOW"}
    out = clamp_stance_for_calendar_gap(state, calendar_exhausted=True)
    assert out["stance"] == "CAUTIOUS"
    assert out["news_risk_level"] == "MEDIUM"
    assert "exhaust" in out["stance_reason"].lower()


def test_clamp_noop_when_not_exhausted():
    state = {"stance": "AGGRESSIVE", "stance_reason": "GREEN, strong bias",
             "news_risk_level": "LOW"}
    out = clamp_stance_for_calendar_gap(dict(state), calendar_exhausted=False)
    assert out == state


def test_clamp_raises_news_risk_floor_but_keeps_non_aggressive_stance():
    state = {"stance": "CAUTIOUS", "stance_reason": "moderate", "news_risk_level": "LOW"}
    out = clamp_stance_for_calendar_gap(state, calendar_exhausted=True)
    assert out["stance"] == "CAUTIOUS"             # not touched (already conservative)
    assert out["news_risk_level"] == "MEDIUM"      # floor still raised (unknown risk)


def test_clamp_leaves_elevated_news_risk_untouched():
    state = {"stance": "CAUTIOUS", "stance_reason": "x", "news_risk_level": "HIGH"}
    out = clamp_stance_for_calendar_gap(state, calendar_exhausted=True)
    assert out["news_risk_level"] == "HIGH"        # only the LOW floor is raised


# ═════════════════════════════════════════════════════════════════════════════
# assemble_health — calendar_exhausted term (default OFF)
# ═════════════════════════════════════════════════════════════════════════════
def _fresh() -> dict:
    return {"price": 100.0, "is_stale": False}


def test_health_degraded_when_calendar_exhausted():
    health = assemble_health(
        _fresh(), _fresh(), "live", {"CNBC": "ok"}, GREEN_NOW, GREEN_NOW, GREEN_NOW,
        calendar_exhausted=True,
    )
    assert health["status"] == "degraded"
    assert health["calendar_exhausted"] is True


def test_health_calendar_exhausted_off_by_default():
    health = assemble_health(
        _fresh(), _fresh(), "live", {"CNBC": "ok"}, GREEN_NOW, GREEN_NOW, GREEN_NOW,
    )
    assert health["status"] == "ok"
    assert health["calendar_exhausted"] is False


# ═════════════════════════════════════════════════════════════════════════════
# Integration — the orchestrator blocks AGGRESSIVE when the horizon is exhausted
# ═════════════════════════════════════════════════════════════════════════════
class _FakeCollector:
    def __init__(self, btc, xau):
        self._by = {BTC_SYMBOL: btc, XAU_SYMBOL: xau}

    def snapshot(self, symbol):
        return self._by[symbol]


def _snap(price, *, change_1h=0.0, change_24h=0.0, vwap=None, cvd=0.0,
          atr_pct=40.0, stale=False) -> dict:
    vwap = price if vwap is None else vwap
    return {
        "price": price, "change_1h": change_1h, "change_24h": change_24h,
        "atr_pct": atr_pct, "vwap": vwap, "above_vwap": price >= vwap,
        "spark": [vwap, price], "cvd": cvd, "is_stale": stale,
        "last_update": GREEN_NOW.isoformat(),
    }


def test_build_current_state_blocks_aggressive_when_horizon_exhausted(monkeypatch):
    # Strong BTC bias + GREEN window + no future Tier-1 → WOULD be AGGRESSIVE...
    monkeypatch.setattr(api, "_now_dhaka", lambda: GREEN_NOW)
    monkeypatch.setattr(cal, "_calendar_cache", [_past_event()])   # ...but horizon exhausted

    strong_btc = _snap(105.0, change_1h=3.0, change_24h=8.0, vwap=100.0, cvd=50.0)
    neutral_xau = _snap(2000.0, vwap=2000.0)

    app = create_app()
    app.state.collector = _FakeCollector(strong_btc, neutral_xau)
    state = _build_current_state(app)

    assert state["stance"] == "CAUTIOUS"           # NOT AGGRESSIVE into an unknown week
    assert state["news_risk_level"] == "MEDIUM"    # not the falsely-'quiet' LOW
    assert "exhaust" in state["stance_reason"].lower()


def test_build_current_state_allows_aggressive_when_horizon_intact(monkeypatch):
    # Same bias/window, but a future event exists → clamp is a no-op, AGGRESSIVE stands.
    monkeypatch.setattr(api, "_now_dhaka", lambda: GREEN_NOW)
    monkeypatch.setattr(cal, "_calendar_cache", [_past_event(), _future_event()])
    # The future event is >90m away (next day), so it doesn't itself force caution.

    strong_btc = _snap(105.0, change_1h=3.0, change_24h=8.0, vwap=100.0, cvd=50.0)
    neutral_xau = _snap(2000.0, vwap=2000.0)

    app = create_app()
    app.state.collector = _FakeCollector(strong_btc, neutral_xau)
    state = _build_current_state(app)

    assert state["stance"] == "AGGRESSIVE"
