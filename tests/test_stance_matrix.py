"""Audit-extension — exhaustive input→stance branch matrix.

Two levels, both network-free and wall-clock-free (CLAUDE.md §11):

  1. UNIT (decide_stance in isolation) — every rule in the §5 ladder fired alone,
     every ORDER boundary (which rule wins when two could fire), every numeric
     THRESHOLD boundary (30 / 90 min, ATR 80, bias 60), and — the audit's focus —
     the CONSERVATIVE-DEFAULT paths: stale data and "no strong edge" must never
     escalate to AGGRESSIVE and must never over-escalate to STANDDOWN on their own.

  2. WIRED (build_atlas_state with the calendar monkeypatched) — the same ladder
     reached through the real session engine + bias blend, proving the
     calendar × session × price × news combinations resolve to the documented
     stance end-to-end. The calendar is the only nondeterministic input, so it is
     stubbed; `now`, snapshots, dxy/us10y are all supplied.

These extend (never weaken) the Session-3 assertions in tests/test_brain.py.
"""
from datetime import datetime, timedelta, timezone

import pytest

from config import settings
from src.engine import brain

DHAKA = timezone(timedelta(hours=6))

# Reference thresholds (read from settings so the tests track the config, not a copy).
STANDDOWN = settings.STANDDOWN_MINUTES        # 30
CAUTION = settings.CAUTION_MINUTES            # 90
RED_MIN = settings.SESSION_RED_MINUTES        # 45
ATR_SPIKE = settings.ATR_SPIKE_PERCENTILE     # 80
STRONG = settings.BIAS_STRONG                 # 60


# A GREEN weekday moment (Thu 2026-06-25 18:00 = London Core) and a RED one
# (Dead Zone 02:00). Asia has no DST so a fixed +06:00 offset is exact.
GREEN_NOW = datetime(2026, 6, 25, 18, 0, tzinfo=DHAKA)   # London Core → GREEN base
RED_NOW = datetime(2026, 6, 25, 2, 0, tzinfo=DHAKA)      # Dead Zone → RED base
YELLOW_NOW = datetime(2026, 6, 25, 7, 0, tzinfo=DHAKA)   # Asia Open → YELLOW base


def snap(price=100.0, vwap=100.0, change_1h=0.0, change_24h=0.0, cvd=0.0,
         atr_pct=50.0, is_stale=False) -> dict:
    """§5-shaped snapshot with controllable bias / staleness / volatility inputs."""
    return {
        "price": price, "change_1h": change_1h, "change_24h": change_24h,
        "atr_pct": atr_pct, "vwap": vwap, "above_vwap": price > vwap,
        "spark": [price], "cvd": cvd, "is_stale": is_stale,
        "last_update": "2026-06-25T18:00:00+06:00",
    }


# ═════════════════════════════════════════════════════════════════════════════
# UNIT — decide_stance, each ladder rule fired IN ISOLATION
# ═════════════════════════════════════════════════════════════════════════════
def test_rule1_tier1_imminent_is_standdown():
    r = brain.decide_stance("GREEN", 90, 90, next_tier1_minutes=STANDDOWN,
                            atr_percentile=50, any_stale=False)
    assert r["stance"] == "STANDDOWN"
    assert "stand down" in r["stance_reason"].lower()


def test_rule2_session_red_is_standdown():
    r = brain.decide_stance("RED", 90, 90, next_tier1_minutes=None,
                            atr_percentile=50, any_stale=False)
    assert r["stance"] == "STANDDOWN"
    assert "RED" in r["stance_reason"]


def test_rule3_tier1_approaching_is_cautious():
    r = brain.decide_stance("GREEN", 90, 90, next_tier1_minutes=CAUTION,
                            atr_percentile=50, any_stale=False)
    assert r["stance"] == "CAUTIOUS"
    assert "reduce size" in r["stance_reason"]


def test_rule4_atr_spike_is_cautious():
    r = brain.decide_stance("GREEN", 90, 90, next_tier1_minutes=None,
                            atr_percentile=ATR_SPIKE + 1, any_stale=False)
    assert r["stance"] == "CAUTIOUS"
    assert "volatility" in r["stance_reason"]


