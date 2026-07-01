"""T4 tests — surprise-magnitude weighting (src/engine/surprise.py).

Two halves:

  • parse_econ_value — the FULL string→float matrix (percent stays in points,
    K/M/B/T scale, ranges/comparators/garbage → None, never raises).

  • compute_event_surprise — per family with EXPLICIT sign assertions. The whole
    point of this module is a sign; the critical cases are HOT vs COLD inflation
    (BTC↓/XAU↑ ↔ flip) and the INVERTED unemployment polarity (LOWER unemployment
    = stronger labor = BTC bearish). These tests fail loudly on any inversion.

Pure, offline, no network / clock.
"""
import pytest

from src.engine.surprise import (
    _is_percent,
    classify_family,
    compute_event_surprise,
    parse_econ_value,
)


# ═════════════════════════════════════════════════════════════════════════════
# parse_econ_value — the full matrix
# ═════════════════════════════════════════════════════════════════════════════
@pytest.mark.parametrize(
    "raw, expected",
    [
        ("0.3%", 0.3),           # percent stays in POINTS, not 0.003
        ("-5.0%", -5.0),         # sign preserved through the percent
        ("0.31%", 0.31),
        ("225K", 225000.0),
        ("-82.4B", -82.4e9),     # signed magnitude × 1e9
        ("1.25M", 1.25e6),
        ("3.0T", 3.0e12),
        ("180k", 180000.0),      # lowercase suffix
        ("", None),              # empty → None
        (None, None),            # absent → None
        ("   ", None),           # whitespace-only → None
        ("<0.1%", 0.1),          # comparator stripped, number kept
        (">2.5%", 2.5),
        ("3.2 - 3.5%", None),    # a range is ambiguous → None
        ("abc", None),           # garbage → None
        ("N/A", None),
        ("+0.4%", 0.4),          # leading "+" tolerated
        ("1,234K", 1234000.0),   # thousands comma stripped, then ×1e3
        ("$1.5B", 1.5e9),        # leading "$" stripped
        ("4.0%", 4.0),
    ],
)
def test_parse_econ_value_matrix(raw, expected):
    got = parse_econ_value(raw)
    if expected is None:
        assert got is None, f"{raw!r} → {got!r}, expected None"
    else:
        assert got == pytest.approx(expected), f"{raw!r} → {got!r}, expected {expected!r}"


def test_parse_never_raises_on_weird_input():
    # Defensive: a grab-bag of odd inputs must all return None, never throw.
    for weird in ("--5", "%", "K", "1.2.3", "e", "  %  ", "1-2-3"):
        assert parse_econ_value(weird) is None


def test_is_percent():
    assert _is_percent("0.3%") is True
    assert _is_percent("225K") is False
    assert _is_percent("") is False
    assert _is_percent(None) is False


# ═════════════════════════════════════════════════════════════════════════════
# classify_family — order & polarity routing
# ═════════════════════════════════════════════════════════════════════════════
@pytest.mark.parametrize(
    "title, family",
    [
        ("Core CPI m/m", "inflation"),
        ("Core PCE Price Index", "inflation"),
        ("PPI m/m", "inflation"),
        ("CPI Inflation Data", "inflation"),
        ("Unemployment Rate", "unemployment"),
        ("Unemployment Claims", "unemployment"),     # claims → unemployment, not nfp
        ("Initial Jobless Claims", "unemployment"),
        ("Non-Farm Employment Change", "nfp"),
        ("Nonfarm Payrolls", "nfp"),
        ("US Non-Farm Payrolls (Jun)", "nfp"),
        ("US GDP Advance (Q2)", "gdp_advance"),
        ("Advance GDP q/q", "gdp_advance"),
        ("Final GDP q/q", None),                     # non-Advance GDP → no edge
        ("Federal Funds Rate", "rate"),
        ("FOMC Rate Decision", "rate"),
        ("Interest Rate Decision", "rate"),
        ("Retail Sales m/m", None),
        ("Consumer Confidence", None),
        ("", None),
    ],
)
def test_classify_family(title, family):
    assert classify_family(title) == family


# ═════════════════════════════════════════════════════════════════════════════
# compute_event_surprise — explicit sign assertions per family
# ═════════════════════════════════════════════════════════════════════════════
def _ev(name, forecast, actual, **extra):
    ev = {
        "name": name,
        "datetime_dhaka": "2026-07-14T18:30:00+06:00",
        "forecast": forecast,
        "actual": actual,
    }
    ev.update(extra)
    return ev


def test_hot_cpi_btc_bearish_xau_bullish_divergence():
    # Hot inflation = the §8 divergence: BTC down, XAU up.
    r = compute_event_surprise(_ev("Core CPI m/m", "0.3%", "0.7%"))
    assert r is not None
    assert r["family"] == "inflation"
    assert r["hot_cold"] == "HOT"
    assert r["btc_dir"] == "bearish"
    assert r["xau_dir"] == "bullish"
    assert r["divergence"] is True
    assert r["level"] in ("STRONG", "SHOCK")  # +0.4pp surprise / 0.10 deadband = m=4
    assert "divergence" in r["phrase"]


