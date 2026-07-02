"""ATLAS — one place to configure logging for every entry point (audit S3).

The Telegram Bot API URL embeds the bot token (``…/bot<TOKEN>/sendMessage``), and
httpx logs each request URL at INFO by default — so an entry point that forgets to
quiet the ``httpx`` logger would leak the token to stderr/journald on every send. That
mitigation used to be copy-pasted per module (main.py, the telegram demo); a future
third entry point could forget it. Centralise it here so every launcher just calls
``configure_logging()`` and the secret can never reach the logs.
"""
from __future__ import annotations

import logging

_LOG_FORMAT = "%(asctime)s %(levelname)-7s %(name)s - %(message)s"


def configure_logging(level: int = logging.INFO) -> None:
    """Set up ATLAS logging + quiet the token-leaking ``httpx`` request logger (S3).

    Idempotent enough for repeated calls (basicConfig no-ops once configured; the httpx
    level is re-asserted). Every ATLAS entry point should call this instead of repeating
    the two lines.
    """
    logging.basicConfig(level=level, format=_LOG_FORMAT)
    # httpx logs each request URL at INFO; the Telegram URL embeds the bot token, so
    # keep httpx at WARNING so the secret never lands in the logs.
    logging.getLogger("httpx").setLevel(logging.WARNING)
