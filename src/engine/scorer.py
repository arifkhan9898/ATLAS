"""ATLAS Module 6a (Session 6) — pure breaking-news scoring / dedup / direction.

LAYER A of the breaking-news monitor: the side-effect-free brain that decides, for
ONE free-text headline, how much it matters (1–5), which way it pushes BTC / XAU /
DXY (the §8 encoding for free text), and whether it is a reworded duplicate of
something already seen. No network, no clock, no globals — hammered in
tests/test_scorer.py. The async fetch + monitor loop + recent-store live in
``src/collectors/news.py`` (Layer B); webhook delivery in ``src/outputs/discord.py``.

THE THREE HARD PROBLEMS this layer owns (the fetch is the easy part):

  • DEDUPLICATION — the same story is reworded across CoinDesk / Reuters / ForexLive.
    ``headline_similarity`` (Jaccard over normalised token SETS) + ``is_duplicate``
    collapse them to one. Pure token overlap, no ML.

  • FALSE POSITIVES — "war" in "price war", "hack" in "life hack", "strike" in
    "strike a deal". ``match_tier_keywords`` matches on WORD BOUNDARIES and FIRST
    strips any NEWS_KEYWORD_EXCLUSIONS phrase, so the inner trigger can't fire — while
    genuinely relevant compounds ("trade war", "tariff") are left intact to score.

  (Silent seeding — the first-poll "everything looks new" trap — is a Layer-B
   concern: it lives in news.poll_once, not here.)

NOTE the intentional parallel with calendar.py: there ``classify_tier`` had a
``raw_impact`` rating from the feed to lean on; a breaking headline carries NO such
rating, so ``match_tier_keywords`` is TEXT-ONLY. And where calendar framed direction
as "if hot" (a scheduled event hasn't happened yet), a breaking headline STATES the
event, so ``infer_news_direction`` maps the THEME straight to directions.
"""
from __future__ import annotations

import re

from config.settings import (
    ALERT_SCORE_MIN,
    DEDUP_SIMILARITY_THRESHOLD,
    NEWS_COMMENTARY_QUALIFIERS,
    NEWS_DIRECTION_NEGATORS,
    NEWS_GEO_SENSITIVE_TIER1,
    NEWS_KEYWORD_EXCLUSIONS,
    NEWS_STOPWORDS,
    NEWS_US_TOKENS,
    SOURCE_CREDIBILITY_DOCK,
    TIER_1_KEYWORDS,
    TIER_2_KEYWORDS,
)

# Direction vocabulary (kept in lockstep with §8 — three legal values per asset).
_BULLISH = "bullish"
_BEARISH = "bearish"
_MIXED = "mixed"

# Base score per tier (CLAUDE.md §8: Tier 1 RED, Tier 2 ORANGE, Tier 3 YELLOW).
_TIER_BASE_SCORE: dict[int, int] = {1: 4, 2: 3, 3: 1}