def test_cold_cpi_flips_both_legs():
    # Cold inflation flips BOTH legs: BTC up, XAU down.
    r = compute_event_surprise(_ev("Core CPI m/m", "0.3%", "0.1%"))
    assert r is not None
    assert r["hot_cold"] == "COLD"
    assert r["btc_dir"] == "bullish"
    assert r["xau_dir"] == "bearish"
    assert r["divergence"] is True


def test_inline_cpi_keeps_hot_legs_no_conviction():
    # A tiny miss (m<=1) is INLINE — no conviction, hot legs retained, not divergence-flagged differently.
    r = compute_event_surprise(_ev("Core CPI m/m", "0.3%", "0.31%"))
    assert r is not None
    assert r["level"] == "INLINE"
    assert r["hot_cold"] == "INLINE"
    # INLINE keeps the hot legs.
    assert r["btc_dir"] == "bearish"
    assert r["xau_dir"] == "bullish"


def test_nfp_beat_btc_bearish_xau_mixed():
    # Strong jobs (beat) = BTC bearish, XAU mixed (not a clean divergence).
    r = compute_event_surprise(_ev("Non-Farm Payrolls", "150K", "250K"))
    assert r is not None
    assert r["family"] == "nfp"
    assert r["hot_cold"] == "HOT"
    assert r["btc_dir"] == "bearish"
    assert r["xau_dir"] == "mixed"
    assert r["divergence"] is False


def test_nfp_miss_flips_btc_to_bullish():
    # A big payrolls miss flips BTC bullish; XAU stays mixed (flip of mixed is mixed).
    r = compute_event_surprise(_ev("Non-Farm Payrolls", "200K", "50K"))
    assert r is not None
    assert r["hot_cold"] == "COLD"
    assert r["btc_dir"] == "bullish"
    assert r["xau_dir"] == "mixed"


def test_unemployment_LOWER_is_strong_labor_btc_bearish():
    # THE CRITICAL INVERSION: a LOWER-than-forecast unemployment rate = strong
    # labor = HOT = BTC bearish. measure < 0 must read as "strong".
    r = compute_event_surprise(_ev("Unemployment Rate", "4.0%", "3.6%"))
    assert r is not None
    assert r["family"] == "unemployment"
    assert r["hot_cold"] == "HOT"
    assert r["btc_dir"] == "bearish"


def test_unemployment_HIGHER_is_weak_labor_btc_bullish():
    # The flip side: a HIGHER unemployment rate = weak labor = COLD = BTC bullish.
    r = compute_event_surprise(_ev("Unemployment Rate", "4.0%", "4.4%"))
    assert r is not None
    assert r["hot_cold"] == "COLD"
    assert r["btc_dir"] == "bullish"


def test_gdp_advance_beat_btc_bullish_xau_bearish():
    # Strong growth (GDP Advance beat) = BTC bullish (risk-on), XAU bearish (USD up).
    r = compute_event_surprise(_ev("US GDP Advance (Q2)", "2.0%", "3.0%"))
    assert r is not None
    assert r["family"] == "gdp_advance"
    assert r["hot_cold"] == "HOT"
    assert r["btc_dir"] == "bullish"
    assert r["xau_dir"] == "bearish"


def test_gdp_advance_miss_flips_to_btc_bearish():
    r = compute_event_surprise(_ev("US GDP Advance (Q2)", "3.0%", "1.0%"))
    assert r is not None
    assert r["hot_cold"] == "COLD"
    assert r["btc_dir"] == "bearish"
    assert r["xau_dir"] == "bullish"


def test_rate_hot_both_bearish():
    # A hawkish rate surprise (higher than forecast) = BTC bearish, XAU bearish.
    r = compute_event_surprise(_ev("Federal Funds Rate", "4.50%", "4.75%"))
    assert r is not None
    assert r["family"] == "rate"
    assert r["hot_cold"] == "HOT"
    assert r["btc_dir"] == "bearish"
    assert r["xau_dir"] == "bearish"
    assert r["divergence"] is False


# ═════════════════════════════════════════════════════════════════════════════
# No-op cases — graceful None (never raises)
# ═════════════════════════════════════════════════════════════════════════════
def test_noop_actual_missing():
    assert compute_event_surprise(_ev("Core CPI m/m", "0.3%", None)) is None
    ev = {"name": "Core CPI m/m", "forecast": "0.3%"}  # actual key absent
    assert compute_event_surprise(ev) is None


def test_noop_forecast_empty():
    assert compute_event_surprise(_ev("Core CPI m/m", "", "0.7%")) is None


def test_noop_non_numeric():
    assert compute_event_surprise(_ev("Core CPI m/m", "abc", "def")) is None


