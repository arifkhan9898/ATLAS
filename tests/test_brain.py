"""Session 3 tests — the brain / synthesizer (pure Layer A + assembly).

Hammers the four Layer-A pure functions (bias blend, news risk level, the stance
ladder with each rule fired in isolation AND priority proven, the alert feed) then
verifies build_atlas_state() assembles a complete, correctly-typed §5 AtlasState
from a FIXED ``now`` + synthetic snapshots — including the None-safe "no upcoming
Tier 1 event" path. No network, no wall clock (CLAUDE.md §11 testability).
"""
from datetime import datetime, timedelta, timezone

import pytest

from config import settings
from src.engine import brain

# Fixed Dhaka offset (+06:00). Asia/Dhaka has no DST, so a fixed-offset tz builds
# deterministic test datetimes that match the modules' pytz Asia/Dhaka exactly.
DHAKA = timezone(timedelta(hours=6))


# ── Snapshot factory ─────────────────────────────────────────────────────────
def snap(
    price=100.0,
    vwap=100.0,
    change_1h=0.0,
    change_24h=0.0,
    cvd=0.0,
    atr_pct=50.0,
    is_stale=False,
) -> dict:
    """Build a §5-shaped price snapshot with controllable bias inputs."""
    return {
        "price": price,
        "change_1h": change_1h,
        "change_24h": change_24h,
        "atr_pct": atr_pct,
        "vwap": vwap,
        "above_vwap": price > vwap,
        "spark": [price],
        "cvd": cvd,
        "is_stale": is_stale,
        "last_update": "2026-06-25T18:00:00+06:00",
    }


# ═════════════════════════════════════════════════════════════════════════════
# compute_asset_bias
# ═════════════════════════════════════════════════════════════════════════════
def test_bias_weights_total_one():
    # The four weights MUST sum to 1.0 or strength can exceed 0–100 (CLAUDE.md §5).
    total = (
        settings.BIAS_WEIGHT_VWAP
        + settings.BIAS_WEIGHT_MOMENTUM
        + settings.BIAS_WEIGHT_TREND
        + settings.BIAS_WEIGHT_CVD
    )
    assert total == pytest.approx(1.0)


def test_bias_all_signals_bullish_is_strong_bullish():
    # Well above VWAP, positive momentum + trend + order flow → max conviction.
    b = brain.compute_asset_bias(
        snap(price=103.0, vwap=100.0, change_1h=2.0, change_24h=6.0, cvd=12.0)
    )
    assert b["bias"] == "BULLISH"
    assert b["strength"] == 100
    assert "Above VWAP" in b["reason"]


def test_bias_all_signals_bearish_is_strong_bearish():
    # The mirror image of the bullish case.
    b = brain.compute_asset_bias(
        snap(price=97.0, vwap=100.0, change_1h=-2.0, change_24h=-6.0, cvd=-12.0)
    )
    assert b["bias"] == "BEARISH"
    assert b["strength"] == 100
    assert "Below VWAP" in b["reason"]


def test_bias_flat_signals_is_neutral():
    b = brain.compute_asset_bias(
        snap(price=100.0, vwap=100.0, change_1h=0.0, change_24h=0.0, cvd=0.0)
    )
    assert b["bias"] == "NEUTRAL"
    assert b["strength"] < settings.BIAS_NEUTRAL_BAND
    assert "no clear lean" in b["reason"]


def test_bias_stale_snapshot_appends_stale_note():
    b = brain.compute_asset_bias(
        snap(price=103.0, vwap=100.0, change_1h=2.0, change_24h=6.0, cvd=12.0, is_stale=True)
    )
    # The stale note MUST be the trailing fragment so .endswith() detects it.
    assert b["reason"].endswith("(last known — data stale)")