# ── §8 directional themes for FREE TEXT (the encoding the headline can't carry) ──
# Each entry: (theme_label, keyword_phrases, (btc, xau, dxy)). FIRST match wins, so
# ORDER IS PRECEDENCE. Two compound-word gotchas drive the ordering and are called
# out below:
#   • "trade war" contains "war" → the tariffs/trade-war theme is ranked ABOVE the
#     generic war/military theme so a trade-war headline reads as USD-policy (BTC
#     bullish), not a kinetic conflict.
#   • "ceasefire in the war" contains "war" → ceasefire is ranked ABOVE war so the
#     de-escalation (gold-bearish) read wins over the conflict (gold-bullish) read.
# All phrases are full words/contiguous phrases so word-boundary (\b) matching is
# exact — no partial-stem matching (which \b...\b would silently miss).
_NEWS_THEMES: tuple[tuple[str, tuple[str, ...], tuple[str, str, str]], ...] = (
    # 1 — dovish / easing: risk-on for BTC, USD weakens → gold up, DXY down.
    ("rate cut",
     ("rate cut", "rate cuts", "cut rates", "cuts rates", "rate reduction",
      "rate reductions", "dovish", "easing", "slashes rates", "lowers rates",
      "lower rates", "cuts interest"),
     (_BULLISH, _BULLISH, _BEARISH)),
    # 2 — hawkish / tightening: risk-off for BTC, USD strengthens → gold down, DXY up.
    ("rate hike",
     ("rate hike", "rate hikes", "hike rates", "hikes rates", "raises rates",
      "raise rates", "hawkish", "tightening", "tighten", "higher for longer"),
     (_BEARISH, _BEARISH, _BULLISH)),
    # 3 — hot inflation: THE §8 divergence — BTC down WHILE gold (inflation hedge) up.
    ("hot inflation",
     ("hot inflation", "hot cpi", "cpi surge", "cpi surges", "inflation surge",
      "inflation surges", "sticky inflation", "inflation accelerates",
      "inflation accelerating", "cpi accelerates", "cpi jumps", "inflation jumps",
      "inflation spikes", "cpi spikes", "hotter than expected",
      "hotter-than-expected"),
     (_BEARISH, _BULLISH, _BULLISH)),
    # 4 — exchange hack / theft: BTC bid pulled, flight-to-safety bid for gold.
    #     GAP-3: the past/plural + bare "stolen"/"theft"/"heist" forms a live headline
    #     actually uses ("exchange hacked, $1.5B stolen") were missing, so a real hack
    #     scored 4 but inferred Mixed/Mixed instead of the §8 BTC↓/XAU↑.
    ("hack",
     ("hack", "hacked", "hacks", "exploit", "breach", "drained", "drains",
      "stolen funds", "stolen", "theft", "heist", "siphoned"),
     (_BEARISH, _BULLISH, _MIXED)),
    # 5 — ETF approval / launch: structurally BTC bullish; gold largely unaffected.
    ("ETF approval",
     ("etf approval", "etf approved", "approves etf", "approve etf", "etf launch",
      "etf greenlight", "spot etf approval"),
     (_BULLISH, _MIXED, _MIXED)),
    # 6 — ETF denial / delay: BTC bearish; gold largely unaffected.
    ("ETF denial",
     ("etf denial", "etf denied", "etf rejected", "rejects etf", "etf delay",
      "etf delayed", "postpones etf"),
     (_BEARISH, _MIXED, _MIXED)),
    # 7 — sanctions / tariffs / TRADE war: USD-as-weapon → both hard assets bid.
    #     Ranked above the kinetic-war theme so "trade war" resolves here.
    ("tariffs",
     ("sanction", "sanctions", "tariff", "tariffs", "trade war", "export ban",
      "embargo"),
     (_BULLISH, _BULLISH, _MIXED)),
    # 8 — ceasefire / peace / de-escalation: safe-haven bid unwinds → gold down.
    #     Ranked above the war theme so "ceasefire in the war" reads as de-escalation.
    ("ceasefire",
     ("ceasefire", "peace deal", "peace talks", "peace agreement", "de-escalation",
      "de escalation", "truce"),
     (_MIXED, _BEARISH, _MIXED)),
    # 9 — war / attack / invasion / military strike: risk-off, classic gold haven surge.
    ("geopolitical",
     ("war", "attack", "attacks", "invasion", "invades", "missile", "airstrike",
      "airstrikes", "military strike", "strike"),
     (_MIXED, _BULLISH, _BULLISH)),
)

# ── ETF decision verbs (GAP-2) — the VERB sets direction, and needn't sit adjacent to
# "ETF" ("SEC approves spot Bitcoin ETF"). NOUN forms ("approval"/"denial") stay with
# the _NEWS_THEMES entries above; these are the VERBS the theme phrases can't reach
# non-adjacently. Denial is checked first so a rejection is never read as an approval
# on the shared "etf" noun.
_ETF_APPROVE_VERBS: tuple[str, ...] = (
    "approve", "approves", "approved", "greenlight", "greenlights", "greenlit",
)
_ETF_DENY_VERBS: tuple[str, ...] = (
    "reject", "rejects", "rejected", "deny", "denies", "denied",
    "delay", "delays", "delayed", "postpone", "postpones", "postponed",
)

