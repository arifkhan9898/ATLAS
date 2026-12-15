"""ATLAS Module 5 (Session 3) — the synthesizer / brain.

This is the heart of the system (CLAUDE.md §5). It takes the current Dhaka-aware
time plus both price snapshots and produces ONE complete, valid ``AtlasState``
dict: the session slice + news risk + per-asset bias + the single overall stance
+ a contextual alert feed. The dashboard and every alert read from this object.

ATLAS never executes trades (CLAUDE.md §2) — this module produces *advice* only.

Two layers, mirroring the purity discipline of Sessions 1–2:

  LAYER A — pure, synchronous, network-free, clock-free functions. Each takes its
            inputs explicitly and is hammered in tests/test_brain.py:
              • compute_asset_bias      — one snapshot → directional lean
              • compute_news_risk_level — minutes/tier  → LOW…CRITICAL
              • decide_stance           — the §5 stance ladder (priority order)
              • build_active_alerts     — current conditions → alert feed

  LAYER B — build_atlas_state(): orchestration only. It calls the deterministic
            calendar + session modules and the Layer-A pure funcs with a fixed
            ``now`` and the passed-in snapshots, then assembles the §5 dict. It is
            still fully testable: feed it a fixed ``now`` and synthetic snapshots
            and it touches no network and no wall clock.

brain.py imports only from config + the calendar/session engine (CLAUDE.md §11):
it never opens a socket itself — the live PriceCollector is wired in by the demo
(and, later, main.py).
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, tzinfo

import pytz

from src.collectors.calendar import get_next_tier1_event
from config.settings import (
    ATR_SPIKE_PERCENTILE,
    ATR_SPIKE_PERCENTILE_XAU,
    BIAS_FULL_PCT_BY_SYMBOL,
    BIAS_NEUTRAL_BAND,
    BIAS_STRONG,
    BIAS_MOMENTUM_FULL_PCT,
    BIAS_TREND_FULL_PCT,
    BIAS_VWAP_FULL_PCT,
    BIAS_WEIGHT_CVD,
    BIAS_WEIGHT_MOMENTUM,
    BIAS_WEIGHT_TREND,
    BIAS_WEIGHT_VWAP,
    BTC_SYMBOL,
    CAUTION_MINUTES,
    CVD_MIN_MAGNITUDE_BY_SYMBOL,
    DERIV_CROWDED_FACTOR,
    DXY_CONFLICT_FACTOR,
    PAXG_DEPEG_FACTOR,
    DHAKA_TZ,
    FLOW_DIVERGENCE_FACTOR,
    HTF_COUNTER_TREND_FACTOR,
    NEWS_MEDIUM_MINUTES,
    STANDDOWN_MINUTES,
    XAU_SYMBOL,
)
from src.engine.session import get_session_state, spot_gold_status

logger = logging.getLogger(__name__)

# Magnitude below which a normalised signal is treated as "flat" and left out of
# the human-readable bias reason (it still counts in the weighted score). 0.05 =
# 5% of a full ±1 vote, i.e. ~0.05% from VWAP / 0.05% 1h move — genuinely flat.
_SIGNAL_FLAT_EPS = 0.05

# Bias label used as the "no lean" mid-state (kept in lockstep with §5 values).
_NEUTRAL = "NEUTRAL"
_BULLISH = "BULLISH"
_BEARISH = "BEARISH"

# Inflation prints whose hot read drives the CRITICAL §8 divergence (BTC↓ / XAU↑).
_DIVERGENCE_KEYWORDS = ("cpi", "pce")


# ═════════════════════════════════════════════════════════════════════════════
# Time helpers (Dhaka-aware throughout — CLAUDE.md §2)
# ═════════════════════════════════════════════════════════════════════════════
def _dhaka_tz() -> tzinfo:
    """Return the Asia/Dhaka tzinfo (pytz is bundled — Windows-safe)."""
    return pytz.timezone(DHAKA_TZ)


def _ensure_aware_dhaka(now: datetime) -> datetime:
    """Coerce ``now`` to an aware datetime in Dhaka time.

    Naive → assumed already Dhaka-local; aware → converted to Dhaka. Mirrors the
    convention in events_2026.py / session.py so all modules agree (CLAUDE.md §2).
    """
    tz = _dhaka_tz()
    if now.tzinfo is None:
        return tz.localize(now)
    return now.astimezone(tz)


def _clamp(value: float, lo: float = -1.0, hi: float = 1.0) -> float:
    """Clamp ``value`` into [lo, hi]."""
    return max(lo, min(hi, value))


def _sign(value: float) -> int:
    """Sign of ``value`` as -1 / 0 / +1 (no float fuzz; exact-zero → 0)."""
    return (value > 0) - (value < 0)


def _num(d: dict, key: str, default: float = 0.0) -> float:
    """``dict.get`` that coalesces a present-but-None value to ``default``.

    A snapshot field can arrive as an explicit None on a degraded / synthetic input;
    a bare .get(key, default) only substitutes the default for an ABSENT key, so a
    present None would flow into the arithmetic and crash (None > int, None - float,
    f"{None:.0f}"). This keeps the pure layer §11-graceful on any snapshot shape.
    """
    v = d.get(key, default)
    return default if v is None else v


def _fmt_countdown(minutes: int) -> str:
    """Human countdown: 102 → '1h 42m', 42 → '42m', 0 → '0m'."""
    minutes = max(0, minutes)
    hours, mins = divmod(minutes, 60)
    return f"{hours}h {mins}m" if hours else f"{mins}m"


def _desk_volatility(
    btc_atr_pct: float | None, xau_atr_pct: float | None
) -> float | None:
    """Desk-wide ATR percentile that feeds the session/stance volatility rules (T5).

    BTC is the primary driver (it owns ATR_SPIKE_PERCENTILE); gold counts only once it
    clears the higher ATR_SPIKE_PERCENTILE_XAU bar, since PAXG's thin tape can spike a
    percentile off a single illiquid bar. Returns whichever is the binding (max) value,
    or None when neither is available. Pure.
    """
    vol = btc_atr_pct
    if (
        xau_atr_pct is not None
        and xau_atr_pct >= ATR_SPIKE_PERCENTILE_XAU
        and (vol is None or xau_atr_pct > vol)
    ):
        vol = xau_atr_pct
    return vol


# ═════════════════════════════════════════════════════════════════════════════
# LAYER A — pure functions
# ═════════════════════════════════════════════════════════════════════════════
def compute_asset_bias(snapshot: dict, symbol: str | None = None) -> dict:
    """Turn one price snapshot into a directional lean (CLAUDE.md §5).

    Blends four weighted signals into a net score in [-1, +1]:
      1. VWAP position — (price-vwap)/vwap as a %, normalised by BIAS_VWAP_FULL_PCT
         and clamped to [-1, +1]. Above VWAP = bullish.
      2. 1h momentum   — change_1h normalised by BIAS_MOMENTUM_FULL_PCT, clamped.
      3. 24h trend     — change_24h normalised by BIAS_TREND_FULL_PCT, clamped.
      4. Order flow    — with the snapshot's ``flow`` block (accuracy #5): sign of the
         1h taker imbalance × its percentile in the asset's own history, in [-1, +1]
         (scale-free, so BTC and thin PAXG compare directly). Without it (cold
         history / synthetic snapshot): the legacy SIGN of cvd, a {-1, 0, +1} vote.
    Then two context modifiers (never inflating): a lean against a clear 1h/4h trend
    keeps HTF_COUNTER_TREND_FACTOR of its strength (#3), and one opposed by a price/CVD
    divergence keeps FLOW_DIVERGENCE_FACTOR (#5).

    Because the four weights total 1.0 and each signal is clamped to [-1, +1], the
    weighted sum is already in [-1, +1]. strength = round(|score| * 100).
      strength < BIAS_NEUTRAL_BAND → "NEUTRAL"; else score>0 → "BULLISH", <0 → "BEARISH".

    Returns ``{"bias", "strength", "reason"}``. ``reason`` names the 2–3 signals
    actually driving the lean, in plain English; if the snapshot is stale it ends
    with the "(last known — data stale)" note so a frozen read is never trusted.
    """
    price = _num(snapshot, "price")
    vwap = _num(snapshot, "vwap")
    change_1h = _num(snapshot, "change_1h")
    change_24h = _num(snapshot, "change_24h")
    cvd = _num(snapshot, "cvd")
    is_stale = bool(snapshot.get("is_stale", False))

    # Per-asset full-vote denominators (absent symbol → the BTC scalars in settings).
    _ov = BIAS_FULL_PCT_BY_SYMBOL.get(symbol, {}) if symbol else {}
    vwap_full = _ov.get("vwap", BIAS_VWAP_FULL_PCT)
    mom_full = _ov.get("momentum", BIAS_MOMENTUM_FULL_PCT)
    trend_full = _ov.get("trend", BIAS_TREND_FULL_PCT)

    # Signal 1 — VWAP position (guard divide-by-zero → neutral on missing VWAP).
    if vwap:
        vwap_pct = (price - vwap) / vwap * 100.0
        vwap_sig = _clamp(vwap_pct / vwap_full)
    else:
        vwap_sig = 0.0
    # Signal 2 — 1h momentum (change_1h is already a percent).
    mom_sig = _clamp(change_1h / mom_full)
    # Signal 3 — 24h trend.
    trend_sig = _clamp(change_24h / trend_full)
    # Signal 4 — order flow: SIGN of CVD only in v1, with a per-asset magnitude floor
    # (thin PAXG flow below the floor casts no vote rather than a full ±1 — T2).
    _cvd_floor = CVD_MIN_MAGNITUDE_BY_SYMBOL.get(symbol, 0.0) if symbol else 0.0
    flow_sig = _sign(cvd) if abs(cvd) >= _cvd_floor else 0
    # Accuracy #5: with the snapshot's flow block, the vote carries MAGNITUDE — sign of
    # the 1h imbalance × its percentile in the asset's own history (self-calibrating,
    # so thin PAXG needs no special floor). Absent (cold history) → the sign rule above.
    flow = snapshot.get("flow") or None
    if flow and isinstance(flow.get("signal"), (int, float)):
        flow_sig = _clamp(float(flow["signal"]))

    score = (
        BIAS_WEIGHT_VWAP * vwap_sig
        + BIAS_WEIGHT_MOMENTUM * mom_sig
        + BIAS_WEIGHT_TREND * trend_sig
        + BIAS_WEIGHT_CVD * flow_sig
    )
    strength = round(abs(score) * 100)
    base_strength = strength          # accuracy #2: for the calibration multiplier

    if strength < BIAS_NEUTRAL_BAND:
        bias = _NEUTRAL
    elif score > 0:
        bias = _BULLISH
    else:
        bias = _BEARISH

    # Accuracy #3 — higher-timeframe context. A 5m lean AGAINST a clear 1h/4h trend
    # keeps only HTF_COUNTER_TREND_FACTOR of its strength (and can fall to NEUTRAL);
    # agreement is named but not rewarded. Absent htf (no 1h bars yet) → unchanged.
    extras: list[str] = []
    htf = snapshot.get("htf") or None
    if htf and htf.get("label") in ("UP", "DOWN"):
        trend_word = "uptrend" if htf["label"] == "UP" else "downtrend"
        with_trend = (htf["label"] == "UP") == (score > 0)
        if bias != _NEUTRAL and not with_trend:
            strength = round(strength * HTF_COUNTER_TREND_FACTOR)
            if strength < BIAS_NEUTRAL_BAND:
                bias = _NEUTRAL
            extras.append(f"against the 1h/4h {trend_word}")
        elif bias != _NEUTRAL:
            extras.append(f"with the 1h/4h {trend_word}")
    # Accuracy #5 — a price/CVD divergence AGAINST the lean (e.g. new highs on fading
    # buying) keeps FLOW_DIVERGENCE_FACTOR of the strength; agreement is named only.
    divergence = (flow or {}).get("divergence")
    if divergence in ("BULLISH", "BEARISH") and bias != _NEUTRAL:
        opposed = (divergence == "BULLISH") != (score > 0)
        if opposed:
            strength = round(strength * FLOW_DIVERGENCE_FACTOR)
            if strength < BIAS_NEUTRAL_BAND:
                bias = _NEUTRAL
        extras.append(f"{divergence.lower()} CVD divergence")
    # Accuracy #4 — crowded derivatives positioning (BTC). A lean IN the crowded
    # direction (crowded longs + BULLISH) keeps DERIV_CROWDED_FACTOR — crowded trades
    # unwind against themselves; a lean against the crowd is named ("squeeze fuel").
    deriv = snapshot.get("derivatives") or {}
    crowd = deriv.get("crowding")
    if crowd in ("LONGS", "SHORTS") and bias != _NEUTRAL:
        detail = ", ".join(deriv.get("reasons") or [])
        detail = f" ({detail})" if detail else ""
        if (crowd == "LONGS") == (score > 0):
            strength = round(strength * DERIV_CROWDED_FACTOR)
            if strength < BIAS_NEUTRAL_BAND:
                bias = _NEUTRAL
            extras.append(f"crowded {crowd.lower()}{detail}")
        else:
            extras.append(f"crowded {crowd.lower()} = squeeze fuel{detail}")
    # Accuracy #6 — the dollar (gold snapshot only carries dxy_trend). Gold usually
    # moves against the DXY: a gold lean in the SAME direction as a clear DXY move is
    # fighting the dollar → DXY_CONFLICT_FACTOR; a lean the dollar confirms is named.
    dxy = snapshot.get("dxy_trend") or {}
    if dxy.get("label") in ("UP", "DOWN") and bias != _NEUTRAL:
        arrow = "↑" if dxy["label"] == "UP" else "↓"
        move = f"DXY {arrow}{abs(dxy.get('change_pct') or 0):.2f}%"
        if (dxy["label"] == "UP") == (score > 0):
            strength = round(strength * DXY_CONFLICT_FACTOR)
            if strength < BIAS_NEUTRAL_BAND:
                bias = _NEUTRAL
            extras.append(f"fighting the dollar ({move})")
        else:
            extras.append(f"dollar confirms ({move})")
    # Accuracy #8 — PAXG off its peg to gold futures: a PAXG move is not a gold move,
    # so any gold lean keeps only PAXG_DEPEG_FACTOR of its strength.
    peg = snapshot.get("peg") or {}
    if peg.get("status") == "DEPEG" and bias != _NEUTRAL:
        strength = round(strength * PAXG_DEPEG_FACTOR)
        if strength < BIAS_NEUTRAL_BAND:
            bias = _NEUTRAL
        extras.insert(0, f"PAXG off its gold peg ({peg.get('deviation_pct', 0):+.2f}% vs baseline)")
    levels = snapshot.get("levels") or {}
    if levels.get("context"):
        extras.append(levels["context"][0])

    reason = _bias_reason(
        vwap_sig, mom_sig, trend_sig, flow_sig,
        change_1h, change_24h,
        is_neutral=(bias == _NEUTRAL),
        is_stale=is_stale,
        extras=extras,
    )
    # Accuracy #2 — the raw inputs, so the walk-forward calibrator can re-score past
    # calls under other weights / bands. ``multiplier`` = the product of the context
    # modifiers applied above (HTF, divergence, crowding, DXY, peg); 1.0 = none.
    components = {
        "vwap": round(vwap_sig, 4),
        "momentum": round(mom_sig, 4),
        "trend": round(trend_sig, 4),
        "flow": round(float(flow_sig), 4),
        "multiplier": round(strength / base_strength, 4) if base_strength else 1.0,
    }
    return {"bias": bias, "strength": strength, "reason": reason, "components": components}


def _bias_reason(
    vwap_sig: float,
    mom_sig: float,
    trend_sig: float,
    flow_sig: float,
    change_1h: float,
    change_24h: float,
    is_neutral: bool,
    is_stale: bool,
    extras: list[str] | None = None,
) -> str:
    """Plain-English reason naming the 2–3 signals that drive the bias.

    Each signal contributes a fragment only when it is non-flat; fragments are
    ranked by their absolute weighted contribution (so the dominant driver leads)
    and the top three are joined. NEUTRAL appends "— no clear lean"; a stale
    snapshot appends the stale note LAST (so reason.endswith() detects it).
    """
    fragments: list[tuple[float, str]] = []  # (abs weighted contribution, text)

    if abs(vwap_sig) >= _SIGNAL_FLAT_EPS:
        fragments.append(
            (BIAS_WEIGHT_VWAP * abs(vwap_sig),
             "Above VWAP" if vwap_sig > 0 else "Below VWAP")
        )
    if abs(mom_sig) >= _SIGNAL_FLAT_EPS:
        fragments.append(
            (BIAS_WEIGHT_MOMENTUM * abs(mom_sig), f"{change_1h:+.1f}% 1h momentum")
        )
    if abs(trend_sig) >= _SIGNAL_FLAT_EPS:
        fragments.append(
            (BIAS_WEIGHT_TREND * abs(trend_sig), f"{change_24h:+.1f}% 24h trend")
        )
    if abs(flow_sig) >= _SIGNAL_FLAT_EPS:
        fragments.append(
            (BIAS_WEIGHT_CVD * abs(flow_sig),
             "positive order flow" if flow_sig > 0 else "negative order flow")
        )

    fragments.sort(key=lambda f: f[0], reverse=True)
    parts = [text for _contrib, text in fragments[:3]]

    reason = ", ".join(parts) if parts else "flat across signals"
    if extras:                       # accuracy #3: HTF trend + key-level context
        reason += " · " + ", ".join(extras)
    if is_neutral:
        reason += " — no clear lean"
    if is_stale:
        reason += " (last known — data stale)"
    return reason


def compute_news_risk_level(minutes: int | None, tier: int | None) -> str:
    """Map proximity to the next Tier 1 event onto a risk level (CLAUDE.md §5).

    Returns "LOW" | "MEDIUM" | "HIGH" | "CRITICAL".
      minutes <= STANDDOWN_MINUTES (30)     → "CRITICAL"
      minutes <= CAUTION_MINUTES (90)       → "HIGH"
      minutes <= NEWS_MEDIUM_MINUTES (240)  → "MEDIUM"
      else / minutes None / not Tier 1      → "LOW"

    NOTE: only Tier 1 events are surfaced this session (get_next_tier1_event);
    multi-tier awareness (Tier 2/3 scaling the level) arrives in Session 5. A
    non-Tier-1 ``tier`` is therefore treated as LOW here, defensively.
    """
    if minutes is None or tier != 1:
        return "LOW"
    if minutes <= STANDDOWN_MINUTES:
        return "CRITICAL"
    if minutes <= CAUTION_MINUTES:
        return "HIGH"
    if minutes <= NEWS_MEDIUM_MINUTES:
        return "MEDIUM"
    return "LOW"


def decide_stance(
    session_quality: str,
    btc_bias_strength: int,
    xau_bias_strength: int,
    next_tier1_minutes: int | None,
    atr_percentile: float | None,
    any_stale: bool,
) -> dict:
    """Resolve the single overall stance (CLAUDE.md §5 logic, EXACT priority).

    First match wins; the reason names the BINDING rule that fired:
      1. Tier 1 <= STANDDOWN_MINUTES                  → STANDDOWN (news imminent)
      2. session_quality == "RED"                     → STANDDOWN (dead/forced-red)
      3. Tier 1 <= CAUTION_MINUTES                    → CAUTIOUS  (news approaching)
      4. atr_percentile > ATR_SPIKE_PERCENTILE        → CAUTIOUS  (volatility spike)
      5. any_stale                                    → CAUTIOUS  (can't confirm bias;
                                                         blocks AGGRESSIVE, never
                                                         escalates to STANDDOWN alone)
      6. GREEN and max(strength) > BIAS_STRONG        → AGGRESSIVE (names the asset)
      7. else                                         → CAUTIOUS

    Returns ``{"stance", "stance_reason"}``.
    """
    # 1 — news imminent (hard standdown).
    if next_tier1_minutes is not None and next_tier1_minutes <= STANDDOWN_MINUTES:
        return {
            "stance": "STANDDOWN",
            "stance_reason": (
                f"Tier 1 news in {_fmt_countdown(next_tier1_minutes)} "
                f"(<= {STANDDOWN_MINUTES}m) — stand down, do not trade into it"
            ),
        }

    # 2 — dead / forced-RED window.
    if session_quality == "RED":
        return {
            "stance": "STANDDOWN",
            "stance_reason": "Session quality RED — dead/illiquid window, stand aside",
        }

    # 3 — news approaching (reduce size).
    if next_tier1_minutes is not None and next_tier1_minutes <= CAUTION_MINUTES:
        return {
            "stance": "CAUTIOUS",
            "stance_reason": (
                f"Tier 1 news in {_fmt_countdown(next_tier1_minutes)} "
                f"(<= {CAUTION_MINUTES}m) — reduce size, prepare to flatten"
            ),
        }

    # 4 — volatility spike.
    if atr_percentile is not None and atr_percentile > ATR_SPIKE_PERCENTILE:
        return {
            "stance": "CAUTIOUS",
            "stance_reason": (
                f"ATR {atr_percentile:g}th pct (> {ATR_SPIKE_PERCENTILE}) "
                "— volatility spike, trade cautiously"
            ),
        }

    # 5 — stale data: can't confirm bias, so block AGGRESSIVE. Never a standalone
    #     standdown (a quiet feed is not a market emergency) — CLAUDE.md §11.
    if any_stale:
        return {
            "stance": "CAUTIOUS",
            "stance_reason": "Price data stale — can't confirm bias, trade cautiously",
        }

    # 6 — clean GREEN window with a strong, actionable bias on at least one asset.
    if session_quality == "GREEN" and max(btc_bias_strength, xau_bias_strength) > BIAS_STRONG:
        strong = []
        if btc_bias_strength > BIAS_STRONG:
            strong.append(("BTC", btc_bias_strength))
        if xau_bias_strength > BIAS_STRONG:
            strong.append(("XAU", xau_bias_strength))
        if len(strong) == 2:
            label = f"BTC & XAU biases strong ({btc_bias_strength}/{xau_bias_strength})"
        else:
            name, strength = strong[0]
            label = f"{name} bias strong ({strength})"
        return {
            "stance": "AGGRESSIVE",
            "stance_reason": f"{label} — GREEN session, conditions favorable",
        }

    # 7 — default: tradeable but no strong edge.
    if session_quality == "GREEN":
        reason = (
            f"GREEN session but bias only {max(btc_bias_strength, xau_bias_strength)} "
            f"(<= {BIAS_STRONG}) — no strong edge, trade cautiously"
        )
    else:
        reason = "Moderate session, no strong edge — trade cautiously"
    return {"stance": "CAUTIOUS", "stance_reason": reason}


def build_active_alerts(state_parts: dict) -> list[dict]:
    """Derive the dashboard "ACTIVE ALERTS" feed from current conditions.

    Each alert is ``{"type", "time", "msg"}`` where type ∈
    {"WARNING", "INFO", "SUCCESS", "DANGER"} and ``time`` is the Dhaka HH:MM at
    which the alert is raised (i.e. ``now``). Actual Telegram/Discord delivery is
    Sessions 4/6 — here we only build the contextual feed.

    Expected ``state_parts`` keys (all supplied by build_atlas_state):
        now              — Dhaka-aware datetime (the evaluation moment)
        session_name     — str
        session_quality  — str
        next_event_name  — str | None
        next_event_minutes — int | None
        next_event_tier  — int | None
        btc_snapshot / xau_snapshot — the raw §5 price dicts
        btc_bias / xau_bias — the compute_asset_bias() dicts
        stance           — the decided stance string

    Only alerts that are TRUE RIGHT NOW are emitted (no noise). Ordering reflects
    urgency: DANGER → WARNING → SUCCESS → INFO.
    """
    now = _ensure_aware_dhaka(state_parts["now"])
    now_hhmm = now.strftime("%H:%M")

    btc_snap = state_parts["btc_snapshot"]
    xau_snap = state_parts["xau_snapshot"]
    btc_atr = _num(btc_snap, "atr_pct")

    name = state_parts.get("next_event_name")
    minutes = state_parts.get("next_event_minutes")
    tier = state_parts.get("next_event_tier")

    danger: list[dict] = []
    warning: list[dict] = []
    success: list[dict] = []

    # ── DANGER: stale price data (bias unreliable) — name the offending asset(s). ──
    for label, snap in (("BTC", btc_snap), ("PAXG", xau_snap)):
        if snap.get("is_stale"):
            danger.append({
                "type": "DANGER",
                "time": now_hhmm,
                "msg": f"{label} price data stale — bias unreliable, stand aside on it",
            })

    # ── WARNING: Tier 1 event approaching (within the caution window). ──
    if tier == 1 and minutes is not None and minutes <= CAUTION_MINUTES:
        standdown_dt = now + timedelta(minutes=max(0, minutes - STANDDOWN_MINUTES))
        msg = (
            f"{name} in {_fmt_countdown(minutes)} — flatten before "
            f"standdown at {standdown_dt:%H:%M}"
        )
        # §8 CRITICAL divergence note for inflation prints (CPI/PCE).
        lname = (name or "").lower()
        if any(kw in lname for kw in _DIVERGENCE_KEYWORDS):
            msg += " — hot print → BTC down / XAU up, watch the divergence"
        warning.append({"type": "WARNING", "time": now_hhmm, "msg": msg})

    # ── WARNING: ATR (volatility) spike on the dominant market (BTC). ──
    if btc_atr > ATR_SPIKE_PERCENTILE:
        warning.append({
            "type": "WARNING",
            "time": now_hhmm,
            "msg": f"BTC ATR {btc_atr:.0f}th pct — volatility elevated, widen stops / reduce size",
        })

    # ── WARNING: gold-only volatility spike (clears the higher XAU bar) — T5. ──
    xau_atr = _num(xau_snap, "atr_pct")
    if xau_atr > ATR_SPIKE_PERCENTILE_XAU:
        warning.append({
            "type": "WARNING",
            "time": now_hhmm,
            "msg": f"XAU/PAXG ATR {xau_atr:.0f}th pct — gold volatility elevated, widen stops / reduce size",
        })

    # ── SUCCESS: clean GREEN window we're actually cleared to push (stance AGGRESSIVE). ──
    if state_parts.get("stance") == "AGGRESSIVE":
        btc_bias = state_parts["btc_bias"]
        xau_bias = state_parts["xau_bias"]
        if (
            btc_bias["bias"] == xau_bias["bias"]
            and btc_bias["bias"] != _NEUTRAL
        ):
            detail = f"BTC + XAU both {btc_bias['bias'].lower()}"
        else:
            lead = btc_bias if btc_bias["strength"] >= xau_bias["strength"] else xau_bias
            asset = "BTC" if lead is btc_bias else "XAU"
            detail = f"{asset} {lead['bias'].lower()} ({lead['strength']})"
        success.append({
            "type": "SUCCESS",
            "time": now_hhmm,
            "msg": f"{state_parts['session_name']} GREEN, {detail} — conditions favorable",
        })

    alerts = danger + warning + success

    # ── INFO fallback: nothing notable — confirm a clean, tradeable structure. ──
    # Emitted ONLY when no DANGER/WARNING/SUCCESS fired, so the feed is never empty
    # yet never noisy.
    if not alerts:
        alerts.append({
            "type": "INFO",
            "time": now_hhmm,
            "msg": f"BTC ATR {btc_atr:.0f}th pct — clean price structure, no headwinds",
        })

    return alerts


# ═════════════════════════════════════════════════════════════════════════════
# LAYER B — orchestration
# ═════════════════════════════════════════════════════════════════════════════
def suppress_bias_for_closed_market(bias: dict, gold_market: dict) -> dict:
    """Spot gold is shut → publish XAU as NEUTRAL / 0 with an honest reason. Pure."""
    reopen = gold_market.get("reopens_at")
    when = f"; reopens {reopen:%a %H:%M} Dhaka" if reopen else ""
    return {
        "bias": "NEUTRAL",
        "strength": 0,
        "reason": (
            f"Spot gold closed ({gold_market.get('reason')}) — PAXG drift has no gold "
            f"anchor, bias suppressed (raw read: {bias['bias']} {bias['strength']}){when}"
        ),
    }


def gold_closed_alert(gold_market: dict, now: datetime) -> dict:
    """INFO alert naming the closure and when spot gold reopens. Pure."""
    reopen = gold_market.get("reopens_at")
    when = f" until {reopen:%a %H:%M} Dhaka" if reopen else ""
    return {
        "type": "INFO",
        "time": f"{now:%H:%M}",
        "msg": (f"Spot gold closed ({gold_market.get('reason')}){when} — XAU signals "
                "suppressed; PAXG moves now are thin-book drift, not gold"),
    }


def build_atlas_state(
    now: datetime,
    btc_snapshot: dict,
    xau_snapshot: dict,
    dxy: float | None = None,
    us10y: float | None = None,
) -> dict:
    """Assemble the full §5 ``AtlasState`` from the current time + both snapshots.

    Deterministic given its inputs: it calls only the calendar (get_next_tier1_event)
    + session engine + the Layer-A pure funcs, so a fixed ``now`` and synthetic
    snapshots make it fully unit-testable without any network or wall clock.

    Args:
        now: Evaluation moment (naive → Dhaka-local; aware → converted to Dhaka).
        btc_snapshot / xau_snapshot: §5 price dicts from PriceCollector.snapshot().
        dxy / us10y: optional enrichment (CLAUDE.md §6) — None passes through.

    Returns the canonical §5 AtlasState dict (schema kept stable).
    """
    dhaka_now = _ensure_aware_dhaka(now)

    # 1 — next Tier 1 event + minutes until (None-safe: (None, None) when none left).
    event, minutes = get_next_tier1_event(dhaka_now)

    # 2 — session slice. Desk volatility proxy (T5): BTC drives it, and gold counts
    #     once it clears the higher ATR_SPIKE_PERCENTILE_XAU bar — so a gold-only
    #     volatility event can now downgrade the session, not just a BTC one.
    btc_atr_pct = btc_snapshot.get("atr_pct")
    xau_atr_pct = xau_snapshot.get("atr_pct")
    vol_proxy = _desk_volatility(btc_atr_pct, xau_atr_pct)
    sess = get_session_state(
        dhaka_now,
        next_tier1_minutes=minutes,
        atr_percentile=vol_proxy,
    )

    # 3 — per-asset bias (symbol selects the per-asset normalisation — T1/T2).
    btc_bias = compute_asset_bias(btc_snapshot, symbol=BTC_SYMBOL)
    xau_bias = compute_asset_bias(xau_snapshot, symbol=XAU_SYMBOL)

    # 3b — accuracy #7: PAXG trades 24/7 but spot gold does not. While spot is shut
    #      (weekend / holiday / daily break) a PAXG move is thin-book drift with no
    #      gold anchor → the published XAU bias is suppressed to NEUTRAL (so it can
    #      never drive a stance). The raw read is kept for outcome tracking.
    gold_market = spot_gold_status(dhaka_now)
    xau_bias_raw = {"bias": xau_bias["bias"], "strength": xau_bias["strength"]}
    xau_components = xau_bias.get("components")   # raw read's inputs (accuracy #2)
    if not gold_market["open"]:
        xau_bias = suppress_bias_for_closed_market(xau_bias, gold_market)

    # 4 — news risk level (Tier 1 only this session — see compute_news_risk_level).
    event_tier = event["tier"] if event else None
    news_level = compute_news_risk_level(minutes, event_tier)

    # 5 — single overall stance.
    any_stale = bool(btc_snapshot.get("is_stale")) or bool(xau_snapshot.get("is_stale"))
    stance = decide_stance(
        session_quality=sess["session_quality"],
        btc_bias_strength=btc_bias["strength"],
        xau_bias_strength=xau_bias["strength"],
        next_tier1_minutes=minutes,
        atr_percentile=vol_proxy,
        any_stale=any_stale,
    )

    # 6 — contextual alert feed.
    next_event_name = event["name"] if event else None
    alerts = build_active_alerts({
        "now": dhaka_now,
        "session_name": sess["session_name"],
        "session_quality": sess["session_quality"],
        "next_event_name": next_event_name,
        "next_event_minutes": minutes,
        "next_event_tier": event_tier,
        "btc_snapshot": btc_snapshot,
        "xau_snapshot": xau_snapshot,
        "btc_bias": btc_bias,
        "xau_bias": xau_bias,
        "stance": stance["stance"],
    })

    if not gold_market["open"]:
        alerts.append(gold_closed_alert(gold_market, dhaka_now))

    standdown_active = stance["stance"] == "STANDDOWN"

    # WARNING-level log when the desk is told to stand down or alerts fired (§11).
    if standdown_active:
        logger.warning("STANDDOWN — %s", stance["stance_reason"])
    elif any(a["type"] in ("WARNING", "DANGER") for a in alerts):
        logger.warning("Stance %s with %d active alert(s)", stance["stance"], len(alerts))
    else:
        logger.info("Stance %s — %s", stance["stance"], stance["stance_reason"])

    # 7 — assemble the canonical §5 AtlasState.
    return {
        # ── Session ──
        "session_name": sess["session_name"],
        "session_quality": sess["session_quality"],
        "session_quality_reason": sess["session_quality_reason"],

        # ── News Risk ──
        "news_risk_level": news_level,
        "next_event_name": next_event_name,
        "next_event_minutes": minutes,
        "next_event_tier": event_tier,
        "standdown_active": standdown_active,
        "standdown_reason": stance["stance_reason"] if standdown_active else None,

        # ── Asset Bias ──
        "btc_bias": btc_bias["bias"],
        "btc_bias_strength": btc_bias["strength"],
        "btc_bias_reason": btc_bias["reason"],
        "xau_bias": xau_bias["bias"],
        "xau_bias_strength": xau_bias["strength"],
        "xau_bias_reason": xau_bias["reason"],
        # EXTENSIONS (accuracy #7): spot-gold session + the pre-suppression XAU read.
        "xau_market": {
            "open": gold_market["open"],
            "reason": gold_market["reason"],
            "reopens_at": (gold_market["reopens_at"].isoformat()
                           if gold_market["reopens_at"] else None),
        },
        "xau_bias_raw": xau_bias_raw,
        # EXTENSIONS (accuracy #2): per-asset signal inputs for the calibrator.
        "btc_bias_components": btc_bias.get("components"),
        "xau_bias_components": xau_components,

        # ── Live prices (dashboard reads these raw snapshots directly) ──
        "btc": btc_snapshot,
        "xau": xau_snapshot,
        "dxy": dxy,        # optional enrichment (CLAUDE.md §6) — None allowed
        "us10y": us10y,    # optional enrichment (CLAUDE.md §6) — None allowed

        # ── Overall Stance ──
        "stance": stance["stance"],
        "stance_reason": stance["stance_reason"],

        # ── Alerts ──
        "active_alerts": alerts,

        "last_updated": dhaka_now.isoformat(),
    }


# ═════════════════════════════════════════════════════════════════════════════
# Manual integration demo:  python -m src.engine.brain
# ═════════════════════════════════════════════════════════════════════════════
async def _demo() -> None:  # pragma: no cover — live network demo, not unit-tested
    """Run the WHOLE stack end-to-end once: real prices → real AtlasState.

    Starts the Session 2 PriceCollector, lets it seed + connect (~20s), then calls
    build_atlas_state() with LIVE snapshots and the current Dhaka time and
    pretty-prints the full §5 object. This is the first time every module runs
    together — it should read like the dashboard mock.
    """
    import asyncio
    import json

    from src.collectors.prices import PriceCollector
    from config.settings import BTC_SYMBOL, XAU_SYMBOL

    collector = PriceCollector()
    task = asyncio.create_task(collector.run())
    try:
        print("Seeding + connecting to Binance (~20s)…")
        await asyncio.sleep(20)

        now = datetime.now(_dhaka_tz())
        state = build_atlas_state(
            now=now,
            btc_snapshot=collector.snapshot(BTC_SYMBOL),
            xau_snapshot=collector.snapshot(XAU_SYMBOL),
        )

        print(f"\n=== ATLAS STATE @ {now:%Y-%m-%d %H:%M:%S} Dhaka ===\n")
        print(json.dumps(state, indent=2, ensure_ascii=False))

        # A compact human read-out (the dashboard "cockpit" line).
        print("\n--- cockpit ---")
        print(f"SESSION : {state['session_name']} [{state['session_quality']}] — {state['session_quality_reason']}")
        print(f"NEWS    : {state['news_risk_level']}  next: {state['next_event_name']} "
              f"({state['next_event_minutes']}m, tier {state['next_event_tier']})")
        print(f"BTC     : {state['btc_bias']} {state['btc_bias_strength']} — {state['btc_bias_reason']}")
        print(f"XAU     : {state['xau_bias']} {state['xau_bias_strength']} — {state['xau_bias_reason']}")
        print(f"STANCE  : {state['stance']} — {state['stance_reason']}")
        print("ALERTS  :")
        for a in state["active_alerts"]:
            print(f"   [{a['type']:7}] {a['time']}  {a['msg']}")
    finally:
        collector.stop()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


if __name__ == "__main__":  # pragma: no cover
    import asyncio
    import sys

    # Dhaka reasons carry em-dashes / arrows; make Windows consoles UTF-8 safe.
    # Reconfigure stderr too — the INFO/WARNING stance log lines also carry them.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s - %(message)s",
    )
    try:
        asyncio.run(_demo())
    except KeyboardInterrupt:
        pass
