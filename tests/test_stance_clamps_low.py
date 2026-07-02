"""Audit LOW — stance/news alignment (L3), divergence wording (L5), NFP date (L1).

L3: a MEDIUM news gauge (Tier-1 91–240 min) could sit beside AGGRESSIVE; now it caps
at CAUTIOUS. L5: a divergent dual-strong AGGRESSIVE ("BTC & XAU biases strong") now
carries an explicit "biases DIVERGE" note instead of reading as mutual confirmation.
L1: the Jun NFP moved to the correct 2026-07-02 (Fri 07-03 is the observed holiday).
"""
from datetime import datetime, timedelta, timezone

import pytest

from config import events_2026
from config.settings import BIAS_STRONG
from src.outputs.api import annotate_stance_divergence, clamp_stance_for_medium_news

DHAKA = timezone(timedelta(hours=6))


# ═════════════════════════════════════════════════════════════════════════════
# L3 — MEDIUM news gauge caps AGGRESSIVE
# ═════════════════════════════════════════════════════════════════════════════
def test_medium_news_caps_aggressive():
    state = {"stance": "AGGRESSIVE", "stance_reason": "GREEN, strong bias",
             "standdown_active": False, "news_risk_level": "MEDIUM"}
    out = clamp_stance_for_medium_news(state)
    assert out["stance"] == "CAUTIOUS"
    assert "MEDIUM" in out["stance_reason"]


def test_low_news_leaves_aggressive():
    state = {"stance": "AGGRESSIVE", "stance_reason": "x", "news_risk_level": "LOW"}
    out = clamp_stance_for_medium_news(state)
    assert out["stance"] == "AGGRESSIVE"


# ═════════════════════════════════════════════════════════════════════════════
# L5 — divergent dual-strong AGGRESSIVE is annotated (stance unchanged)
# ═════════════════════════════════════════════════════════════════════════════
def test_divergent_dual_strong_is_annotated():
    state = {"stance": "AGGRESSIVE", "stance_reason": "BTC & XAU biases strong (70/70)",
             "btc_bias": "BULLISH", "btc_bias_strength": 70,
             "xau_bias": "BEARISH", "xau_bias_strength": 70}
    out = annotate_stance_divergence(state, BIAS_STRONG)
    assert out["stance"] == "AGGRESSIVE"            # wording only — stance never changes
    assert "DIVERGE" in out["stance_reason"]


def test_agreeing_dual_strong_not_annotated():
    state = {"stance": "AGGRESSIVE", "stance_reason": "BTC & XAU biases strong",
             "btc_bias": "BULLISH", "btc_bias_strength": 70,
             "xau_bias": "BULLISH", "xau_bias_strength": 70}
    out = annotate_stance_divergence(state, BIAS_STRONG)
    assert "DIVERGE" not in out["stance_reason"]     # both bullish → genuine confirmation


def test_single_asset_aggressive_not_annotated():
    state = {"stance": "AGGRESSIVE", "stance_reason": "BTC bias strong (70)",
             "btc_bias": "BULLISH", "btc_bias_strength": 70,
             "xau_bias": "BEARISH", "xau_bias_strength": 30}
    out = annotate_stance_divergence(state, BIAS_STRONG)
    assert "DIVERGE" not in out["stance_reason"]     # XAU not strong → no false-confirm risk


# ═════════════════════════════════════════════════════════════════════════════
# L1 — the Jun NFP is on the correct (holiday-adjusted) date
# ═════════════════════════════════════════════════════════════════════════════
def test_jun_nfp_moved_off_observed_holiday():
    nfp = next(e for e in events_2026.EVENTS_2026 if e.get("event_id", "").startswith("NFP_2026_07"))
    dt = datetime.fromisoformat(nfp["datetime_dhaka"])
    assert (dt.month, dt.day) == (7, 2)              # Thu 07-02, not the observed-holiday 07-03
    assert dt.weekday() == 3                          # Thursday
