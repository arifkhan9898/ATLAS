"""Audit-extension — HISTORICAL REPLAY sanity checks (companion to HISTORICAL_REPLAY_REPORT.md).

ATLAS is not a backtestable trading strategy, so instead of P&L we replay KNOWN past
day shapes through the real synthesizer and assert the stance/scoring ATLAS would have
produced matches what a reasonable discretionary trader would judge for that day
(CLAUDE.md §5 ladder, §8 news framework). Every number asserted here is quoted in
HISTORICAL_REPLAY_REPORT.md so the human-review report is test-backed.

Three day archetypes: a QUIET day, a scheduled-catalyst day (FOMC + NFP), and a
BREAKING-NEWS shock. The breaking-news section also PINS three coverage GAPS the
replay surfaced (marked xfail) so a future keyword/direction fix flips them to xpass
and gets noticed — none of these weaken an assertion; they document expected-correct
behavior that the current code does not yet meet.
"""
from datetime import datetime, timedelta, timezone

import pytest

from src.engine import brain, scorer

DHAKA = timezone(timedelta(hours=6))


def snap(price=100.0, vwap=100.0, change_1h=0.0, change_24h=0.0, cvd=0.0,
         atr_pct=50.0, is_stale=False) -> dict:
    return {
        "price": price, "change_1h": change_1h, "change_24h": change_24h,
        "atr_pct": atr_pct, "vwap": vwap, "above_vwap": price > vwap,
        "spark": [price], "cvd": cvd, "is_stale": is_stale,
        "last_update": "x",
    }


STRONG_BTC = snap(price=103, vwap=100, change_1h=2, change_24h=6, cvd=20)


def replay(monkeypatch, now, event, minutes, btc=None, xau=None) -> dict:
    """Drive build_atlas_state for a fixed moment + a stubbed next-Tier-1 event."""
    monkeypatch.setattr(brain, "get_next_tier1_event", lambda n: (event, minutes))
    return brain.build_atlas_state(
        now=now, btc_snapshot=btc or STRONG_BTC, xau_snapshot=xau or snap()
    )


def _ev(name, tier=1):
    return {"name": name, "tier": tier, "event_id": name.lower()}


# ═════════════════════════════════════════════════════════════════════════════
# ARCHETYPE 1 — QUIET DAY (Fri 2026-05-22): no Tier-1 catalysts scheduled
# Trader judgment: nothing to dodge; trade the London green windows, sit out the
# Dead Zone, treat the weekend as thin.
# ═════════════════════════════════════════════════════════════════════════════
QUIET_FRI = datetime(2026, 5, 22, 0, 0, tzinfo=DHAKA)


def test_quiet_day_dead_zone_is_standdown(monkeypatch):
    st = replay(monkeypatch, QUIET_FRI.replace(hour=2), None, None)
    assert (st["session_quality"], st["stance"]) == ("RED", "STANDDOWN")


def test_quiet_day_asia_open_is_cautious(monkeypatch):
    st = replay(monkeypatch, QUIET_FRI.replace(hour=7), None, None)
    assert (st["session_quality"], st["stance"]) == ("YELLOW", "CAUTIOUS")


def test_quiet_day_london_core_is_aggressive_with_strong_bias(monkeypatch):
    st = replay(monkeypatch, QUIET_FRI.replace(hour=18), None, None)
    assert (st["session_quality"], st["stance"]) == ("GREEN", "AGGRESSIVE")
    assert st["news_risk_level"] == "LOW"


def test_quiet_weekend_saturday_caps_green_to_cautious(monkeypatch):
    # Sat 2026-05-23 London Core: weekend caps GREEN→YELLOW → no AGGRESSIVE.
    st = replay(monkeypatch, datetime(2026, 5, 23, 18, 0, tzinfo=DHAKA), None, None)
    assert st["session_quality"] == "YELLOW"
    assert st["stance"] == "CAUTIOUS"


# ═════════════════════════════════════════════════════════════════════════════
# ARCHETYPE 2 — FOMC DAY (Wed 2026-06-17): a Tier-1 rate decision
# Trader judgment: fine to trade early, cut size an hour or two out, be flat and
# standing down through the print; risk level escalates as it approaches.
# ═════════════════════════════════════════════════════════════════════════════
FOMC_CORE = datetime(2026, 6, 17, 18, 0, tzinfo=DHAKA)   # London Core, weekday


@pytest.mark.parametrize("minutes,quality,stance,risk", [
    (240, "GREEN", "AGGRESSIVE", "MEDIUM"),   # ~4h out: clean, tradeable
    (90,  "GREEN", "CAUTIOUS",   "HIGH"),     # ~1.5h out: reduce size
    (45,  "RED",   "STANDDOWN",  "HIGH"),     # inside the 45m session-RED floor
    (20,  "RED",   "STANDDOWN",  "CRITICAL"), # imminent: hard standdown
])
def test_fomc_day_escalation_ladder(monkeypatch, minutes, quality, stance, risk):
    st = replay(monkeypatch, FOMC_CORE, _ev("FOMC"), minutes)
    assert st["session_quality"] == quality
    assert st["stance"] == stance
    assert st["news_risk_level"] == risk
    if stance == "STANDDOWN":
        assert st["standdown_active"] is True