def test_rule5_stale_is_cautious_never_aggressive():
    # Stale on an otherwise perfect AGGRESSIVE setup → CAUTIOUS, not AGGRESSIVE.
    r = brain.decide_stance("GREEN", 95, 95, next_tier1_minutes=None,
                            atr_percentile=50, any_stale=True)
    assert r["stance"] == "CAUTIOUS"
    assert "stale" in r["stance_reason"].lower()


def test_rule6_green_strong_bias_is_aggressive():
    r = brain.decide_stance("GREEN", STRONG + 1, 10, next_tier1_minutes=None,
                            atr_percentile=50, any_stale=False)
    assert r["stance"] == "AGGRESSIVE"
    assert "BTC" in r["stance_reason"]


def test_rule6_aggressive_names_both_when_both_strong():
    r = brain.decide_stance("GREEN", STRONG + 5, STRONG + 5, next_tier1_minutes=None,
                            atr_percentile=50, any_stale=False)
    assert r["stance"] == "AGGRESSIVE"
    assert "BTC & XAU" in r["stance_reason"]


def test_rule6_aggressive_names_xau_when_only_xau_strong():
    r = brain.decide_stance("GREEN", 10, STRONG + 1, next_tier1_minutes=None,
                            atr_percentile=50, any_stale=False)
    assert r["stance"] == "AGGRESSIVE"
    assert "XAU" in r["stance_reason"]


def test_rule7_green_weak_bias_default_cautious():
    r = brain.decide_stance("GREEN", STRONG - 5, STRONG - 5, next_tier1_minutes=None,
                            atr_percentile=50, any_stale=False)
    assert r["stance"] == "CAUTIOUS"
    assert "no strong edge" in r["stance_reason"]


def test_rule7_yellow_default_cautious():
    r = brain.decide_stance("YELLOW", 90, 90, next_tier1_minutes=None,
                            atr_percentile=50, any_stale=False)
    assert r["stance"] == "CAUTIOUS"


# ═════════════════════════════════════════════════════════════════════════════
# UNIT — PRIORITY: when two rules could fire, the earlier one wins (first-match)
# ═════════════════════════════════════════════════════════════════════════════
def test_priority_imminent_news_beats_red_session():
    # Both would STANDDOWN, but rule 1's reason (news) must win over rule 2 (RED).
    r = brain.decide_stance("RED", 90, 90, next_tier1_minutes=STANDDOWN,
                            atr_percentile=99, any_stale=True)
    assert r["stance"] == "STANDDOWN"
    assert "news" in r["stance_reason"].lower()


def test_priority_red_session_beats_approaching_news():
    # RED (rule 2) outranks the CAUTIOUS news window (rule 3) → STANDDOWN, not CAUTIOUS.
    r = brain.decide_stance("RED", 90, 90, next_tier1_minutes=CAUTION,
                            atr_percentile=50, any_stale=False)
    assert r["stance"] == "STANDDOWN"
    assert "RED" in r["stance_reason"]


def test_priority_approaching_news_beats_atr_spike():
    r = brain.decide_stance("GREEN", 90, 90, next_tier1_minutes=CAUTION,
                            atr_percentile=ATR_SPIKE + 5, any_stale=False)
    assert r["stance"] == "CAUTIOUS"
    assert "reduce size" in r["stance_reason"]  # news reason, not ATR reason


def test_priority_atr_spike_beats_stale():
    r = brain.decide_stance("GREEN", 90, 90, next_tier1_minutes=None,
                            atr_percentile=ATR_SPIKE + 5, any_stale=True)
    assert r["stance"] == "CAUTIOUS"
    assert "volatility" in r["stance_reason"]  # ATR reason, not stale reason


def test_priority_stale_beats_aggressive():
    # The single most safety-critical precedence: stale data must veto AGGRESSIVE.
    r = brain.decide_stance("GREEN", 99, 99, next_tier1_minutes=None,
                            atr_percentile=50, any_stale=True)
    assert r["stance"] == "CAUTIOUS"
    assert "stale" in r["stance_reason"].lower()