def test_bias_conflicting_signals_partial_cancellation():
    # Above VWAP (+2%, full +1 vote) but momentum/trend/flow all negative.
    # Net = 0.35 - 0.25 - 0.25 - 0.15 = -0.30 → strength 30, BEARISH (a partial,
    # not full-conviction, lean — the cancellation shows in the strength).
    b = brain.compute_asset_bias(
        snap(price=102.0, vwap=100.0, change_1h=-1.0, change_24h=-3.0, cvd=-5.0)
    )
    assert b["bias"] == "BEARISH"
    assert b["strength"] == 30
    assert b["strength"] < 100  # genuinely weaker than the fully-aligned case


def test_bias_cancellation_into_neutral_band():
    # Strong VWAP pull up vs momentum + flow down nearly cancels → NEUTRAL.
    b = brain.compute_asset_bias(
        snap(price=101.0, vwap=100.0, change_1h=-1.0, change_24h=0.0, cvd=-1.0)
    )
    # 0.35 - 0.25 - 0.15 = -0.05 → strength 5 → NEUTRAL.
    assert b["bias"] == "NEUTRAL"
    assert b["strength"] == 5


def test_bias_zero_vwap_does_not_crash():
    # Divide-by-zero guard: missing VWAP contributes nothing, never raises.
    b = brain.compute_asset_bias(snap(price=100.0, vwap=0.0, change_1h=0.0))
    assert b["bias"] == "NEUTRAL"


def test_bias_reason_names_driving_signals_in_order():
    # VWAP (weight .35) should lead the reason ahead of momentum (weight .25).
    b = brain.compute_asset_bias(
        snap(price=103.0, vwap=100.0, change_1h=2.0, change_24h=0.0, cvd=0.0)
    )
    reason = b["reason"]
    assert reason.index("Above VWAP") < reason.index("1h momentum")


# ── T1: per-asset full-vote normalisation ────────────────────────────────────
def test_bias_paxg_tighter_denominators_lift_strength():
    # The SAME PAXG-like snapshot scores STRICTLY STRONGER with symbol="PAXGUSDT"
    # (tighter denominators) than with the default (BTC) scalars (T1).
    s = snap(price=100.4, vwap=100.0, change_1h=0.3, change_24h=0.8, cvd=5.0)
    default = brain.compute_asset_bias(s)
    paxg = brain.compute_asset_bias(s, symbol="PAXGUSDT")
    assert paxg["strength"] > default["strength"]


def test_bias_btc_symbol_matches_default():
    # BTCUSDT is NOT in the override map, so it must equal the no-arg default (T1).
    s = snap(price=100.4, vwap=100.0, change_1h=0.3, change_24h=0.8, cvd=5.0)
    default = brain.compute_asset_bias(s)
    btc = brain.compute_asset_bias(s, symbol="BTCUSDT")
    assert btc == default


# ── T2: per-asset CVD min-magnitude gate ─────────────────────────────────────
def test_bias_paxg_small_cvd_suppresses_order_flow():
    # PAXG floor is 1.0: abs(cvd)=0.4 < 1.0 → order-flow vote suppressed (T2).
    s = snap(price=100.4, vwap=100.0, change_1h=0.3, change_24h=0.8, cvd=0.4)
    paxg = brain.compute_asset_bias(s, symbol="PAXGUSDT")
    assert "order flow" not in paxg["reason"]
    # Default floor is 0, so the same snapshot DOES vote order flow.
    default = brain.compute_asset_bias(s)
    assert "order flow" in default["reason"]


def test_bias_btc_cvd_gate_unaffected():
    # BTCUSDT is not in the floor map (floor 0) → small CVD still votes (T2).
    s = snap(price=100.4, vwap=100.0, change_1h=0.3, change_24h=0.8, cvd=0.4)
    btc = brain.compute_asset_bias(s, symbol="BTCUSDT")
    assert "order flow" in btc["reason"]


