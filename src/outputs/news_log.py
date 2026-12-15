"""ATLAS — scored-headline log + news calibration report (accuracy #10).

``record_headline`` appends one line per fresh scored headline (score ≥
NEWS_LOG_MIN_SCORE) to ``data/news_scored/YYYY-MM.jsonl`` — failure-isolated, never on
the alert path. ``build_news_report`` pairs the log with the outcome log's prices
(pure ``src.engine.news_calibration``). CLI: ``python -m src.outputs.news_log [days]``.
"""
from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytz

from config.settings import (
    DHAKA_TZ,
    NEWS_CAL_HORIZONS,
    NEWS_CAL_MATCH_TOLERANCE_MINUTES,
    NEWS_CAL_REPORT_DAYS,
    NEWS_LOG_DIR,
    NEWS_LOG_MIN_SCORE,
    OUTCOME_MIN_SAMPLES,
)
from src.engine.news_calibration import (
    baseline_abs_moves,
    format_news_report,
    grade_headlines,
    summarize_news,
)

logger = logging.getLogger(__name__)


def _month_path(when: datetime) -> Path:
    return Path(NEWS_LOG_DIR) / f"{when:%Y-%m}.jsonl"


def headline_record(item: dict) -> dict | None:
    """The logged shape of a news-store item, or None below the score floor. Pure."""
    if (item.get("score") or 0) < NEWS_LOG_MIN_SCORE:
        return None
    direction = item.get("direction") or {}
    seen = item.get("seen_at")
    pub = item.get("published_dhaka")
    return {
        "ts": pub.isoformat() if isinstance(pub, datetime) else pub,
        "seen_at": seen.isoformat() if isinstance(seen, datetime) else seen,
        "headline": item.get("headline"),
        "source": item.get("source"),
        "score": item.get("score"),
        "tier": item.get("tier"),
        "btc_dir": direction.get("btc", "mixed"),
        "xau_dir": direction.get("xau", "mixed"),
        "theme": direction.get("theme"),
        "alert_eligible": bool(item.get("alert_eligible")),
    }


def record_headline(item: dict) -> bool:
    """Append one scored headline. NEVER raises; False when skipped or on error."""
    try:
        rec = headline_record(item)
        if rec is None:
            return False
        when = item.get("seen_at") or datetime.now(pytz.timezone(DHAKA_TZ))
        path = _month_path(when)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return True
    except Exception as exc:  # noqa: BLE001 — measurement must never touch the alert path
        logger.warning("news_log: could not record headline (%r)", exc)
        return False


def read_headlines(since: datetime, until: datetime) -> list[dict]:
    """Logged headlines with since <= seen_at <= until. ``[]`` on error."""
    rows: list[dict] = []
    try:
        month = since.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        while month <= until:
            path = _month_path(month)
            if path.exists():
                for line in path.read_text(encoding="utf-8").splitlines():
                    try:
                        rec = json.loads(line)
                        ts = datetime.fromisoformat(rec.get("seen_at") or rec["ts"])
                    except (ValueError, KeyError, TypeError):
                        continue
                    if since <= ts <= until:
                        rows.append(rec)
            month = (month + timedelta(days=32)).replace(day=1)
    except Exception as exc:  # noqa: BLE001
        logger.warning("news_log: could not read headlines (%r)", exc)
    return rows


def build_news_report(now: datetime, days: int = NEWS_CAL_REPORT_DAYS) -> dict:
    """Grade the last ``days`` of headlines against the outcome log's prices."""
    from src.outputs.outcome_log import FLAT_PCT, read_predictions

    since = now - timedelta(days=days)
    headlines = read_headlines(since, now)
    preds = read_predictions(since, now + timedelta(hours=2))
    rows = grade_headlines(headlines, preds, NEWS_CAL_HORIZONS,
                           NEWS_CAL_MATCH_TOLERANCE_MINUTES, FLAT_PCT)
    base = baseline_abs_moves(preds, NEWS_CAL_HORIZONS, NEWS_CAL_MATCH_TOLERANCE_MINUTES)
    return {"days": days, "headlines": len(headlines), "graded": len(rows),
            "summary": summarize_news(rows, base, OUTCOME_MIN_SAMPLES)}


def main(argv: list[str]) -> None:  # pragma: no cover — thin CLI
    days = int(argv[1]) if len(argv) > 1 else NEWS_CAL_REPORT_DAYS
    report = build_news_report(datetime.now(pytz.timezone(DHAKA_TZ)), days)
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    print(format_news_report(report["summary"], report["headlines"], days))


if __name__ == "__main__":  # pragma: no cover
    main(sys.argv)