# ═════════════════════════════════════════════════════════════════════════════
# UNIT — NUMERIC boundaries (the exact tipping points of each threshold)
# ═════════════════════════════════════════════════════════════════════════════
@pytest.mark.parametrize("minutes,expected", [
    (STANDDOWN - 1, "STANDDOWN"),   # inside standdown
    (STANDDOWN, "STANDDOWN"),       # boundary is inclusive (<=)
    (STANDDOWN + 1, "CAUTIOUS"),    # just outside → falls to the caution window
    (CAUTION, "CAUTIOUS"),          # caution boundary inclusive
    (CAUTION + 1, "AGGRESSIVE"),    # just past caution, GREEN + strong → AGGRESSIVE
])
def test_news_minute_boundaries(minutes, expected):
    r = brain.decide_stance("GREEN", 90, 10, next_tier1_minutes=minutes,
                            atr_percentile=50, any_stale=False)
    assert r["stance"] == expected


def test_atr_boundary_is_strict_greater_than():
    # Exactly at the threshold is NOT a spike (rule uses > not >=).
    at = brain.decide_stance("GREEN", 90, 10, None, atr_percentile=ATR_SPIKE, any_stale=False)
    over = brain.decide_stance("GREEN", 90, 10, None, atr_percentile=ATR_SPIKE + 0.1, any_stale=False)
    assert at["stance"] == "AGGRESSIVE"   # not a spike → strong bias wins
    assert over["stance"] == "CAUTIOUS"   # spike → downgraded


def test_bias_strong_boundary_is_strict_greater_than():
    # bias == BIAS_STRONG is NOT strong enough for AGGRESSIVE (rule uses > not >=).
    at = brain.decide_stance("GREEN", STRONG, STRONG, None, atr_percentile=50, any_stale=False)
    over = brain.decide_stance("GREEN", STRONG + 1, 10, None, atr_percentile=50, any_stale=False)
    assert at["stance"] == "CAUTIOUS"
    assert over["stance"] == "AGGRESSIVE"


# ═════════════════════════════════════════════════════════════════════════════
# UNIT — CONSERVATIVE-DEFAULT invariants (the audit's core concern)
# ═════════════════════════════════════════════════════════════════════════════
def test_no_tier1_event_none_minutes_does_not_crash_or_standdown():
    # (None, None) = "no Tier 1 left this cycle" must be handled, never a false standdown.
    r = brain.decide_stance("GREEN", 70, 10, next_tier1_minutes=None,
                            atr_percentile=50, any_stale=False)
    assert r["stance"] == "AGGRESSIVE"


def test_none_atr_percentile_is_safe():
    r = brain.decide_stance("GREEN", 70, 10, next_tier1_minutes=None,
                            atr_percentile=None, any_stale=False)
    assert r["stance"] == "AGGRESSIVE"


def test_strong_bias_but_not_green_is_never_aggressive():
    # AGGRESSIVE requires a GREEN window — strong bias alone must not unlock it.
    for q in ("YELLOW", "RED"):
        r = brain.decide_stance(q, 99, 99, next_tier1_minutes=None,
                                atr_percentile=50, any_stale=False)
        assert r["stance"] != "AGGRESSIVE"


def test_stale_never_escalates_to_standdown_alone():
    # A quiet feed is not a market emergency: stale → CAUTIOUS, never STANDDOWN (§11).
    r = brain.decide_stance("YELLOW", 10, 10, next_tier1_minutes=None,
                            atr_percentile=50, any_stale=True)
    assert r["stance"] == "CAUTIOUS"


# ═════════════════════════════════════════════════════════════════════════════
# WIRED — build_atlas_state: calendar × session × price × news → stance
# ═════════════════════════════════════════════════════════════════════════════
def _event(name="US CPI", tier=1):
    return {"name": name, "tier": tier, "event_id": f"{name}-x"}


def _patch_calendar(monkeypatch, event, minutes):
    """Force brain.get_next_tier1_event to a fixed (event, minutes) — the only
    nondeterministic input to build_atlas_state."""
    monkeypatch.setattr(brain, "get_next_tier1_event", lambda now: (event, minutes))


def test_wired_clean_green_strong_bias_is_aggressive(monkeypatch):
    _patch_calendar(monkeypatch, None, None)   # no Tier 1 event pending
    st = brain.build_atlas_state(
        now=GREEN_NOW,
        btc_snapshot=snap(price=103, vwap=100, change_1h=2, change_24h=6, cvd=20),
        xau_snapshot=snap(price=100),
    )
    assert st["session_quality"] == "GREEN"
    assert st["stance"] == "AGGRESSIVE"
    assert st["standdown_active"] is False


