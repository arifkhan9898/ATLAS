"""Session 6 tests — the pure breaking-news scorer (Layer A, no network).

Hammers the four hard behaviours scoring lives or dies on:
  • tier classification on WORD BOUNDARIES (Fed rate cut → T1, PPI → T2, fluff → T3)
  • the FALSE-POSITIVE guard ("price war" suppresses war; "trade war" still scores)
  • the deterministic 1–5 score (single T1 → 4, compounding T1×2 → 5, T2 → 3, a
    low-credibility source docked one notch)
  • the §8 direction encoding for free text (rate cut, hot CPI divergence, hack,
    ETF, ceasefire, unknown) with precedence respected
  • dedup similarity + the duplicate threshold

No network, no clock — every function here is pure.
"""
import pytest

from config import settings
from src.engine import scorer


# ═════════════════════════════════════════════════════════════════════════════
# match_tier_keywords — tiering + the false-positive guard
# ═════════════════════════════════════════════════════════════════════════════
def test_tier1_rate_cut():
    tier, kws = scorer.match_tier_keywords("Fed signals rate cut")
    assert tier == 1
    assert "rate cut" in kws


def test_tier1_cpi():
    tier, kws = scorer.match_tier_keywords("US CPI comes in hot")
    assert tier == 1
    assert "cpi" in kws


def test_tier2_ppi():
    tier, kws = scorer.match_tier_keywords("PPI rises more than expected")
    assert tier == 2
    assert "ppi" in kws


def test_tier3_noise():
    tier, kws = scorer.match_tier_keywords("Celebrity buys yacht in Monaco")
    assert tier == 3
    assert kws == []


def test_exclusion_suppresses_price_war():
    # "war" inside "price war" must NOT register as a Tier 1 conflict.
    tier, kws = scorer.match_tier_keywords("Retailers enter price war over discounts")
    assert tier == 3
    assert "war" not in kws


def test_exclusion_suppresses_life_hack_and_heart_attack():
    assert scorer.match_tier_keywords("Five life hack tips for productivity")[0] == 3
    assert scorer.match_tier_keywords("Man survives a heart attack")[0] == 3


def test_relevant_compound_trade_war_still_scores():
    # "trade war" is a genuinely relevant compound — must still be Tier 1.
    tier, kws = scorer.match_tier_keywords("US escalates trade war with new tariffs")
    assert tier == 1
    assert "war" in kws


def test_word_boundary_blocks_substring_false_positive():
    # "warden" must not match the keyword "war".
    tier, _ = scorer.match_tier_keywords("New prison warden appointed in county")
    assert tier == 3


# ═════════════════════════════════════════════════════════════════════════════
# score_headline — deterministic 1–5
# ═════════════════════════════════════════════════════════════════════════════
def test_score_single_tier1_is_4():
    out = scorer.score_headline("Fed signals rate cut", source_weight=1.0)
    assert out["score"] == 4
    assert out["tier"] == 1


def test_score_two_distinct_tier1_is_5():
    # Two independent Tier-1 catalysts (cpi + war) compound to 5.
    out = scorer.score_headline("CPI surges as war escalates", source_weight=1.0)
    assert out["tier"] == 1
    assert len(set(out["matched_keywords"])) >= 2
    assert out["score"] == 5


def test_score_tier2_is_3():
    out = scorer.score_headline("PPI rises more than expected", source_weight=1.0)
    assert out["score"] == 3
    assert out["tier"] == 2


def test_score_tier3_is_1():
    out = scorer.score_headline("Celebrity buys yacht", source_weight=1.0)
    assert out["score"] == 1
    assert out["tier"] == 3


def test_low_credibility_source_docks_tier1_to_3():
    # A single Tier-1 (base 4) from a sub-threshold source (< 0.8) → docked to 3.
    assert settings.SOURCE_CREDIBILITY_DOCK == 0.8
    out = scorer.score_headline("Fed signals rate cut", source_weight=0.7)
    assert out["score"] == 3


def test_full_credibility_source_not_docked():
    # CoinDesk's 0.85 weight is NOT below the 0.8 dock threshold.
    out = scorer.score_headline("Fed signals rate cut", source_weight=0.85)
    assert out["score"] == 4


def test_cointelegraph_weight_engages_dock():
    # T7: Cointelegraph's new 0.75 weight (< 0.8 dock) docks a Tier-1 story one
    # notch below its weight-0.9 score; weight 0.8 itself does NOT dock (0.8 < 0.8 False).
    high = scorer.score_headline("fed announces rate cut", source_weight=0.9)
    docked = scorer.score_headline("fed announces rate cut", source_weight=0.75)
    assert docked["score"] == high["score"] - 1
    at_threshold = scorer.score_headline("fed announces rate cut", source_weight=0.8)
    assert at_threshold["score"] == high["score"]


# ═════════════════════════════════════════════════════════════════════════════
# infer_news_direction — the §8 encoding for free text (precedence respected)
# ═════════════════════════════════════════════════════════════════════════════
def test_direction_rate_cut():
    d = scorer.infer_news_direction("Fed signals rate cut")
    assert (d["btc"], d["xau"], d["dxy"]) == ("bullish", "bullish", "bearish")