# Hawkish (BTC-bearish) themes whose directional read is VOIDED when a dovish /
# negation token co-occurs ("rate hike bets VANISH", "hike jitters EASE") — the
# keyword fired but the context reverses it, so we return Mixed instead of a false
# bearish call. Dovish ("rate cut") and safe-haven themes are never voided.
_NEGATABLE_HAWKISH: frozenset[str] = frozenset({"rate hike", "hot inflation"})


# ═════════════════════════════════════════════════════════════════════════════
# Normalisation + keyword matching primitives
# ═════════════════════════════════════════════════════════════════════════════
def normalize_headline(text: str) -> str:
    """Lowercase, strip punctuation, collapse whitespace, drop a small stopword set.

    Returns the normalised token string used for dedup token-similarity. Punctuation
    becomes whitespace (so "non-farm" → "non farm" — fine for dedup), tokens are
    split on whitespace, and the small NEWS_STOPWORDS set is removed so similarity
    keys on CONTENT words. None-safe (None → "").
    """
    lowered = (text or "").lower()
    cleaned = re.sub(r"[^a-z0-9\s]", " ", lowered)
    tokens = [t for t in cleaned.split() if t not in NEWS_STOPWORDS]
    return " ".join(tokens)


def _strip_exclusions(text: str) -> str:
    """Blank out every NEWS_KEYWORD_EXCLUSIONS phrase (word-boundary) from ``text``.

    Applied BEFORE keyword matching so a trigger living inside an innocuous phrase
    ("war" in "price war") can never fire. Genuinely relevant compounds ("trade
    war") are simply not in the exclusion list, so they survive and still match.
    """
    for phrases in NEWS_KEYWORD_EXCLUSIONS.values():
        for phrase in phrases:
            text = re.sub(rf"\b{re.escape(phrase)}\b", " ", text)
    return text


def _contains_any(text: str, tokens) -> bool:
    """True if any token appears in ``text`` on a WORD BOUNDARY (``text`` pre-lowercased).

    Used by the breaking-news noise gates (US-relevance, commentary, direction
    negation). Word boundaries stop substring false positives just like _find_keywords.
    """
    return any(re.search(rf"\b{re.escape(t)}\b", text) for t in tokens)


def _find_keywords(text: str, keywords: list[str]) -> list[str]:
    """Distinct keywords from ``keywords`` present in ``text`` on WORD BOUNDARIES.

    Order follows the keyword list (stable, deterministic). Word boundaries stop the
    classic substring false positives ("hack" inside "hackathon" never matches —
    and "hackathon" is excluded up front anyway).
    """
    found: list[str] = []
    for kw in keywords:
        if kw not in found and re.search(rf"\b{re.escape(kw)}\b", text):
            found.append(kw)
    return found


def match_tier_keywords(text: str) -> tuple[int, list[str]]:
    """Text-only tier classification of one headline (CLAUDE.md §8).

    Unlike calendar.classify_tier there is NO feed ``raw_impact`` to fall back on —
    a breaking headline is pure text. Exclusion phrases are stripped first, then:
      • any TIER_1 keyword → ``(1, [matches])``
      • else any TIER_2 keyword → ``(2, [matches])``
      • else ``(3, [])``  (Tier-3 keywords aren't surfaced — "nothing notable").
    """
    cleaned = _strip_exclusions((text or "").lower())
    tier1 = _find_keywords(cleaned, TIER_1_KEYWORDS)
    if tier1:
        return (1, tier1)
    tier2 = _find_keywords(cleaned, TIER_2_KEYWORDS)
    if tier2:
        return (2, tier2)
    return (3, [])