# ── T5: per-asset (desk) volatility proxy ────────────────────────────────────
def test_desk_volatility_gold_counts_only_above_its_bar():
    assert brain._desk_volatility(10.0, 90.0) == 90.0   # gold clears the higher bar
    assert brain._desk_volatility(10.0, 82.0) == 10.0   # gold below its bar → ignored
    assert brain._desk_volatility(95.0, 90.0) == 95.0   # BTC already binding
    assert brain._desk_volatility(None, 90.0) == 90.0   # BTC missing, gold spikes
    assert brain._desk_volatility(10.0, None) == 10.0   # gold missing → BTC


def test_alerts_xau_atr_spike_warning_named():
    # A gold-only ATR spike (>= the XAU bar) emits a named XAU volatility warning (T5).
    now = datetime(2026, 6, 25, 18, 0, tzinfo=DHAKA)
    alerts = brain.build_active_alerts({
        "now": now, "session_name": "London Core", "session_quality": "YELLOW",
        "next_event_name": None, "next_event_minutes": None, "next_event_tier": None,
        "btc_snapshot": snap(atr_pct=10.0), "xau_snapshot": snap(atr_pct=92.0),
        "btc_bias": {"bias": "NEUTRAL", "strength": 5},
        "xau_bias": {"bias": "NEUTRAL", "strength": 5},
        "stance": "CAUTIOUS",
    })
    assert any("XAU" in a["msg"] and a["type"] == "WARNING" for a in alerts)


def test_assembly_xau_volatility_spike_throttles_desk():
    # Same clean GREEN window that is AGGRESSIVE without a spike, but a GOLD-ONLY ATR
    # spike (BTC calm) must now downgrade the desk to CAUTIOUS via the vol rule (T5).
    now = datetime(2026, 6, 25, 18, 0, tzinfo=DHAKA)
    state = brain.build_atlas_state(
        now,
        snap(price=103.0, vwap=100.0, change_1h=2.0, change_24h=6.0, cvd=12.0, atr_pct=10.0),
        snap(price=103.0, vwap=100.0, change_1h=2.0, change_24h=6.0, cvd=12.0, atr_pct=90.0),
    )
    assert state["stance"] == "CAUTIOUS"
    assert "ATR" in state["stance_reason"]


def test_assembly_xau_marginal_atr_below_gold_bar_does_not_throttle():
    # Gold at 82 is below the 85 XAU bar → ignored, so the clean window stays AGGRESSIVE
    # (proves the anti-noise guard; a naive max() would have triggered at 82 > 80).
    now = datetime(2026, 6, 25, 18, 0, tzinfo=DHAKA)
    state = brain.build_atlas_state(
        now,
        snap(price=103.0, vwap=100.0, change_1h=2.0, change_24h=6.0, cvd=12.0, atr_pct=10.0),
        snap(price=103.0, vwap=100.0, change_1h=2.0, change_24h=6.0, cvd=12.0, atr_pct=82.0),
    )
    assert state["stance"] == "AGGRESSIVE"


# ═════════════════════════════════════════════════════════════════════════════
# compute_news_risk_level
# ═════════════════════════════════════════════════════════════════════════════
@pytest.mark.parametrize(
    "minutes,expected",
    [
        (20, "CRITICAL"),
        (60, "HIGH"),
        (180, "MEDIUM"),
        (None, "LOW"),
        (9999, "LOW"),
    ],
)
def test_news_level_buckets(minutes, expected):
    assert brain.compute_news_risk_level(minutes, tier=1) == expected


@pytest.mark.parametrize(
    "minutes,expected",
    [
        (settings.STANDDOWN_MINUTES, "CRITICAL"),      # 30 → CRITICAL (<=)
        (settings.STANDDOWN_MINUTES + 1, "HIGH"),      # 31 → HIGH
        (settings.CAUTION_MINUTES, "HIGH"),            # 90 → HIGH (<=)
        (settings.CAUTION_MINUTES + 1, "MEDIUM"),      # 91 → MEDIUM
        (settings.NEWS_MEDIUM_MINUTES, "MEDIUM"),      # 240 → MEDIUM (<=)
        (settings.NEWS_MEDIUM_MINUTES + 1, "LOW"),     # 241 → LOW
    ],
)
def test_news_level_exact_boundaries(minutes, expected):
    assert brain.compute_news_risk_level(minutes, tier=1) == expected


