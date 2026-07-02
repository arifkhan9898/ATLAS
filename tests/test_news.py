"""Session 6 tests — the breaking-news monitor (Layer B logic, no real network).

Proves the four behaviours the monitor lives or dies on, all WITHOUT touching the
real feeds or messaging anyone:
  • SILENT SEED — the first poll dispatches NOTHING, even with a 5/5 headline present.
  • NEW HIGH-IMPACT — a genuinely new 5/5 headline on a later poll dispatches once.
  • DEDUP — the same story arriving from two feeds in one poll → exactly one dispatch.
  • AGE GUARD — a high-score but stale (> NEWS_MAX_AGE_MINUTES) headline is seeded, not alerted.
  • BELOW GATE — a fresh score-3 headline does not dispatch.
  • get_recent_alerts returns only DISPATCHED items inside the window, newest first.

``fetch_feed`` and ``dispatch_breaking_alert`` are monkeypatched (so no httpx, no
feedparser, no Telegram/Discord), and ``_now_dhaka`` is pinned to a fixed instant so
the age guard is deterministic.
"""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from config import settings
from src.collectors import news

DHAKA = timezone(timedelta(hours=6))
FIXED_NOW = datetime(2026, 6, 25, 18, 0, tzinfo=DHAKA)

# Two clearly Tier-1 / 5-of-5 headlines (cpi + war = two distinct Tier-1 keywords).
FIVE_A = "CPI surges as war escalates across the region"
FIVE_B = "Fed delivers surprise rate cut amid exchange hack"  # rate cut + hack → 2 T1 → 5


# ── Fixtures ──────────────────────────────────────────────────────────────────
@pytest.fixture(autouse=True)
def _clean_store_and_clock(monkeypatch):
    """Pin the clock to FIXED_NOW and isolate the module-level recent-store."""
    saved = list(news._recent_store)
    news._recent_store.clear()
    monkeypatch.setattr(news, "_now_dhaka", lambda: FIXED_NOW)
    yield
    news._recent_store[:] = saved


def entry(headline, *, source="Reuters", weight=1.0, age_minutes=1, link="http://x/1"):
    """Build a fetch_feed-shaped entry published ``age_minutes`` before FIXED_NOW."""
    return {
        "headline": headline,
        "link": link,
        "published_dhaka": FIXED_NOW - timedelta(minutes=age_minutes),
        "source": source,
        "source_weight": weight,
    }


def install_feeds(monkeypatch, mapping):
    """Point NEWS_FEEDS + fetch_feed at a ``{feed_name: [entries]}`` map (no network)."""
    feeds = [(name, f"http://feed/{name}", 1.0) for name in mapping]
    monkeypatch.setattr(news, "NEWS_FEEDS", feeds)

    async def fake_fetch(name, url, weight):
        return list(mapping.get(name, []))

    monkeypatch.setattr(news, "fetch_feed", fake_fetch)


def install_dispatch_spy(monkeypatch, delivered=True):
    """Replace dispatch_breaking_alert with a counter (never hits Telegram/Discord).

    ``delivered`` is the bool the real dispatch returns (any channel succeeded); the
    caller records item["dispatched"] from it, so pass delivered=False to simulate a
    total send failure (both channels down).
    """
    calls: list[dict] = []

    async def fake_dispatch(item):
        calls.append(item)
        return delivered

    monkeypatch.setattr(news, "dispatch_breaking_alert", fake_dispatch)
    return calls


# ═════════════════════════════════════════════════════════════════════════════
# SILENT SEED — poll one alerts on nothing
# ═════════════════════════════════════════════════════════════════════════════
def test_silent_seed_dispatches_nothing(monkeypatch):
    calls = install_dispatch_spy(monkeypatch)
    install_feeds(monkeypatch, {"Reuters": [entry(FIVE_A)]})

    dispatched = asyncio.run(news.poll_once(first_pass=True))

    assert dispatched == []
    assert calls == []                              # a 5/5 was present, yet nothing fired
    assert len(news._recent_store) == 1             # but it WAS recorded as seen
    assert news._recent_store[0]["dispatched"] is False
    assert news._recent_store[0]["score"] == 5


# ═════════════════════════════════════════════════════════════════════════════
# NEW HIGH-IMPACT — a fresh 5/5 on a later poll dispatches once
# ═════════════════════════════════════════════════════════════════════════════
def test_new_high_impact_dispatches_once_after_seed(monkeypatch):
    calls = install_dispatch_spy(monkeypatch)

    # Seed with A only.
    install_feeds(monkeypatch, {"Reuters": [entry(FIVE_A)]})
    asyncio.run(news.poll_once(first_pass=True))
    assert calls == []

    # Next poll: A is back (must dedup) plus a genuinely NEW 5/5 headline B.
    install_feeds(monkeypatch, {"Reuters": [entry(FIVE_A), entry(FIVE_B, link="http://x/2")]})
    dispatched = asyncio.run(news.poll_once(first_pass=False))

    assert len(calls) == 1                          # exactly one new alert
    assert calls[0]["headline"] == FIVE_B
    assert len(dispatched) == 1 and dispatched[0]["headline"] == FIVE_B
    assert dispatched[0]["dispatched"] is True