def test_wired_tier1_within_standdown_is_standdown(monkeypatch):
    _patch_calendar(monkeypatch, _event("FOMC"), STANDDOWN - 5)
    st = brain.build_atlas_state(
        now=GREEN_NOW,
        btc_snapshot=snap(price=103, vwap=100, change_1h=2, change_24h=6, cvd=20),
        xau_snapshot=snap(),
    )
    assert st["stance"] == "STANDDOWN"
    assert st["standdown_active"] is True
    assert st["standdown_reason"]
    # News floor also forces the session RED (<= SESSION_RED_MINUTES).
    assert st["session_quality"] == "RED"


def test_wired_tier1_caution_window_is_cautious(monkeypatch):
    # 60 min: past standdown+session-red (45) but inside caution (90) → CAUTIOUS.
    _patch_calendar(monkeypatch, _event("US CPI"), 60)
    st = brain.build_atlas_state(
        now=GREEN_NOW,
        btc_snapshot=snap(price=103, vwap=100, change_1h=2, change_24h=6, cvd=20),
        xau_snapshot=snap(),
    )
    assert st["stance"] == "CAUTIOUS"
    assert st["standdown_active"] is False
    assert st["session_quality"] == "GREEN"  # 60 > 45 → not news-floored
    assert st["news_risk_level"] in ("MEDIUM", "HIGH")


def test_wired_red_session_dead_zone_is_standdown(monkeypatch):
    _patch_calendar(monkeypatch, None, None)
    st = brain.build_atlas_state(
        now=RED_NOW,
        btc_snapshot=snap(price=103, vwap=100, change_1h=2, change_24h=6, cvd=20),
        xau_snapshot=snap(),
    )
    assert st["session_quality"] == "RED"
    assert st["stance"] == "STANDDOWN"


def test_wired_stale_price_forces_cautious_not_aggressive(monkeypatch):
    # Perfect AGGRESSIVE setup, but BTC snapshot is stale → conservative CAUTIOUS.
    _patch_calendar(monkeypatch, None, None)
    st = brain.build_atlas_state(
        now=GREEN_NOW,
        btc_snapshot=snap(price=103, vwap=100, change_1h=2, change_24h=6, cvd=20, is_stale=True),
        xau_snapshot=snap(),
    )
    assert st["session_quality"] == "GREEN"
    assert st["stance"] == "CAUTIOUS"
    assert "stale" in st["stance_reason"].lower()


def test_wired_atr_spike_downgrades_green_to_cautious(monkeypatch):
    # BTC ATR 90 > 80 → desk-vol proxy spikes: session GREEN→YELLOW AND stance CAUTIOUS.
    _patch_calendar(monkeypatch, None, None)
    st = brain.build_atlas_state(
        now=GREEN_NOW,
        btc_snapshot=snap(price=103, vwap=100, change_1h=2, change_24h=6, cvd=20, atr_pct=90),
        xau_snapshot=snap(atr_pct=50),
    )
    assert st["session_quality"] == "YELLOW"     # ATR dropped one level
    assert st["stance"] == "CAUTIOUS"


def test_wired_yellow_window_weak_bias_is_cautious(monkeypatch):
    _patch_calendar(monkeypatch, None, None)
    st = brain.build_atlas_state(
        now=YELLOW_NOW,
        btc_snapshot=snap(price=100.2, vwap=100, change_1h=0.1),  # weak lean
        xau_snapshot=snap(),
    )
    assert st["session_quality"] == "YELLOW"
    assert st["stance"] == "CAUTIOUS"


def test_wired_stance_is_the_only_trade_verdict(monkeypatch):
    # Invariant #2: exactly one overall verdict field, and standdown_active mirrors it.
    _patch_calendar(monkeypatch, _event("NFP"), STANDDOWN - 1)
    st = brain.build_atlas_state(now=GREEN_NOW, btc_snapshot=snap(), xau_snapshot=snap())
    assert st["stance"] in ("AGGRESSIVE", "CAUTIOUS", "STANDDOWN")
    assert st["standdown_active"] == (st["stance"] == "STANDDOWN")