def test_news_level_non_tier1_is_low():
    # Only Tier 1 is surfaced this session; a non-Tier-1 tier reads LOW defensively.
    assert brain.compute_news_risk_level(20, tier=2) == "LOW"
    assert brain.compute_news_risk_level(20, tier=None) == "LOW"


# ═════════════════════════════════════════════════════════════════════════════
# decide_stance — each rule in isolation AND priority proven
# ═════════════════════════════════════════════════════════════════════════════
def test_stance_rule1_news_imminent_beats_everything():
    # News 20m wins even on a GREEN session with a strong bias (rule 1 > rule 6).
    s = brain.decide_stance("GREEN", 90, 90, next_tier1_minutes=20,
                            atr_percentile=90.0, any_stale=False)
    assert s["stance"] == "STANDDOWN"
    assert "news" in s["stance_reason"].lower()


def test_stance_rule2_red_session_standdown():
    s = brain.decide_stance("RED", 90, 90, next_tier1_minutes=None,
                            atr_percentile=50.0, any_stale=False)
    assert s["stance"] == "STANDDOWN"
    assert "RED" in s["stance_reason"]


def test_stance_rule3_news_approaching_cautious():
    s = brain.decide_stance("GREEN", 80, 80, next_tier1_minutes=60,
                            atr_percentile=50.0, any_stale=False)
    assert s["stance"] == "CAUTIOUS"
    assert "news" in s["stance_reason"].lower()


def test_stance_rule4_atr_spike_cautious():
    s = brain.decide_stance("GREEN", 30, 30, next_tier1_minutes=None,
                            atr_percentile=85.0, any_stale=False)
    assert s["stance"] == "CAUTIOUS"
    assert "ATR" in s["stance_reason"] or "volatility" in s["stance_reason"].lower()


def test_stance_rule5_stale_blocks_aggressive():
    # Stale data on a GREEN window with a strong bias → CAUTIOUS, not AGGRESSIVE.
    s = brain.decide_stance("GREEN", 80, 80, next_tier1_minutes=None,
                            atr_percentile=50.0, any_stale=True)
    assert s["stance"] == "CAUTIOUS"
    assert "stale" in s["stance_reason"].lower()


def test_stance_rule6_aggressive_names_the_asset():
    s = brain.decide_stance("GREEN", 80, 40, next_tier1_minutes=None,
                            atr_percentile=50.0, any_stale=False)
    assert s["stance"] == "AGGRESSIVE"
    assert "BTC" in s["stance_reason"]
    assert "XAU" not in s["stance_reason"]  # XAU bias is weak — not named


def test_stance_rule6_both_strong_names_both():
    s = brain.decide_stance("GREEN", 80, 75, next_tier1_minutes=None,
                            atr_percentile=50.0, any_stale=False)
    assert s["stance"] == "AGGRESSIVE"
    assert "BTC" in s["stance_reason"] and "XAU" in s["stance_reason"]


def test_stance_rule6_xau_alone():
    s = brain.decide_stance("GREEN", 40, 72, next_tier1_minutes=None,
                            atr_percentile=50.0, any_stale=False)
    assert s["stance"] == "AGGRESSIVE"
    assert "XAU" in s["stance_reason"]
    assert "BTC" not in s["stance_reason"]


def test_stance_rule7_green_weak_bias_cautious():
    s = brain.decide_stance("GREEN", 30, 30, next_tier1_minutes=None,
                            atr_percentile=50.0, any_stale=False)
    assert s["stance"] == "CAUTIOUS"
    assert "no strong edge" in s["stance_reason"]