# ═════════════════════════════════════════════════════════════════════════════
# Scoring + direction
# ═════════════════════════════════════════════════════════════════════════════
# Synonym clusters within TIER_1_KEYWORDS that name ONE underlying event. The
# "two independent Tier-1 catalysts → score 5" rule must count distinct EVENTS,
# not distinct keyword strings — otherwise a single event matching several of its
# own synonyms ("Federal funds rate decision" → "rate decision" + "federal funds
# rate") wrongly inflates 4 → 5. Every TIER_1_KEYWORD MUST appear here (a guard
# test asserts it); _distinct_tier1_events also falls back to the keyword itself.
_TIER1_EVENT_GROUP: dict[str, str] = {
    # Fed rate decision + its outcomes — one FOMC meeting is one policy signal.
    "fomc": "fed_rate", "rate decision": "fed_rate",
    "interest rate decision": "fed_rate", "fed funds rate": "fed_rate",
    "federal funds rate": "fed_rate", "rate cut": "fed_rate", "rate hike": "fed_rate",
    "rate cuts": "fed_rate", "rate hikes": "fed_rate", "cut rates": "fed_rate",
    "cuts rates": "fed_rate", "hike rates": "fed_rate", "hikes rates": "fed_rate",
    "raises rates": "fed_rate", "lowers rates": "fed_rate",
    # Payrolls.
    "nfp": "nfp", "non-farm": "nfp", "nonfarm": "nfp",
    # ETF decision (approval or denial names the same catalyst).
    "etf approval": "etf", "etf denial": "etf", "etf approved": "etf",
    "approves etf": "etf", "etf denied": "etf", "etf rejected": "etf",
    # One geopolitical conflict.
    "war": "geo", "attack": "geo", "attacks": "geo", "invasion": "geo",
    "invades": "geo", "missile": "geo", "airstrike": "geo", "airstrikes": "geo",
    # ETF spot-decision noun (GAP-2) — same catalyst as the approval/denial keywords.
    "spot bitcoin etf": "etf", "spot etf": "etf",
    # One exchange hack / exploit.
    "hack": "hack", "hacked": "hack", "hacks": "hack",
    "exploit": "hack", "exploits": "hack", "exploited": "hack",
    # Distinct standalone catalysts — each its own event.
    "cpi": "cpi", "pce": "pce", "gdp advance": "gdp advance",
}


def _distinct_tier1_events(matched: list[str]) -> int:
    """Count DISTINCT underlying events among matched Tier-1 keywords.

    Synonyms of one event collapse via ``_TIER1_EVENT_GROUP`` so the "two
    independent catalysts → 5" rule isn't tripped by one event matching several of
    its own synonyms. Unlisted keywords fall back to being their own event.
    """
    return len({_TIER1_EVENT_GROUP.get(kw, kw) for kw in matched})


def score_headline(text: str, source_weight: float) -> dict:
    """Deterministic 1–5 severity for one headline.

        base = {1: 4, 2: 3, 3: 1}[tier]
        tier 1 AND >= 2 distinct Tier-1 keywords → base = 5   (compounding catalysts)
        source_weight < SOURCE_CREDIBILITY_DOCK  → base = max(1, base - 1)
        score = clamp(base, 1, 5)

    Returns ``{"score", "tier", "matched_keywords"}``.

    LIMITATION (deliberate v1): this is severity-BY-KEYWORD, not surprise-magnitude.
    A breaking headline has no forecast anchor to measure a surprise against (unlike
    a scheduled print's forecast vs. actual), so we can only grade by which keywords
    fired, never by HOW MUCH a number beat expectations. Surprise weighting waits for
    a structured-data join.
    """
    tier, matched = match_tier_keywords(text)
    base = _TIER_BASE_SCORE[tier]
    if tier == 1 and _distinct_tier1_events(matched) >= 2:
        base = 5  # two INDEPENDENT Tier-1 catalysts (synonyms collapse) → max severity

    # ── NOISE-REDUCTION gates (keep genuine US-macro / geopolitical EVENTS) ──
    low = _strip_exclusions((text or "").lower())
    if tier == 1:
        # US-relevance gate: when EVERY Tier-1 hit is ambiguous-geo macro AND no US
        # token is present, this is foreign macro (ECB / French CPI / Polish zloty) →
        # demote below the alert threshold.
        if matched and all(kw in NEWS_GEO_SENSITIVE_TIER1 for kw in matched) \
                and not _contains_any(low, NEWS_US_TOKENS):
            base = min(base, ALERT_SCORE_MIN - 1)
        # Commentary/anticipation ("rate hike BETS", "set for", "despite … war") is
        # market opinion, not the event itself → demote below the alert threshold.
        if _contains_any(low, NEWS_COMMENTARY_QUALIFIERS):
            base = min(base, ALERT_SCORE_MIN - 1)

    if source_weight < SOURCE_CREDIBILITY_DOCK:
        base = max(1, base - 1)
    score = max(1, min(5, base))
    return {"score": score, "tier": tier, "matched_keywords": matched}


