"""ATLAS — surprise-magnitude weighting ("T4 v1"), the §8 conviction layer.

calendar.py / brain.py encode the DIRECTION of a scheduled release's reaction
("if hot, BTC↓ / XAU↑"). They never knew, in v1, HOW hot the print actually was.
This module closes that gap: once the live feed populates an event's ``actual``
(~30 min post-release), it measures the surprise vs. ``forecast`` and turns it
into a CONVICTION level + a directional, human-readable reaction phrase.

THE WHOLE POINT IS A SIGN: a HOT inflation print is BTC-bearish / XAU-bullish;
a COLD one flips both legs. The single most common semantic error is inverting
that, so every leg here is explicit and unit-tested.

Purity (CLAUDE.md §11): every function is pure, network-free, clock-free, and
NEVER raises — a malformed / absent ``actual`` no-ops to ``None`` rather than
throwing. The unit-aware MEASURE keeps inflation/rate (percentage-points) and
NFP/GDP (a fraction of the forecast) on comparable conviction scales.

  parse_econ_value   — "0.3%" → 0.3, "225K" → 225000.0, "" → None (never raises)
  classify_family    — title → 'inflation'|'nfp'|'unemployment'|'gdp_advance'|'rate'|None
  compute_event_surprise — the full reaction: measure → level → SIGNED direction

This module reads NOTHING live; api.py wires it to the recent-released calendar
events in the rebuild loop (mirroring merge_breaking_alerts). brain.py is untouched.
"""
from __future__ import annotations

import re

from config.settings import (
    SURPRISE_CONVICTION_TIERS,
    SURPRISE_DEADBAND_BY_FAMILY,
)

# Suffix → multiplier on the signed magnitude (case-insensitive). The live feed
# only ever emits % K M B, but T is carried defensively (cheap, can't hurt).
_SUFFIX_MULT: dict[str, float] = {"k": 1e3, "m": 1e6, "b": 1e9, "t": 1e12}

# Family hot-direction legs (the strong-side reaction) — (btc_dir, xau_dir).
# Inflation is the §8 BTC↓ / XAU↑ divergence. A COLD print flips each leg.
_FAMILY_HOT_DIRS: dict[str, tuple[str, str]] = {
    "inflation":    ("bearish", "bullish"),   # the §8 divergence
    "nfp":          ("bearish", "mixed"),
    "unemployment": ("bearish", "mixed"),      # strong labor (LOW unemployment) → BTC bearish
    "gdp_advance":  ("bullish", "bearish"),
    "rate":         ("bearish", "bearish"),
}
_FLIP: dict[str, str] = {"bullish": "bearish", "bearish": "bullish", "mixed": "mixed"}

# COLD (weak-side) legs that are NOT a clean flip of HOT — the CLAUDE.md §8 asymmetry.
# Unemployment: a RISING rate (weak labor → COLD) is a classic safe-haven bid for gold,
# so XAU is BULLISH on the weak side, not the "mixed" that flipping the HOT leg gives
# (§8: "Weak jobs + rising unemployment → BTC bullish, XAU safe haven"). BTC is bullish
# either way; only the XAU leg is corrected. NFP is intentionally NOT here — a payrolls
# miss alone leaves gold genuinely mixed (its HOT xau leg is mixed and stays mixed).
_FAMILY_COLD_DIRS: dict[str, tuple[str, str]] = {
    "unemployment": ("bullish", "bullish"),
}

# Families whose surprise is measured in absolute percentage-points (vs. relative).
_PP_FAMILIES = frozenset({"inflation", "unemployment", "rate"})

_CONVICTION_WORD: dict[str, str] = {
    "INLINE": "no", "BEAT": "moderate", "STRONG": "high", "SHOCK": "max",
}