def test_stance_rule7_yellow_default_cautious():
    s = brain.decide_stance("YELLOW", 80, 80, next_tier1_minutes=None,
                            atr_percentile=50.0, any_stale=False)
    # Strong bias but a YELLOW (non-GREEN) session can never be AGGRESSIVE.
    assert s["stance"] == "CAUTIOUS"


def test_stance_strong_bias_boundary_not_aggressive():
    # BIAS_STRONG is a STRICT threshold: exactly 60 is NOT strong enough.
    s = brain.decide_stance("GREEN", settings.BIAS_STRONG, settings.BIAS_STRONG,
                            next_tier1_minutes=None, atr_percentile=50.0, any_stale=False)
    assert s["stance"] == "CAUTIOUS"


def test_stance_priority_red_before_caution_news():
    # A RED session standdown (rule 2) outranks an approaching-news CAUTIOUS (rule 3).
    s = brain.decide_stance("RED", 50, 50, next_tier1_minutes=60,
                            atr_percentile=50.0, any_stale=False)
    assert s["stance"] == "STANDDOWN"


# ═════════════════════════════════════════════════════════════════════════════
# build_active_alerts
# ═════════════════════════════════════════════════════════════════════════════
def _alert_parts(**over) -> dict:
    base = {
        "now": datetime(2026, 6, 25, 18, 0, tzinfo=DHAKA),
        "session_name": "London Core",
        "session_quality": "GREEN",
        "next_event_name": None,
        "next_event_minutes": None,
        "next_event_tier": None,
        "btc_snapshot": snap(atr_pct=50.0),
        "xau_snapshot": snap(atr_pct=50.0),
        "btc_bias": {"bias": "NEUTRAL", "strength": 10, "reason": "flat"},
        "xau_bias": {"bias": "NEUTRAL", "strength": 10, "reason": "flat"},
        "stance": "CAUTIOUS",
    }
    base.update(over)
    return base


def test_alerts_clean_window_emits_single_info():
    alerts = brain.build_active_alerts(_alert_parts())
    assert len(alerts) == 1
    assert alerts[0]["type"] == "INFO"
    assert alerts[0]["time"] == "18:00"


def test_alerts_tier1_warning_with_standdown_time():
    # CPI in 90m from 18:00 → standdown at 19:30 (event 19:30 - 30m... event=19:30).
    parts = _alert_parts(
        next_event_name="US CPI Inflation Data (Jun)",
        next_event_minutes=90,
        next_event_tier=1,
    )
    alerts = brain.build_active_alerts(parts)
    warn = [a for a in alerts if a["type"] == "WARNING"]
    assert warn, "expected a Tier 1 WARNING"
    msg = warn[0]["msg"]
    assert "US CPI" in msg
    assert "standdown at 19:00" in msg          # 18:00 + (90-30)m = 19:00
    # CPI → the §8 divergence note must be present.
    assert "divergence" in msg.lower()
    assert "BTC down" in msg and "XAU up" in msg


def test_alerts_non_inflation_tier1_has_no_divergence_note():
    parts = _alert_parts(
        next_event_name="US Non-Farm Payrolls (Jun)",
        next_event_minutes=60,
        next_event_tier=1,
    )
    alerts = brain.build_active_alerts(parts)
    warn = [a for a in alerts if a["type"] == "WARNING"][0]
    assert "divergence" not in warn["msg"].lower()


def test_alerts_atr_spike_warning():
    parts = _alert_parts(btc_snapshot=snap(atr_pct=85.0))
    alerts = brain.build_active_alerts(parts)
    assert any(a["type"] == "WARNING" and "ATR" in a["msg"] for a in alerts)


def test_alerts_stale_emits_danger_named():
    parts = _alert_parts(xau_snapshot=snap(atr_pct=50.0, is_stale=True))
    alerts = brain.build_active_alerts(parts)
    danger = [a for a in alerts if a["type"] == "DANGER"]
    assert danger and "PAXG" in danger[0]["msg"]