# ═════════════════════════════════════════════════════════════════════════════
# ARCHETYPE 3a — NFP DAY (Fri 2026-06-05): a Tier-1 jobs print
# Trader judgment: same shape as FOMC — trade early, flatten into the number.
# ═════════════════════════════════════════════════════════════════════════════
NFP_OPEN = datetime(2026, 6, 5, 15, 0, tzinfo=DHAKA)   # London Open, weekday Friday


@pytest.mark.parametrize("minutes,stance", [
    (120, "AGGRESSIVE"),
    (60,  "CAUTIOUS"),
    (15,  "STANDDOWN"),
])
def test_nfp_day_escalation(monkeypatch, minutes, stance):
    st = replay(monkeypatch, NFP_OPEN, _ev("Non-Farm Payrolls"), minutes)
    assert st["stance"] == stance


# ═════════════════════════════════════════════════════════════════════════════
# ARCHETYPE 3b — the §8 CPI divergence, the single most exploitable pattern
# ═════════════════════════════════════════════════════════════════════════════
def test_hot_cpi_headline_flags_btc_down_xau_up_divergence():
    d = scorer.infer_news_direction("US CPI comes in hotter than expected at 4.2%")
    assert (d["btc"], d["xau"]) == ("bearish", "bullish")   # the divergence
    assert scorer.score_headline("US CPI hotter than expected", 0.95)["score"] >= 4


# ═════════════════════════════════════════════════════════════════════════════
# ARCHETYPE 4 — BREAKING-NEWS SHOCK day: what alerts, what direction
# Confirmed-correct catalysts (a reasonable trader would want each of these):
# ═════════════════════════════════════════════════════════════════════════════
@pytest.mark.parametrize("headline,xau_dir", [
    ("War escalates in the region, markets sell off", "bullish"),   # safe-haven gold
    ("Iran invades neighbor overnight", "bullish"),
    ("Missile attacks reported near shipping lane", "bullish"),
])
def test_geopolitical_shock_alerts_and_bids_gold(headline, xau_dir):
    assert scorer.score_headline(headline, 0.95)["score"] >= 4      # alert-worthy
    assert scorer.infer_news_direction(headline)["xau"] == xau_dir  # §8 safe-haven


def test_rate_cut_headline_is_dual_bullish():
    # §8: a Fed cut is bullish for BOTH BTC and XAU (weaker USD).
    d = scorer.infer_news_direction("Fed cuts rates by 50bps in emergency move")
    assert d["btc"] == "bullish" and d["xau"] == "bullish"
    assert scorer.score_headline("Fed cuts rates by 50bps", 0.95)["score"] >= 4


def test_well_phrased_etf_approval_alerts_btc_bullish():
    # The phrasing that DOES work today (contrast with the xfail gap below).
    assert scorer.score_headline("Bitcoin ETF approved by SEC", 0.95)["score"] >= 4
    assert scorer.infer_news_direction("Bitcoin ETF approved by SEC")["btc"] == "bullish"


# ── Breaking-news coverage gaps the replay surfaced — now CLOSED (GAP-1/2/3) ──────
# These assert the EXPECTED-CORRECT trader outcome. They were xfail tripwires until
# the scorer's keyword/direction coverage was extended; they now pass (the fix is in
# TIER_1_KEYWORDS + scorer._NEWS_THEMES + the ETF verb-proximity rule).
def test_gap_airstrikes_plural_should_alert():
    # GAP-1: the plural "airstrikes" is now a Tier-1 keyword → a real geo shock alerts.
    assert scorer.score_headline("Israel launches airstrikes on Iran", 0.95)["score"] >= 4
    d = scorer.infer_news_direction("Israel launches airstrikes on Iran")
    assert d["xau"] == "bullish"                         # safe-haven bid (has a real edge)


def test_gap_spot_etf_approval_phrasing_should_alert():
    # GAP-2: "approves … etf" non-adjacent now scores AND reads BTC-bullish.
    assert scorer.score_headline("SEC approves spot Bitcoin ETF", 0.95)["score"] >= 4
    d = scorer.infer_news_direction("SEC approves spot Bitcoin ETF")
    assert d["btc"] == "bullish" and d["theme"] == "ETF approval"


def test_gap_spot_etf_denial_reads_bearish():
    # The mirror: a rejection of the SAME noun must read BEARISH, not approval.
    d = scorer.infer_news_direction("SEC rejects spot Bitcoin ETF again")
    assert d["btc"] == "bearish" and d["theme"] == "ETF denial"


def test_gap_exchange_hack_should_infer_btc_down_xau_up():
    # GAP-3: the §8 hack → BTC-down / XAU-up (flight to safety) is now encoded.
    d = scorer.infer_news_direction("Major crypto exchange hacked, $1.5B stolen")
    assert d["btc"] == "bearish" and d["xau"] == "bullish"
