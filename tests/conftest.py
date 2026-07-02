"""Shared pytest fixtures / test-isolation for the ATLAS suite."""
import pytest

from src.collectors import news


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