def test_alerts_aggressive_emits_success():
    parts = _alert_parts(
        stance="AGGRESSIVE",
        btc_bias={"bias": "BULLISH", "strength": 80, "reason": "x"},
        xau_bias={"bias": "BULLISH", "strength": 70, "reason": "y"},
    )
    alerts = brain.build_active_alerts(parts)
    success = [a for a in alerts if a["type"] == "SUCCESS"]
    assert success
    assert "bullish" in success[0]["msg"].lower()


def test_alerts_no_info_noise_when_warning_present():
    # When a real WARNING fires, the INFO "all clear" filler must NOT appear.
    parts = _alert_parts(btc_snapshot=snap(atr_pct=85.0))
    alerts = brain.build_active_alerts(parts)
    assert not any(a["type"] == "INFO" for a in alerts)


# ═════════════════════════════════════════════════════════════════════════════
# build_atlas_state — assembly (fixed now + synthetic snapshots)
# ═════════════════════════════════════════════════════════════════════════════
_REQUIRED_KEYS = {
    "session_name", "session_quality", "session_quality_reason",
    "news_risk_level", "next_event_name", "next_event_minutes", "next_event_tier",
    "standdown_active", "standdown_reason",
    "btc_bias", "btc_bias_strength", "btc_bias_reason",
    "xau_bias", "xau_bias_strength", "xau_bias_reason",
    "btc", "xau", "dxy", "us10y",
    "stance", "stance_reason",
    "active_alerts", "last_updated",
    # additive extensions (accuracy #7): spot-gold session + pre-suppression XAU read
    "xau_market", "xau_bias_raw", "btc_bias_components", "xau_bias_components",
}


def test_assembly_has_every_section5_key_correctly_typed():
    now = datetime(2026, 6, 25, 18, 0, tzinfo=DHAKA)  # Thu, London Core GREEN
    state = brain.build_atlas_state(
        now,
        btc_snapshot=snap(price=103.0, vwap=100.0, change_1h=2.0, change_24h=6.0, cvd=12.0),
        xau_snapshot=snap(price=100.5, vwap=100.0, change_1h=0.2, change_24h=0.5, cvd=2.0),
    )
    assert set(state) == _REQUIRED_KEYS

    assert state["session_quality"] in settings.SESSION_QUALITIES
    assert state["news_risk_level"] in {"LOW", "MEDIUM", "HIGH", "CRITICAL"}
    assert state["stance"] in {"AGGRESSIVE", "CAUTIOUS", "STANDDOWN"}
    assert state["btc_bias"] in {"BULLISH", "BEARISH", "NEUTRAL"}
    assert state["xau_bias"] in {"BULLISH", "BEARISH", "NEUTRAL"}
    assert isinstance(state["btc_bias_strength"], int)
    assert isinstance(state["xau_bias_strength"], int)
    assert isinstance(state["session_quality_reason"], str)
    assert isinstance(state["stance_reason"], str)
    assert state["btc"] is not None and isinstance(state["btc"], dict)
    assert state["xau"] is not None and isinstance(state["xau"], dict)
    assert isinstance(state["active_alerts"], list)
    for a in state["active_alerts"]:
        assert set(a) == {"type", "time", "msg"}
        assert a["type"] in {"WARNING", "INFO", "SUCCESS", "DANGER"}
    # last_updated is a Dhaka-aware ISO string (round-trips, carries +06:00 offset).
    parsed = datetime.fromisoformat(state["last_updated"])
    assert parsed.utcoffset() == timedelta(hours=6)


def test_assembly_passthrough_dxy_us10y():
    now = datetime(2026, 6, 25, 18, 0, tzinfo=DHAKA)
    state = brain.build_atlas_state(now, snap(), snap(), dxy=104.2, us10y=4.31)
    assert state["dxy"] == 104.2
    assert state["us10y"] == 4.31


def test_assembly_dxy_us10y_default_none():
    now = datetime(2026, 6, 25, 18, 0, tzinfo=DHAKA)
    state = brain.build_atlas_state(now, snap(), snap())
    assert state["dxy"] is None and state["us10y"] is None


