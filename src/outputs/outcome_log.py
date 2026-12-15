"""ATLAS — prediction log + accuracy report (I/O around the pure src/engine/outcomes.py).

Every OUTCOME_SAMPLE_MINUTES the api rebuild loop calls ``maybe_record_prediction``:
one JSONL line per sample in ``data/outcomes/YYYY-MM.jsonl`` (monthly files keep
reads bounded and old months easy to archive). ``build_outcome_report`` reads the
last N days and grades them.

Failure-isolated like alert_log (CLAUDE.md §11): a write/read error is logged and
swallowed — outcome tracking OBSERVES the system and is never on the decision path.

CLI:  python -m src.outputs.outcome_log [days]
"""
from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytz

from config.settings import (
    BTC_SYMBOL,
    DHAKA_TZ,
    OUTCOME_FLAT_PCT_BY_SYMBOL,
    OUTCOME_HORIZONS_MIN,
    OUTCOME_LOG_DIR,
    OUTCOME_MATCH_TOLERANCE_MINUTES,
    OUTCOME_MIN_SAMPLES,
    OUTCOME_REPORT_DAYS,
    OUTCOME_SAMPLE_MINUTES,
    OUTCOME_STRENGTH_BANDS,
    XAU_SYMBOL,
)
from src.engine.outcomes import build_prediction_record, format_report, grade_records, summarize

logger = logging.getLogger(__name__)

HORIZONS = (*OUTCOME_HORIZONS_MIN, "session")
FLAT_PCT = {"btc": OUTCOME_FLAT_PCT_BY_SYMBOL[BTC_SYMBOL],
            "xau": OUTCOME_FLAT_PCT_BY_SYMBOL[XAU_SYMBOL]}


def _now_dhaka() -> datetime:
    return datetime.now(pytz.timezone(DHAKA_TZ))


def sample_bucket(now: datetime) -> str:
    """The OUTCOME_SAMPLE_MINUTES slot ``now`` falls in (one record per slot)."""
    minute = now.minute - now.minute % OUTCOME_SAMPLE_MINUTES
    return now.replace(minute=minute, second=0, microsecond=0).isoformat()


def _month_path(when: datetime) -> Path:
    return Path(OUTCOME_LOG_DIR) / f"{when:%Y-%m}.jsonl"


def record_prediction(record: dict) -> bool:
    """Append one prediction record. NEVER raises; True if written."""
    try:
        path = _month_path(datetime.fromisoformat(record["ts"]))
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
        return True
    except Exception as exc:  # noqa: BLE001 — observation must never break the loop
        logger.warning("outcome_log: could not record prediction (%r) — ignored", exc)
        return False


def maybe_record_prediction(state: dict, now: datetime, last_bucket: str | None) -> str | None:
    """Record once per sample slot; return the bucket to remember (unchanged if skipped)."""
    bucket = sample_bucket(now)
    if bucket == last_bucket:
        return last_bucket
    record = build_prediction_record(state, now)
    if record is None:
        return last_bucket          # cold start — try again next cycle
    return bucket if record_prediction(record) else last_bucket


def read_predictions(since: datetime, until: datetime) -> list[dict]:
    """All records with since <= ts <= until across the monthly files. ``[]`` on error."""
    rows: list[dict] = []
    try:
        month = since.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        while month <= until:
            path = _month_path(month)
            if path.exists():
                with path.open(encoding="utf-8") as f:
                    for line in f:
                        if not line.strip():
                            continue
                        try:
                            rec = json.loads(line)
                            ts = datetime.fromisoformat(rec["ts"])
                        except (ValueError, KeyError, TypeError):
                            continue    # one corrupt line never sinks the report
                        if since <= ts <= until:
                            rows.append(rec)
            month = (month + timedelta(days=32)).replace(day=1)
    except Exception as exc:  # noqa: BLE001
        logger.warning("outcome_log: could not read predictions (%r)", exc)
    return rows


def build_outcome_report(now: datetime, days: int = OUTCOME_REPORT_DAYS) -> dict:
    """Grade the last ``days`` of predictions → {"days", "records", "summary"}."""
    records = read_predictions(now - timedelta(days=days), now)
    rows = grade_records(records, HORIZONS, FLAT_PCT,
                         OUTCOME_MATCH_TOLERANCE_MINUTES, OUTCOME_SAMPLE_MINUTES)
    return {
        "days": days,
        "records": len(records),
        "graded": len(rows),
        "summary": summarize(rows, OUTCOME_STRENGTH_BANDS, OUTCOME_MIN_SAMPLES),
    }


def main(argv: list[str]) -> None:  # pragma: no cover — thin CLI
    days = int(argv[1]) if len(argv) > 1 else OUTCOME_REPORT_DAYS
    report = build_outcome_report(_now_dhaka(), days)
    for stream in (sys.stdout,):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    print(format_report(report["summary"], report["records"], days))


if __name__ == "__main__":  # pragma: no cover
    main(sys.argv)