# ═════════════════════════════════════════════════════════════════════════════
# Pure value parsing
# ═════════════════════════════════════════════════════════════════════════════
def parse_econ_value(s: str | None) -> float | None:
    """Parse a feed value string into a float in BASE UNITS, or ``None``.

    The live feed stores raw strings like "0.3%", "-5.0%", "225K", "-82.4B",
    "" (empty), and ``actual`` is often absent (None) until ~30 min post-release.
    Rules (never raises):
      • None / "" / whitespace-only / unparseable → None.
      • leading "-" preserved (a leading "+" tolerated and dropped).
      • trailing "%" stripped → bare number in POINTS ("0.3%" → 0.3, NOT 0.003).
      • suffix K/M/B/T (case-insensitive) → ×1e3 / 1e6 / 1e9 / 1e12.
      • thousands commas and a leading "$" stripped defensively.
      • a range "a - b" → None (ambiguous).
      • a comparator "<x" / ">x" → comparator stripped, number parsed.
    """
    if s is None:
        return None
    text = str(s).strip()
    if not text:
        return None

    # Strip a leading "$" and any thousands commas.
    text = text.lstrip("$").replace(",", "").strip()
    # Strip a leading comparator (<, >, ≤, ≥, =) — keeps the number that follows.
    text = re.sub(r"^[<>≤≥=]+\s*", "", text).strip()
    if not text:
        return None

    # A range "a - b" is ambiguous (a stray internal "-" that is not the sign).
    # Detect a "-" with a digit BEFORE it (a true minus only ever leads / follows
    # an exponent). e.g. "3.2 - 3.5%" → reject; "-5.0%" → keep.
    if re.search(r"\d\s*-\s*", text):
        return None

    # Trailing percent → a points value (already in the units we want).
    has_percent = text.endswith("%")
    if has_percent:
        text = text[:-1].strip()

    # Trailing K/M/B/T suffix → magnitude multiplier.
    mult = 1.0
    if text and text[-1].lower() in _SUFFIX_MULT and not has_percent:
        mult = _SUFFIX_MULT[text[-1].lower()]
        text = text[:-1].strip()

    # Tolerate a leading "+".
    if text.startswith("+"):
        text = text[1:].strip()

    try:
        value = float(text)
    except (ValueError, TypeError):
        return None
    return value * mult


def _is_percent(s: str | None) -> bool:
    """True if the raw value string contains a "%" (its surprise class marker)."""
    return s is not None and "%" in str(s)


# ═════════════════════════════════════════════════════════════════════════════
# Pure family classification
# ═════════════════════════════════════════════════════════════════════════════
def classify_family(title: str) -> str | None:
    """Map an event title to its surprise FAMILY, or ``None`` (no measurable edge).

    ORDER MATTERS — inflation first (so "PCE" never falls through to a jobs
    match), then the INVERTED-polarity unemployment family BEFORE generic NFP
    (so "unemployment claims" reads as the labor-slack signal, not payrolls):
      1. cpi / pce / ppi / inflation                              → 'inflation'
      2. unemployment / jobless / claims                          → 'unemployment'
      3. non-farm / nonfarm / payroll / nfp                       → 'nfp'
      4. (gdp / gross domestic) AND advance                       → 'gdp_advance'
         (a non-Advance GDP print has no Tier-1 edge → None)
      5. fomc / federal funds / interest rate / rate decision     → 'rate'
      6. else                                                     → None
    """
    text = (title or "").lower()
    if any(kw in text for kw in ("cpi", "pce", "ppi", "inflation")):
        return "inflation"
    if any(kw in text for kw in ("unemployment", "jobless", "claims")):
        return "unemployment"
    if any(kw in text for kw in ("non-farm", "nonfarm", "payroll", "nfp")):
        return "nfp"
    if ("gdp" in text or "gross domestic" in text) and "advance" in text:
        return "gdp_advance"
    if any(kw in text for kw in ("fomc", "federal funds", "interest rate", "rate decision")):
        return "rate"
    return None


def _level_and_multiplier(m: float) -> tuple[str, float]:
    """Resolve (level, multiplier) from |measure|/deadband against the tier table."""
    for upper, level, mult in SURPRISE_CONVICTION_TIERS:
        if m <= upper:
            return level, mult
    # Defensive — SURPRISE_CONVICTION_TIERS ends with float("inf"), so unreachable.
    last = SURPRISE_CONVICTION_TIERS[-1]
    return last[1], last[2]