def test_assembly_standdown_iff_stance_standdown_true_case():
    # 20 min before the 2026-07-14 18:30 CPI → news imminent → STANDDOWN.
    now = datetime(2026, 7, 14, 18, 10, tzinfo=DHAKA)
    state = brain.build_atlas_state(now, snap(), snap())
    assert state["stance"] == "STANDDOWN"
    assert state["standdown_active"] is True
    assert state["standdown_reason"] == state["stance_reason"]
    assert state["next_event_tier"] == 1
    assert state["news_risk_level"] == "CRITICAL"


def test_assembly_standdown_iff_stance_standdown_false_case():
    now = datetime(2026, 6, 25, 18, 0, tzinfo=DHAKA)
    state = brain.build_atlas_state(
        now,
        snap(price=103.0, vwap=100.0, change_1h=2.0, change_24h=6.0, cvd=12.0),
        snap(),
    )
    assert state["stance"] != "STANDDOWN"
    assert state["standdown_active"] is False
    assert state["standdown_reason"] is None


def test_assembly_aggressive_path_clean_green():
    # Thu 18:00 London Core, strong aligned bias, no near news → AGGRESSIVE + SUCCESS.
    now = datetime(2026, 6, 25, 18, 0, tzinfo=DHAKA)
    state = brain.build_atlas_state(
        now,
        snap(price=103.0, vwap=100.0, change_1h=2.0, change_24h=6.0, cvd=12.0),
        snap(price=103.0, vwap=100.0, change_1h=2.0, change_24h=6.0, cvd=12.0),
    )
    assert state["session_quality"] == "GREEN"
    assert state["stance"] == "AGGRESSIVE"
    assert any(a["type"] == "SUCCESS" for a in state["active_alerts"])


def test_assembly_none_safe_no_upcoming_tier1():
    # After the last hardcoded calendar event (2027 file ends 2027-12-22) → (None, None).
    now = datetime(2028, 1, 3, 12, 0, tzinfo=DHAKA)
    state = brain.build_atlas_state(now, snap(), snap())
    assert state["news_risk_level"] == "LOW"
    assert state["next_event_name"] is None
    assert state["next_event_minutes"] is None
    assert state["next_event_tier"] is None
    # No news → no news-driven standdown; a benign window resolves a coherent stance.
    assert state["stance"] in {"AGGRESSIVE", "CAUTIOUS", "STANDDOWN"}
    assert isinstance(state["active_alerts"], list)


def test_assembly_naive_now_is_treated_as_dhaka():
    # A naive datetime must be coerced to Dhaka, not crash (CLAUDE.md §2).
    state = brain.build_atlas_state(datetime(2026, 6, 25, 18, 0), snap(), snap())
    parsed = datetime.fromisoformat(state["last_updated"])
    assert parsed.utcoffset() == timedelta(hours=6)


# ── None-field robustness (fix #7/#8): present-but-None must not crash ────────
def test_compute_asset_bias_tolerates_none_fields():
    # A degraded/synthetic snapshot with explicit None fields must not crash — a bare
    # .get(key, default) only covers an ABSENT key, so a present None would reach the
    # arithmetic. All signals flat → NEUTRAL.
    s = {"price": None, "vwap": None, "change_1h": None, "change_24h": None,
         "cvd": None, "is_stale": True}
    assert brain.compute_asset_bias(s)["bias"] == "NEUTRAL"


def test_build_atlas_state_tolerates_none_atr_pct():
    # atr_pct=None must not crash build_active_alerts / assembly — the rebuild loop
    # depends on build_atlas_state never throwing (CLAUDE.md §11).
    now = datetime(2026, 6, 25, 18, 0, tzinfo=DHAKA)
    state = brain.build_atlas_state(now, snap(atr_pct=None), snap(atr_pct=None))
    assert isinstance(state["active_alerts"], list) and state["active_alerts"]