def test_direction_rate_hike():
    d = scorer.infer_news_direction("Fed delivers hawkish rate hike")
    assert (d["btc"], d["xau"], d["dxy"]) == ("bearish", "bearish", "bullish")


def test_direction_hot_cpi_is_divergence():
    d = scorer.infer_news_direction("Hot CPI: inflation surges past forecast")
    assert d["btc"] == "bearish" and d["xau"] == "bullish"
    # BTC and XAU oppose → the exploitable §8 divergence.
    assert {d["btc"], d["xau"]} == {"bearish", "bullish"}


def test_direction_hack():
    d = scorer.infer_news_direction("Major exchange hack drains user funds")
    assert d["btc"] == "bearish" and d["xau"] == "bullish"


def test_direction_etf_approved():
    d = scorer.infer_news_direction("Spot Bitcoin ETF approved by regulators")
    assert d["btc"] == "bullish"
    assert d["theme"] == "ETF approval"


def test_direction_ceasefire_xau_bearish():
    d = scorer.infer_news_direction("Middle East ceasefire announced overnight")
    assert d["xau"] == "bearish"
    assert d["theme"] == "ceasefire"


def test_direction_unknown_all_mixed():
    d = scorer.infer_news_direction("Company launches a new product line")
    assert (d["btc"], d["xau"], d["dxy"]) == ("mixed", "mixed", "mixed")
    assert d["theme"] == "general"


def test_direction_precedence_trade_war_is_tariffs_not_war():
    # "trade war" contains "war", but the tariffs theme outranks the kinetic-war
    # theme, so it reads as USD-policy (BTC bullish), not a conflict (BTC mixed).
    d = scorer.infer_news_direction("US escalates trade war with tariffs")
    assert d["theme"] == "tariffs"
    assert d["btc"] == "bullish"


def test_direction_precedence_ceasefire_outranks_war():
    # "ceasefire in the war" must read as de-escalation (gold bearish), not conflict.
    d = scorer.infer_news_direction("Ceasefire holds in the war zone")
    assert d["theme"] == "ceasefire"
    assert d["xau"] == "bearish"


def test_direction_pure_war_is_geopolitical():
    d = scorer.infer_news_direction("Missiles strike capital as invasion widens")
    assert d["theme"] == "geopolitical"
    assert d["xau"] == "bullish"


def test_direction_strike_a_deal_not_military():
    # The "strike a deal" exclusion must keep this OUT of the war theme.
    d = scorer.infer_news_direction("Negotiators strike a deal on the budget")
    assert d["theme"] == "general"


# ═════════════════════════════════════════════════════════════════════════════
# normalize_headline + similarity + dedup
# ═════════════════════════════════════════════════════════════════════════════
def test_normalize_lowercases_strips_punctuation_and_stopwords():
    norm = scorer.normalize_headline("The Fed CUTS rates, markets RALLY!")
    tokens = norm.split()
    assert "the" not in tokens          # stopword dropped
    assert "fed" in tokens and "cuts" in tokens and "rates" in tokens
    assert "," not in norm and "!" not in norm  # punctuation stripped


def test_normalize_none_safe():
    assert scorer.normalize_headline(None) == ""
    assert scorer.normalize_headline("") == ""


def test_similarity_reworded_pair_is_high():
    a = scorer.normalize_headline("Bitcoin surges as Fed signals a rate cut")
    b = scorer.normalize_headline("Fed signals rate cut, Bitcoin surges")
    assert scorer.headline_similarity(a, b) >= 0.6


def test_similarity_unrelated_pair_is_low():
    a = scorer.normalize_headline("Bitcoin surges as Fed signals a rate cut")
    b = scorer.normalize_headline("Celebrity buys a yacht in Monaco")
    assert scorer.headline_similarity(a, b) < 0.6


def test_similarity_identical_is_one():
    a = scorer.normalize_headline("Exchange hack drains funds")
    assert scorer.headline_similarity(a, a) == 1.0


def test_similarity_both_empty_is_zero():
    # Two empty normalised strings share no content → never collapse them as dupes.
    assert scorer.headline_similarity("", "") == 0.0


def test_is_duplicate_true_above_threshold():
    new = scorer.normalize_headline("Fed signals rate cut, Bitcoin surges")
    recent = [scorer.normalize_headline("Bitcoin surges as Fed signals a rate cut")]
    assert scorer.is_duplicate(new, recent) is True


def test_is_duplicate_false_below_threshold():
    new = scorer.normalize_headline("Celebrity buys a yacht in Monaco")
    recent = [scorer.normalize_headline("Bitcoin surges as Fed signals a rate cut")]
    assert scorer.is_duplicate(new, recent) is False


def test_is_duplicate_empty_recent_is_false():
    new = scorer.normalize_headline("Fed signals rate cut")
    assert scorer.is_duplicate(new, []) is False


