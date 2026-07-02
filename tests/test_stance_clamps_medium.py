"""Audit MEDIUM — post-release blackout (M1) + XAU-proxy AGGRESSIVE guard (M2).

M1: get_next_tier1_event is forward-only, so a just-released Tier-1 was invisible to
the stance — a clean GREEN window immediately post-print could read AGGRESSIVE. Fixed
by a post-brain blackout clamp fed by calendar.get_last_tier1_event.

M2: PAXG is a gold PROXY that can de-peg/carry a premium; an XAU-only strong bias
could alone unlock AGGRESSIVE. Fixed by requiring BTC concurrence.
"""
from datetime import datetime, timedelta, timezone

import pytest

from config.settings import BIAS_STRONG, BTC_SYMBOL, POST_EVENT_BLACKOUT_MINUTES, XAU_SYMBOL
from src.collectors import calendar as cal
from src.outputs import api
from src.outputs.api import (
    _build_current_state,
    clamp_stance_for_post_release,
    clamp_stance_for_xau_only,
    create_app,
    get_last_tier1_event,
)

DHAKA = timezone(timedelta(hours=6))
NOW = datetime(2026, 6, 25, 18, 0, tzinfo=DHAKA)


def _state(stance="AGGRESSIVE", btc=90, xau=20) -> dict:
    return {"stance": stance, "stance_reason": "GREEN, strong bias",
            "standdown_active": False, "standdown_reason": None,
            "btc_bias_strength": btc, "xau_bias_strength": xau}


# ═════════════════════════════════════════════════════════════════════════════
# M1 — clamp_stance_for_post_release
# ═════════════════════════════════════════════════════════════════════════════
def test_post_release_caps_aggressive_within_blackout():
    s = clamp_stance_for_post_release(_state(), 10, POST_EVENT_BLACKOUT_MINUTES)
    assert s["stance"] == "CAUTIOUS"
    assert "post-release" in s["stance_reason"].lower()


def test_post_release_noop_outside_blackout():
    s = clamp_stance_for_post_release(_state(), POST_EVENT_BLACKOUT_MINUTES + 5,
                                      POST_EVENT_BLACKOUT_MINUTES)
    assert s["stance"] == "AGGRESSIVE"


def test_post_release_noop_when_no_past_event():
    s = clamp_stance_for_post_release(_state(), None, POST_EVENT_BLACKOUT_MINUTES)
    assert s["stance"] == "AGGRESSIVE"


# ═════════════════════════════════════════════════════════════════════════════
# get_last_tier1_event — most-recent past Tier-1 + minutes since
# ═════════════════════════════════════════════════════════════════════════════
def test_get_last_tier1_event_returns_most_recent_past(monkeypatch):
    monkeypatch.setattr(cal, "_calendar_cache", [
        {"name": "Old CPI", "tier": 1, "datetime_dhaka": "2026-06-25T17:45:00+06:00"},
        {"name": "Older FOMC", "tier": 1, "datetime_dhaka": "2026-06-24T18:00:00+06:00"},
        {"name": "Future NFP", "tier": 1, "datetime_dhaka": "2026-06-26T18:00:00+06:00"},
        {"name": "Minor", "tier": 3, "datetime_dhaka": "2026-06-25T17:55:00+06:00"},
    ])
    event, mins = get_last_tier1_event(NOW)
    assert event["name"] == "Old CPI"       # most recent PAST Tier-1 (17:45, 15m ago)
    assert mins == 15


def test_get_last_tier1_event_none_when_no_past(monkeypatch):
    monkeypatch.setattr(cal, "_calendar_cache", [
        {"name": "Future", "tier": 1, "datetime_dhaka": "2026-06-26T18:00:00+06:00"},
    ])
    assert get_last_tier1_event(NOW) == (None, None)


# ═════════════════════════════════════════════════════════════════════════════
# M2 — clamp_stance_for_xau_only
# ═════════════════════════════════════════════════════════════════════════════
def test_xau_only_aggressive_downgraded():
    s = clamp_stance_for_xau_only(_state(btc=40, xau=80), 40, 80, BIAS_STRONG)
    assert s["stance"] == "CAUTIOUS"
    assert "proxy" in s["stance_reason"].lower()


def test_btc_driven_aggressive_untouched():
    s = clamp_stance_for_xau_only(_state(btc=80, xau=20), 80, 20, BIAS_STRONG)
    assert s["stance"] == "AGGRESSIVE"          # BTC concurrence present


def test_dual_asset_aggressive_untouched():
    s = clamp_stance_for_xau_only(_state(btc=75, xau=80), 75, 80, BIAS_STRONG)
    assert s["stance"] == "AGGRESSIVE"          # both strong → fine


# ═════════════════════════════════════════════════════════════════════════════
# Integration — a just-released Tier-1 blocks AGGRESSIVE through _build_current_state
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


def test_build_current_state_blackout_after_release(monkeypatch):
    monkeypatch.setattr(api, "_now_dhaka", lambda: NOW)
    # A Tier-1 released 10 min ago; nothing upcoming for hours (so no pre-event caution).
    monkeypatch.setattr(cal, "_calendar_cache", [
        {"name": "US CPI", "tier": 1, "datetime_dhaka": "2026-06-25T17:50:00+06:00",
         "btc_dir_if_hot": "bearish", "xau_dir_if_hot": "bullish"},
        {"name": "Next FOMC", "tier": 1, "datetime_dhaka": "2026-06-27T18:00:00+06:00",
         "btc_dir_if_hot": "bearish", "xau_dir_if_hot": "bearish"},
    ])
    app = create_app()
    app.state.collector = _FakeCollector(
        _snap(105.0, change_1h=3.0, change_24h=8.0, vwap=100.0, cvd=50.0),  # strong BTC
        _snap(2000.0),
    )
    state = _build_current_state(app)
    assert state["stance"] == "CAUTIOUS"        # blocked by the post-release blackout
    assert "post-release" in state["stance_reason"].lower()