def infer_news_direction(text: str) -> dict:
    """Map a headline's THEME to BTC / XAU / DXY directions + a label (CLAUDE.md §8).

    A scheduled event was "if hot"; a breaking headline STATES the event, so the
    theme maps straight to directions. Themes are tried in the precedence order
    documented on ``_NEWS_THEMES`` (FIRST match wins). Exclusion phrases are stripped
    first, so "strike a deal" / "strike price" never read as a military strike.

    Returns ``{"btc", "xau", "dxy", "theme"}`` — each direction
    "bullish" | "bearish" | "mixed". No theme matched → all "mixed", theme "general"
    (honest: no claimed edge). Whether BTC and XAU OPPOSE (the §8 divergence) is left
    for the formatter to read off the returned directions.
    """
    cleaned = _strip_exclusions((text or "").lower())

    # GAP-2: ETF decision — the verb ("approves"/"rejects") sets direction and needn't
    # be adjacent to "etf", which the adjacency-based theme phrases can't catch. Only
    # engages when "etf" is present; denial checked first so a rejection isn't read as
    # an approval. Noun-only phrasings ("etf approval") still fall to the theme table.
    if re.search(r"\betf\b", cleaned):
        if _contains_any(cleaned, _ETF_DENY_VERBS):
            return {"btc": _BEARISH, "xau": _MIXED, "dxy": _MIXED, "theme": "ETF denial"}
        if _contains_any(cleaned, _ETF_APPROVE_VERBS):
            return {"btc": _BULLISH, "xau": _MIXED, "dxy": _MIXED, "theme": "ETF approval"}

    for label, keywords, (btc, xau, dxy) in _NEWS_THEMES:
        if any(re.search(rf"\b{re.escape(kw)}\b", cleaned) for kw in keywords):
            # A HAWKISH theme negated by dovish context ("rate hike bets VANISH",
            # "hike jitters EASE") is not actually hawkish → void to Mixed rather than
            # emit a false bearish call. Dovish / safe-haven themes are unaffected.
            if label in _NEGATABLE_HAWKISH and _contains_any(cleaned, NEWS_DIRECTION_NEGATORS):
                return {"btc": _MIXED, "xau": _MIXED, "dxy": _MIXED, "theme": label}
            return {"btc": btc, "xau": xau, "dxy": dxy, "theme": label}
    return {"btc": _MIXED, "xau": _MIXED, "dxy": _MIXED, "theme": "general"}


# ═════════════════════════════════════════════════════════════════════════════
# Deduplication
# ═════════════════════════════════════════════════════════════════════════════
def headline_similarity(a_norm: str, b_norm: str) -> float:
    """Jaccard similarity over token SETS of two NORMALISED headlines (0.0–1.0).

    |A ∩ B| / |A ∪ B|. Inputs are expected to be normalize_headline() output. Two
    empty strings → 0.0 (no shared content to claim a match — never collapse empties).
    """
    a = set(a_norm.split())
    b = set(b_norm.split())
    union = a | b
    if not union:
        return 0.0
    return len(a & b) / len(union)


def is_duplicate(new_norm: str, recent_norms: list[str]) -> bool:
    """True if ``new_norm`` matches ANY recent normalised headline at/above threshold.

    Duplicate ⇔ ``headline_similarity(new, recent) >= DEDUP_SIMILARITY_THRESHOLD``
    for some recent headline — the same story reworded across feeds collapses to one.
    """
    return any(
        headline_similarity(new_norm, prior) >= DEDUP_SIMILARITY_THRESHOLD
        for prior in recent_norms
    )