# ═════════════════════════════════════════════════════════════════════════════
# DEDUP — same story across two feeds in one poll → exactly one dispatch
# ═════════════════════════════════════════════════════════════════════════════
def test_cross_feed_duplicate_dispatches_once(monkeypatch):
    calls = install_dispatch_spy(monkeypatch)

    story_a = "Major Bitcoin exchange suffers massive hack, user funds drained"
    story_b = "Massive hack drains user funds from major Bitcoin exchange"  # reworded
    # Sanity: the two normalise to a >= threshold Jaccard so they ARE duplicates.
    from src.engine import scorer
    assert scorer.headline_similarity(
        scorer.normalize_headline(story_a), scorer.normalize_headline(story_b)
    ) >= settings.DEDUP_SIMILARITY_THRESHOLD

    install_feeds(monkeypatch, {
        "Reuters": [entry(story_a, source="Reuters")],
        "CoinDesk": [entry(story_b, source="CoinDesk")],
    })

    dispatched = asyncio.run(news.poll_once(first_pass=False))

    assert len(calls) == 1                          # collapsed to a single alert
    assert len(dispatched) == 1
    # Only one of the two versions is stored (the second was deduped, never recorded).
    assert len(news._recent_store) == 1


# ═════════════════════════════════════════════════════════════════════════════
# AGE GUARD — stale high-score headline is seeded, not alerted
# ═════════════════════════════════════════════════════════════════════════════
def test_stale_high_score_is_seeded_not_alerted(monkeypatch):
    calls = install_dispatch_spy(monkeypatch)
    old = settings.NEWS_MAX_AGE_MINUTES + 30        # comfortably past the freshness cutoff
    install_feeds(monkeypatch, {"Reuters": [entry(FIVE_A, age_minutes=old)]})

    dispatched = asyncio.run(news.poll_once(first_pass=False))

    assert calls == []                              # too old to alert
    assert dispatched == []
    assert len(news._recent_store) == 1             # but recorded as seen
    assert news._recent_store[0]["dispatched"] is False


# ═════════════════════════════════════════════════════════════════════════════
# BELOW GATE — a fresh score-3 headline doesn't dispatch
# ═════════════════════════════════════════════════════════════════════════════
def test_below_gate_score3_does_not_dispatch(monkeypatch):
    calls = install_dispatch_spy(monkeypatch)
    install_feeds(monkeypatch, {"Reuters": [entry("PPI rises more than expected")]})

    dispatched = asyncio.run(news.poll_once(first_pass=False))

    assert calls == []
    assert dispatched == []
    assert len(news._recent_store) == 1
    assert news._recent_store[0]["score"] == 3      # tier 2 → below ALERT_SCORE_MIN (4)


# ═════════════════════════════════════════════════════════════════════════════
# DELIVERY HONESTY vs DETECTION VISIBILITY — a total send failure is not marked
# delivered, but the DETECTED event is still surfaced (audit LC3).
# ═════════════════════════════════════════════════════════════════════════════
def test_failed_delivery_is_detected_but_not_delivered(monkeypatch):
    # Both channels down. DELIVERY honesty: dispatched stays False (never labelled
    # delivered). DETECTION visibility (LC3): the event cleared the gate, so it is
    # marked alert_eligible and STILL surfaces on the dashboard feed — a detected
    # exchange-hack must never vanish from every trader-facing surface just because
    # the push failed. (This overturns the old "hidden from feed" behaviour.)
    calls = install_dispatch_spy(monkeypatch, delivered=False)
    install_feeds(monkeypatch, {"Reuters": [entry(FIVE_A)]})

    asyncio.run(news.poll_once(first_pass=False))

    assert len(calls) == 1                                  # a send WAS attempted
    item = news._recent_store[0]
    assert item["dispatched"] is False                      # DELIVERY: not delivered
    assert item["alert_eligible"] is True                   # DETECTION: cleared the gate
    surfaced = news.get_recent_alerts(FIXED_NOW, within_minutes=180)
    assert len(surfaced) == 1                               # LC3: visible, not hidden
    assert surfaced[0]["headline"] == FIVE_A


