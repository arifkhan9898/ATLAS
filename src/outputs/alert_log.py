"""ATLAS — persistent alert log store (append-only JSONL history).

Every alert ATLAS SENDS — breaking-news (Type C), Morning Brief (Type A), Pre-Event
(Type B) — is appended here as one JSON line, giving a durable record of what fired
and whether it was actually delivered. The in-memory news store is TTL-bounded and
lost on restart; this survives.

DESIGN (CLAUDE.md §11): ADDITIVE and fully failure-isolated. ``record_alert`` NEVER
raises and never blocks a send — a logging problem must not stop an alert. Readers
return ``[]`` / empty summaries on any error. Nothing here is on the alert-decision
path; it only observes.
"""
from __future__ import annotations

import json
import logging
from collections import Counter
from datetime import datetime
from pathlib import Path

import pytz

from config.settings import ALERT_LOG_MAX_BYTES, ALERT_LOG_PATH, DHAKA_TZ

logger = logging.getLogger(__name__)


def _now_dhaka() -> datetime:
    """Current Dhaka-aware time (CLAUDE.md §2 — always tz-aware)."""
    return datetime.now(pytz.timezone(DHAKA_TZ))


def _backup_path(path: Path) -> Path:
    """The single rotation backup (``…jsonl`` → ``…jsonl.1``)."""
    return path.with_name(path.name + ".1")


def _rotate_if_needed(path: Path) -> None:
    """Roll the log to a single ``.1`` backup once it exceeds ALERT_LOG_MAX_BYTES (P4).

    Bounds disk to ~2× the cap (current + one backup) instead of growing forever, and
    keeps whole-file reads bounded. Failure-isolated — a rotation error is swallowed so
    a send is never affected.
    """
    try:
        if path.exists() and path.stat().st_size > ALERT_LOG_MAX_BYTES:
            backup = _backup_path(path)
            if backup.exists():
                backup.unlink()          # keep only ONE backup
            path.rename(backup)          # next append starts a fresh current file
    except Exception as exc:  # noqa: BLE001 — rotation must never break the alert path
        logger.warning("alert_log: rotation failed (%r) — ignored", exc)


def record_alert(record: dict) -> None:
    """Append one alert record (+ a Dhaka-aware ``ts``) to the JSONL log. NEVER raises.

    The caller supplies the type-specific fields (type / delivered / headline / …);
    this stamps the time and writes one line, then rotates the file if it has grown
    past the size cap (P4). Any failure (unwritable path, disk error) is logged and
    swallowed so the alert path is never affected.
    """
    try:
        rec = {"ts": _now_dhaka().isoformat(), **record}
        path = Path(ALERT_LOG_PATH)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        _rotate_if_needed(path)
    except Exception as exc:  # noqa: BLE001 — logging must never break the alert path
        logger.warning("alert_log: could not record alert (%r) — ignored", exc)


def read_alerts(limit: int | None = None) -> list[dict]:
    """Read the log oldest→newest across one rotation; last ``limit`` if given.

    Reads the ``.1`` backup (older) then the current file (newer) so a recent rotation
    doesn't drop history, and the total is bounded (~2× the cap). ``[]``-on-error.
    """
    try:
        path = Path(ALERT_LOG_PATH)
        rows: list[dict] = []
        for p in (_backup_path(path), path):   # oldest first, then current
            if not p.exists():
                continue
            with p.open(encoding="utf-8") as f:
                rows.extend(json.loads(line) for line in f if line.strip())
        return rows[-limit:] if limit else rows
    except Exception as exc:  # noqa: BLE001
        logger.warning("alert_log: could not read log (%r)", exc)
        return []


def alert_log_summary() -> dict:
    """Aggregate the log: total, counts by type, delivered vs failed."""
    rows = read_alerts()
    by_type = Counter(r.get("type", "?") for r in rows)
    delivered = sum(1 for r in rows if r.get("delivered"))
    return {
        "total": len(rows),
        "by_type": dict(by_type),
        "delivered": delivered,
        "failed": len(rows) - delivered,
    }
