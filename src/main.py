"""ATLAS — the orchestrator entry point (Session 7).

Running ``python -m src.main`` starts the WHOLE service in ONE process, ONE event
loop: the FastAPI + WebSocket server PLUS every background task (price WebSocket,
breaking-news poll, calendar refresh, 06:00 morning brief). All lifecycle ordering
and clean shutdown live in the api.py lifespan (CLAUDE.md §11) — this launcher just
points uvicorn at the served app and lets the lifespan do the orchestration.

ATLAS never executes trades (CLAUDE.md §2). This serves *advice* only.

Endpoints once running (default http://127.0.0.1:8000):
    GET /api/state   — the full §5 AtlasState as JSON
    GET /api/health  — operational truth (prices, calendar source, feed health)
    WS  /ws          — the dashboard heartbeat (state on connect + every rebuild)

Ctrl-C → graceful shutdown via the lifespan (tasks cancelled, scheduler stopped,
collector closed — no traceback spew).
"""
from __future__ import annotations

import logging
import sys

from config.settings import API_HOST, API_PORT

logger = logging.getLogger(__name__)


def main() -> None:
    """Configure logging, then run uvicorn against the api app (blocks until Ctrl-C)."""
    # Dhaka copy / arrows / box-drawing in log lines are UTF-8 — make Windows
    # consoles safe (stdout AND stderr, since logs go to stderr).
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s - %(message)s",
    )
    # httpx logs each request URL at INFO; the Telegram URL embeds the bot token, so
    # quiet httpx to keep the secret out of logs (mirrors telegram.py / news.py).
    logging.getLogger("httpx").setLevel(logging.WARNING)

    logger.info("ATLAS service starting on http://%s:%d", API_HOST, API_PORT)

    import uvicorn

    # Import string (not the app object) so uvicorn owns the event loop and drives the
    # lifespan startup/shutdown; Ctrl-C triggers the lifespan's graceful shutdown path.
    uvicorn.run(
        "src.outputs.api:app",
        host=API_HOST,
        port=API_PORT,
        log_level="info",
    )


if __name__ == "__main__":  # pragma: no cover
    try:
        main()
    except KeyboardInterrupt:
        pass