def test_dispatch_returns_true_iff_a_channel_delivers(monkeypatch):
    item = {
        "headline": "Hot CPI: inflation surges past forecast",
        "source": "Reuters", "score": 5, "tier": 1,
        "direction": {"btc": "bearish", "xau": "bullish", "dxy": "bullish", "theme": "hot inflation"},
        "published_dhaka": FIXED_NOW, "seen_at": FIXED_NOW,
    }
    monkeypatch.setattr(news, "record_alert", lambda *a, **k: None)  # don't touch the real log

    async def ok(*a, **k):
        return True

    async def fail(*a, **k):
        return False

    monkeypatch.setattr(news, "send_telegram_message", ok)
    monkeypatch.setattr(news, "send_discord_alert", ok)
    assert asyncio.run(news.dispatch_breaking_alert(item)) is True     # both delivered

    monkeypatch.setattr(news, "send_discord_alert", fail)
    assert asyncio.run(news.dispatch_breaking_alert(item)) is True     # one delivered

    monkeypatch.setattr(news, "send_telegram_message", fail)
    assert asyncio.run(news.dispatch_breaking_alert(item)) is False    # both down


# ═════════════════════════════════════════════════════════════════════════════
# Directional-edge gate — an all-Mixed (generic) headline does NOT dispatch (§9)
# ═════════════════════════════════════════════════════════════════════════════
def test_all_mixed_direction_not_dispatched(monkeypatch):
    # A score-4 US-macro headline with NO directional lean (all Mixed) must not fire —
    # §9 forbids generic alerts. "US CPI data released today" is Tier-1/US (score 4) but
    # carries no hot/cool theme → direction is all-Mixed → suppressed.
    calls = install_dispatch_spy(monkeypatch)
    install_feeds(monkeypatch, {"Reuters": [entry("US CPI data released today")]})

    dispatched = asyncio.run(news.poll_once(first_pass=False))

    assert calls == []           # no directional edge → not dispatched
    assert dispatched == []
    assert len(news._recent_store) == 1   # still SEEN (seeded), just not alerted


def test_directional_headline_still_dispatches(monkeypatch):
    # A genuine directional US event still fires.
    calls = install_dispatch_spy(monkeypatch)
    install_feeds(monkeypatch, {"Reuters": [entry("US CPI surges, hotter than forecast")]})

    asyncio.run(news.poll_once(first_pass=False))

    assert len(calls) == 1       # hot inflation → BTC bearish / XAU bullish → dispatched


# ═════════════════════════════════════════════════════════════════════════════
# get_recent_alerts — dispatched only, within window, newest first
# ═════════════════════════════════════════════════════════════════════════════
def test_get_recent_alerts_filters_and_orders():
    news._recent_store[:] = [
        {"headline": "newest", "seen_at": FIXED_NOW - timedelta(minutes=1), "dispatched": True},
        {"headline": "older-in-window", "seen_at": FIXED_NOW - timedelta(minutes=5), "dispatched": True},
        {"headline": "out-of-window", "seen_at": FIXED_NOW - timedelta(minutes=120), "dispatched": True},
        {"headline": "seeded-not-alerted", "seen_at": FIXED_NOW - timedelta(minutes=2), "dispatched": False},
    ]

    out = news.get_recent_alerts(FIXED_NOW, within_minutes=60)

    # Only dispatched + in-window, newest first.
    assert [it["headline"] for it in out] == ["newest", "older-in-window"]


def test_get_recent_alerts_empty_when_nothing_dispatched():
    news._recent_store[:] = [
        {"headline": "seed", "seen_at": FIXED_NOW, "dispatched": False},
    ]
    assert news.get_recent_alerts(FIXED_NOW, within_minutes=180) == []


# ═════════════════════════════════════════════════════════════════════════════
# format_breaking_telegram — Type C render (pure, escaped, divergence-tagged)
# ═════════════════════════════════════════════════════════════════════════════
def test_format_breaking_telegram_has_core_fields_and_divergence():
    item = {
        "headline": "Hot CPI: inflation surges past forecast",
        "source": "Reuters",
        "score": 5,
        "tier": 1,
        "direction": {"btc": "bearish", "xau": "bullish", "dxy": "bullish", "theme": "hot inflation"},
        "published_dhaka": FIXED_NOW,
        "seen_at": FIXED_NOW,
    }
    text = news.format_breaking_telegram(item)
    assert "ATLAS BREAKING ALERT" in text
    assert "5/5" in text and "█" in text            # impact bar present
    assert "divergence" in text                     # BTC/XAU oppose → tagged
    assert "3rd candle" in text                     # the standing rule


def test_format_breaking_telegram_escapes_html():
    item = {
        "headline": "Fed & <markets> rally",
        "source": "Reuters",
        "score": 4,
        "tier": 1,
        "direction": {"btc": "bullish", "xau": "bullish", "dxy": "bearish", "theme": "rate cut"},
        "published_dhaka": FIXED_NOW,
        "seen_at": FIXED_NOW,
    }
    text = news.format_breaking_telegram(item)
    assert "&amp;" in text and "&lt;markets&gt;" in text
