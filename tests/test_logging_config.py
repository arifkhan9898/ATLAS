"""Audit LOW S3 — the token-in-URL log mitigation is centralized + effective.

The Telegram Bot API URL embeds the bot token; httpx logs request URLs at INFO. A
single configure_logging() must quiet the httpx logger so no entry point can leak the
token by forgetting the two lines.
"""
import logging

from src.logging_config import configure_logging


def test_configure_logging_quiets_httpx(monkeypatch):
    # Start httpx noisy, then prove configure_logging pins it to WARNING (token-safe).
    logging.getLogger("httpx").setLevel(logging.INFO)
    configure_logging(logging.INFO)
    assert logging.getLogger("httpx").level == logging.WARNING


def test_configure_logging_is_idempotent_on_httpx():
    # Safe to call from multiple entry points — httpx stays quiet each time.
    configure_logging(logging.INFO)
    configure_logging(logging.INFO)
    assert logging.getLogger("httpx").level == logging.WARNING