# ═════════════════════════════════════════════════════════════════════════════
# The reaction
# ═════════════════════════════════════════════════════════════════════════════
def compute_event_surprise(event: dict) -> dict | None:
    """Measure a released event's surprise → a SIGNED, conviction-weighted reaction.

    Returns ``None`` (a clean no-op) unless ALL of these hold:
      • classify_family(name) is not None,
      • forecast AND actual are both present / non-empty,
      • both parse to a non-None float, and
      • _is_percent(forecast) == _is_percent(actual)  (same-class guard — never
        compare a "%" forecast against a "225K" actual).

    Otherwise it computes:
      raw      = actual - forecast.
      measure  = raw / |forecast|  for nfp / gdp_advance (relative, ÷0-guarded),
                 raw               otherwise (inflation / unemployment / rate, pp).
      m        = |measure| / deadband; level/multiplier from the tier table.
      strong   = measure < 0 for 'unemployment' (LOWER unemployment = stronger
                 labor — the INVERSION), measure > 0 for every other family.
      hot_cold = INLINE when level==INLINE, else HOT if strong else COLD.
      direction= the family's HOT legs. On COLD, a per-family override
                 (_FAMILY_COLD_DIRS) else the flipped HOT legs; HOT/INLINE keep the
                 hot legs. Unemployment's COLD is asymmetric — §8 safe-haven XAU.

    Never raises — every guard above returns None instead of throwing.
    """
    if not isinstance(event, dict):
        return None
    name = event.get("name", "")
    family = classify_family(name)
    if family is None:
        return None

    forecast_raw = event.get("forecast")
    actual_raw = event.get("actual")
    if forecast_raw in (None, "") or actual_raw in (None, ""):
        return None
    # Same-class guard: both must be percent, or both not — never cross classes.
    if _is_percent(forecast_raw) != _is_percent(actual_raw):
        return None

    forecast_f = parse_econ_value(forecast_raw)
    actual_f = parse_econ_value(actual_raw)
    if forecast_f is None or actual_f is None:
        return None

    raw = actual_f - forecast_f

    # MEASURE — unit-aware so families are conviction-comparable.
    if family in ("nfp", "gdp_advance"):
        # Relative surprise is undefined against a zero forecast. Degrading to the
        # raw absolute (old behaviour) fed a large count into the RELATIVE deadband
        # → a bogus SHOCK + absurd "%" (e.g. GDP forecast "0.0%" → "+50%"). No-op
        # instead — consistent with the module's other None guards; can't grade it.
        if forecast_f == 0:
            return None
        measure = raw / abs(forecast_f)
    else:
        measure = raw  # percentage-points

    deadband = SURPRISE_DEADBAND_BY_FAMILY[family]
    m = abs(measure) / deadband
    level, multiplier = _level_and_multiplier(m)

    # STRONG-side test — the inversion lives HERE.
    if family == "unemployment":
        strong = measure < 0          # LOWER unemployment = stronger labor
    else:
        strong = measure > 0

    hot_cold = "INLINE" if level == "INLINE" else ("HOT" if strong else "COLD")

    # DIRECTION — start from the family's HOT legs. On COLD, a per-family override
    # (the §8 asymmetry, e.g. unemployment's safe-haven XAU) or else the flipped legs.
    btc_hot, xau_hot = _FAMILY_HOT_DIRS[family]
    if hot_cold == "COLD":
        btc_dir, xau_dir = _FAMILY_COLD_DIRS.get(
            family, (_FLIP[btc_hot], _FLIP[xau_hot])
        )
    else:  # HOT or INLINE keep the hot legs
        btc_dir, xau_dir = btc_hot, xau_hot

    divergence = {btc_dir, xau_dir} == {"bullish", "bearish"}

    # ── Human-readable phrase ────────────────────────────────────────────────
    if family in _PP_FAMILIES:
        surprise_str = f"{raw:+.1f}pp"
    else:  # relative families render the % miss/beat vs forecast
        surprise_str = f"{measure * 100:+.0f}%"
    # "beat"/"miss" follows the family's STRONG side (not the raw sign), so an
    # inverted-polarity unemployment print — LOWER rate = stronger labor = HOT —
    # reads "beat", not the self-contradictory "miss" (and COLD reads "miss").
    beat_miss = "in line" if level == "INLINE" else ("beat" if strong else "miss")
    conviction_word = _CONVICTION_WORD[level]
    phrase = (
        f"{name} {hot_cold} {surprise_str} {beat_miss} → "
        f"{conviction_word} conviction — BTC {btc_dir} / XAU {xau_dir}"
        + (" · divergence" if divergence else "")
    )

    # Event time (HH:MM Dhaka) — None-safe if the event carries no datetime.
    time_str = ""
    dt_str = event.get("datetime_dhaka")
    if dt_str:
        try:
            from datetime import datetime

            time_str = datetime.fromisoformat(str(dt_str)).strftime("%H:%M")
        except (ValueError, TypeError):
            time_str = ""

    return {
        "name": name,
        "time": time_str,
        "family": family,
        "hot_cold": hot_cold,
        "surprise": raw,
        "measure": measure,
        "m": m,
        "level": level,
        "multiplier": multiplier,
        "btc_dir": btc_dir,
        "xau_dir": xau_dir,
        "divergence": divergence,
        "phrase": phrase,
        # Identity (additive) — lets callers dedup a reaction across rebuild cycles.
        "event_id": event.get("event_id"),
        "datetime_dhaka": dt_str,
    }