# ── Real-world Tier-1 phrasings must alert (fix: keyword inflections) ─────────
@pytest.mark.parametrize(
    "headline",
    [
        "Fed signals rate cuts ahead",
        "Bitcoin ETF approved by SEC",
        "Major exchange hacked overnight",
        "exploits drain protocol of millions",
        "missile attacks reported near border",
    ],
)
def test_real_world_tier1_phrasings_score_alertable(headline):
    # These plural/past/verb phrasings previously scored 1 (no alert). They must now
    # classify Tier 1 and reach the alert threshold (ALERT_SCORE_MIN = 4).
    out = scorer.score_headline(headline, 1.0)
    assert out["tier"] == 1
    assert out["score"] >= settings.ALERT_SCORE_MIN


def test_etf_approved_scoring_and_direction_agree():
    # Reconciliation: the scoring and direction layers must agree on the flagship
    # ETF-approval catalyst (previously scoring saw Tier 3 while direction saw it).
    headline = "Bitcoin ETF approved by SEC"
    assert scorer.match_tier_keywords(headline)[0] == 1
    assert scorer.infer_news_direction(headline)["theme"] == "ETF approval"


def test_benign_headline_still_tier3_no_alert():
    # Regression: an ordinary non-catalyst headline stays Tier 3 / score 1.
    out = scorer.score_headline("Company reports quarterly earnings in line", 1.0)
    assert out["tier"] == 3
    assert out["score"] == 1


# ── Score-5 counts distinct EVENTS, not synonym keyword strings (fix #4) ──────
@pytest.mark.parametrize(
    "headline",
    [
        "Federal funds rate decision announced",   # rate decision + federal funds rate
        "FOMC delivers a rate cut",                # fomc + rate cut (all fed_rate)
        "ETF approved and ETF denied same day",    # both etf group
    ],
)
def test_synonym_keywords_do_not_inflate_to_5(headline):
    out = scorer.score_headline(headline, 1.0)
    assert out["tier"] == 1
    assert out["score"] == 4   # ONE event via synonyms → stays 4, not 5


@pytest.mark.parametrize(
    "headline",
    [
        "CPI surges as war escalates",             # inflation + geo
        "Bitcoin ETF approved as exchange hacked", # etf + hack
        "CPI hot as Fed cuts rates",               # inflation + fed_rate
    ],
)
def test_two_distinct_events_still_score_5(headline):
    assert scorer.score_headline(headline, 1.0)["score"] == 5


def test_every_tier1_keyword_is_grouped():
    # Guard: the synonym map must cover every Tier-1 keyword, else _distinct_tier1_events
    # silently falls back to per-keyword and a synonym pair could re-inflate to 5.
    for kw in settings.TIER_1_KEYWORDS:
        assert kw in scorer._TIER1_EVENT_GROUP, f"{kw!r} missing from _TIER1_EVENT_GROUP"


# ── NOISE-REDUCTION gates: real over-alerting headlines are now suppressed ────
# These are ACTUAL headlines pulled from the live Discord alert stream (each had
# fired at 4/5). They must now score below the alert threshold.
@pytest.mark.parametrize(
    "headline",
    [
        "France June preliminary CPI +1.8% vs +2.1% y/y expected",          # foreign macro
        "Germany annual CPI inflation softens to 2.3% in June",             # foreign macro
        "Italy June preliminary CPI +3.0% vs +3.1% y/y expected",           # foreign macro
        "Lagarde says ECB rate hike was based on projections, not risk",    # ECB, not Fed
        "Polish Zloty: Rate hike bets vanish as inflation falls",           # foreign + commentary
        "United States Dollar Index strengthens above 101.00 on Fed rate hike bets",  # commentary
        "US JOLTS Job Openings expected to show strong labor demand, endorsing Fed rate hike bets",
        "Gold slides to near 8-mth low as rate hike jitters weigh",         # commentary
        "S&P 500, Nasdaq set for best quarter since 2020 despite Iran war", # market-wrap
        "Japan business mood improves despite Middle East war, BOJ survey shows",
    ],
)
def test_noise_headlines_demoted_below_alert(headline):
    assert scorer.score_headline(headline, 1.0)["score"] < settings.ALERT_SCORE_MIN


@pytest.mark.parametrize(
    "headline",
    [
        "US CPI comes in hotter than expected at 3.5%",   # US + event → still alerts
        "Fed cuts rates by 25bps in surprise decision",
        "Federal Funds Rate held at 5.25%",               # inherently US
        "Bitcoin ETF approved by SEC",                    # global catalyst
        "Major exchange hacked, user funds drained",
        "Iran launches missile attack on US base",        # geopolitical event
    ],
)
def test_genuine_events_still_alertable(headline):
    assert scorer.score_headline(headline, 1.0)["score"] >= settings.ALERT_SCORE_MIN


def test_hawkish_theme_negated_reads_mixed_not_bearish():
    # The wrong-direction bug: "rate hike bets vanish" fired the keyword but the context
    # reverses it → Mixed, not a false bearish call.
    d = scorer.infer_news_direction("Polish Zloty: Rate hike bets vanish as inflation falls")
    assert d["btc"] == "mixed" and d["xau"] == "mixed"


def test_hawkish_theme_unnegated_stays_bearish():
    d = scorer.infer_news_direction("Fed hikes rates, signals more tightening")
    assert d["btc"] == "bearish"