def test_noop_non_advance_gdp_unclassified():
    assert compute_event_surprise(_ev("Final GDP q/q", "2.0%", "3.0%")) is None


def test_noop_unrecognized_family():
    assert compute_event_surprise(_ev("Retail Sales m/m", "0.3%", "0.7%")) is None


def test_noop_mixed_unit_classes():
    # Same-class guard: a "%" forecast vs a "225K" actual must not be compared.
    assert compute_event_surprise(_ev("Non-Farm Payrolls", "0.3%", "225K")) is None


def test_noop_non_dict_never_raises():
    assert compute_event_surprise(None) is None
    assert compute_event_surprise("not a dict") is None


def test_surprise_sign_field_is_raw_difference():
    # The `surprise` field is the raw actual-forecast diff (in parsed base units).
    r = compute_event_surprise(_ev("Core CPI m/m", "0.3%", "0.7%"))
    assert r["surprise"] == pytest.approx(0.4)
    r2 = compute_event_surprise(_ev("Non-Farm Payrolls", "150K", "250K"))
    assert r2["surprise"] == pytest.approx(100000.0)


# ═════════════════════════════════════════════════════════════════════════════
# beat/miss phrase follows the STRONG side, not raw sign (fix #11)
# ═════════════════════════════════════════════════════════════════════════════
def test_unemployment_hot_phrase_reads_beat_not_miss():
    # LOWER unemployment = strong labor = HOT → the phrase must read "beat", not the
    # self-contradictory "miss" that keying off raw sign produced.
    r = compute_event_surprise(_ev("Unemployment Rate", "4.0%", "3.6%"))
    assert r is not None and r["hot_cold"] == "HOT"
    assert "beat" in r["phrase"] and "miss" not in r["phrase"]


def test_unemployment_cold_phrase_reads_miss():
    r = compute_event_surprise(_ev("Unemployment Rate", "4.0%", "4.4%"))
    assert r is not None and r["hot_cold"] == "COLD"
    assert "miss" in r["phrase"] and "beat" not in r["phrase"]


def test_inflation_hot_phrase_still_reads_beat():
    # Regression: a hot CPI (raw>0, strong) still says "beat".
    r = compute_event_surprise(_ev("Core CPI m/m", "0.3%", "0.7%"))
    assert r is not None and r["hot_cold"] == "HOT"
    assert "beat" in r["phrase"]


# ═════════════════════════════════════════════════════════════════════════════
# Zero-forecast guard for relative families (fix #13)
# ═════════════════════════════════════════════════════════════════════════════
def test_zero_forecast_relative_family_is_noop():
    # A zero forecast makes the RELATIVE surprise undefined — no-op rather than a
    # bogus SHOCK / absurd "%".
    assert compute_event_surprise(_ev("US GDP Advance (Q2)", "0.0%", "0.5%")) is None
    assert compute_event_surprise(_ev("Non-Farm Payrolls", "0K", "225K")) is None


def test_zero_forecast_pp_family_still_grades():
    # pp families (inflation/rate/unemployment) never divide by forecast, so a 0.0%
    # forecast still grades normally — the guard is relative-family only.
    r = compute_event_surprise(_ev("Core CPI m/m", "0.0%", "0.3%"))
    assert r is not None and r["hot_cold"] == "HOT"


# ═════════════════════════════════════════════════════════════════════════════
# Unemployment weak-side XAU is safe-haven bullish, per §8 (fix #12)
# ═════════════════════════════════════════════════════════════════════════════
def test_unemployment_weak_labor_xau_is_safe_haven_bullish():
    # CLAUDE.md §8: rising unemployment (weak jobs, COLD) → XAU safe-haven BULLISH,
    # not the "mixed" a symmetric flip of the HOT leg would give.
    r = compute_event_surprise(_ev("Unemployment Rate", "4.0%", "4.4%"))
    assert r is not None and r["hot_cold"] == "COLD"
    assert r["btc_dir"] == "bullish"    # weak jobs → BTC bullish (unchanged)
    assert r["xau_dir"] == "bullish"    # safe-haven bid (the §8 fix)


def test_unemployment_strong_labor_xau_stays_mixed():
    # The HOT side is unchanged: strong labor (low unemployment) → XAU mixed.
    r = compute_event_surprise(_ev("Unemployment Rate", "4.0%", "3.6%"))
    assert r is not None and r["hot_cold"] == "HOT"
    assert r["btc_dir"] == "bearish" and r["xau_dir"] == "mixed"


def test_nfp_miss_xau_stays_mixed_scoping_guard():
    # Scoping guard: the safe-haven override is unemployment-only. A payrolls miss
    # keeps XAU mixed (NFP is deliberately not in _FAMILY_COLD_DIRS).
    r = compute_event_surprise(_ev("Non-Farm Payrolls", "200K", "50K"))
    assert r is not None and r["hot_cold"] == "COLD"
    assert r["xau_dir"] == "mixed"
