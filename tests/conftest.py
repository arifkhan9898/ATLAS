"""Shared pytest fixtures / test-isolation for the ATLAS suite."""
import pytest

from src.collectors import news
from src.outputs import news_log, telegram


@pytest.fixture(autouse=True)
def _isolate_pre_event_store(tmp_path, monkeypatch):
    """Point the persistent pre-event dedup store (A6/LC5) at a per-test tmp file, so a
    test that sends a pre-event warning never writes to the real data/ store or leaks
    warned ids into another test."""
    monkeypatch.setattr(
        telegram, "SENT_PRE_EVENTS_PATH", str(tmp_path / "sent_pre_events.json")
    )


@pytest.fixture(autouse=True)
def _reset_news_feed_backoff():
    """Clear the per-feed backoff state (audit P3) before AND after every test.

    The cooldown/streak dicts are module globals; without this, a feed a test drives
    to "down" would stay in cooldown and be skipped by a later test polling the same
    feed name. Keeps the P3 backoff invisible to every test that doesn't assert it.
    """
    news._reset_feed_backoff()
    yield
    news._reset_feed_backoff()


@pytest.fixture(autouse=True)
def _isolate_news_log(tmp_path, monkeypatch):
    """Scored-headline log (accuracy #10) → per-test tmp dir, never the real data/."""
    monkeypatch.setattr(news_log, "NEWS_LOG_DIR", str(tmp_path / "news_scored"))


@pytest.fixture(autouse=True)
def _isolate_journal(tmp_path, monkeypatch):
    """Trade journal → per-test tmp file, never the real data/journal."""
    from src.outputs import journal_log

    monkeypatch.setattr(journal_log, "JOURNAL_PATH", str(tmp_path / "journal" / "trades.jsonl"))
