"""ATLAS — evening review digest (accuracy #12).

Once a day (EVENING_REVIEW_HOUR:MINUTE Dhaka) ATLAS reports on ITSELF: how today's
directional calls actually did (graded from the outcome log), how long each stance
held, and which alerts went out. A trader who only sees confident calls never learns
when to discount them — this is the feedback loop, in the same channels as the calls.

LAYER A (pure): ``stance_share``, ``alert_counts``, ``format_evening_review``.
LAYER B: ``send_evening_review`` gathers the inputs, sends to Telegram + Discord,
records the send (never raises); ``schedule_evening_review`` arms the cron job.
"""
from __future__ import annotations

import logging
from collections import Counter
from datetime import datetime, timedelta

import pytz

from config.settings import (
    DHAKA_TZ,
    EVENING_REVIEW_HOUR,
    EVENING_REVIEW_MINUTE,
    EVENING_REVIEW_ROLLING_DAYS,
    OUTCOME_MATCH_TOLERANCE_MINUTES,
    OUTCOME_MIN_SAMPLES,
    OUTCOME_SAMPLE_MINUTES,
    OUTCOME_STRENGTH_BANDS,
)

logger = logging.getLogger(__name__)

_STANCES = ("AGGRESSIVE", "CAUTIOUS", "STANDDOWN")
_NAMES = {"btc": "BTC", "xau": "XAU"}


# ═════════════════════════════════════════════════════════════════════════════
# LAYER A — pure
# ═════════════════════════════════════════════════════════════════════════════
def stance_share(records: list[dict]) -> dict:
    """Fraction of logged samples spent in each stance (records are evenly spaced)."""
    counts = Counter(r.get("stance") for r in records if r.get("stance") in _STANCES)
    total = sum(counts.values())
    return {s: (round(counts[s] / total, 3) if total else 0.0) for s in _STANCES}


def alert_counts(alerts: list[dict], day: str) -> dict:
    """{type: n} for alerts stamped on ``day`` (YYYY-MM-DD, Dhaka) + undelivered count."""
    today = [a for a in alerts if str(a.get("ts", "")).startswith(day)]
    out = dict(Counter(a.get("type", "?") for a in today))
    out["_undelivered"] = sum(1 for a in today if a.get("delivered") is False)
    return out


def _hit_line(label: str, stats: dict | None) -> str:
    if not stats or not stats.get("n"):
        return f"{label}: no graded calls"
    hr = stats.get("hit_rate")
    hr_txt = "—" if hr is None else f"{hr * 100:.0f}%"
    edge = stats.get("mean_edge_pct")
    edge_txt = "" if edge is None else f", edge {edge:+.2f}%"
    low = " (small sample)" if stats.get("low_sample") else ""
    return f"{label}: {stats['hits']}/{stats['hits'] + stats['misses']} right = {hr_txt}{edge_txt}{low}"


def format_evening_review(
    day: str,
    today_summary: dict,
    rolling_summary: dict,
    share: dict,
    alerts: dict,
    n_records: int,
    rolling_days: int,
) -> str:
    """The digest (Telegram HTML; the Discord mirror strips the tags)."""
    lines = [f"🌙 <b>ATLAS evening review — {day}</b>", ""]
    if n_records == 0:
        lines.append("No predictions were logged today (service down or just started).")
    else:
        lines.append(
            "<b>Stance time:</b> "
            + " · ".join(f"{s.title()} {share.get(s, 0) * 100:.0f}%" for s in _STANCES)
        )
        lines.append("")
        lines.append("<b>Today's calls</b> (bias direction vs the price move)")
        for asset in ("btc", "xau"):
            by_h = today_summary.get(asset) or {}
            lines.append(f"• {_NAMES[asset]} " + _hit_line("+1h", (by_h.get("60") or {}).get("all")))
            lines.append(f"  {_NAMES[asset]} " + _hit_line("to session end",
                                                         (by_h.get("session") or {}).get("all")))
    lines.append("")
    lines.append(f"<b>Last {rolling_days} days, +1h</b>")
    for asset in ("btc", "xau"):
        block = (rolling_summary.get(asset) or {}).get("60") or {}
        base = block.get("baseline_long_hit_rate")
        base_txt = "" if base is None else f" · always-long {base * 100:.0f}%"
        lines.append(f"• {_NAMES[asset]} " + _hit_line("bias", block.get("all")) + base_txt)
    lines.append("")
    sent = {k: v for k, v in alerts.items() if not k.startswith("_")}
    if sent:
        lines.append("<b>Alerts sent:</b> " + ", ".join(f"{k.lower().replace('_', ' ')} {v}"
                                                         for k, v in sorted(sent.items())))
    else:
        lines.append("<b>Alerts sent:</b> none")
    if alerts.get("_undelivered"):
        lines.append(f"⚠ {alerts['_undelivered']} alert(s) failed to deliver on every channel")
    lines.append("")
    lines.append("<i>A hit rate near the always-long line means the bias added nothing today.</i>")
    return "\n".join(lines)


# ═════════════════════════════════════════════════════════════════════════════
# LAYER B — gather, send, schedule
# ═════════════════════════════════════════════════════════════════════════════
def build_evening_review(now: datetime) -> str:
    """Gather today's + rolling inputs from the local logs and render the digest."""
    from src.engine.outcomes import grade_records, summarize
    from src.outputs.alert_log import read_alerts
    from src.outputs.outcome_log import FLAT_PCT, HORIZONS, read_predictions

    tz = pytz.timezone(DHAKA_TZ)
    local = now.astimezone(tz)
    day_start = local.replace(hour=0, minute=0, second=0, microsecond=0)
    day = f"{local:%Y-%m-%d}"

    def graded(records: list[dict]) -> dict:
        rows = grade_records(records, HORIZONS, FLAT_PCT,
                             OUTCOME_MATCH_TOLERANCE_MINUTES, OUTCOME_SAMPLE_MINUTES)
        return summarize(rows, OUTCOME_STRENGTH_BANDS, OUTCOME_MIN_SAMPLES)

    today = read_predictions(day_start, local)
    rolling = read_predictions(local - timedelta(days=EVENING_REVIEW_ROLLING_DAYS), local)
    return format_evening_review(
        day, graded(today), graded(rolling), stance_share(today),
        alert_counts(read_alerts(), day), len(today), EVENING_REVIEW_ROLLING_DAYS,
    )


async def send_evening_review() -> bool:
    """Build + send the review to Telegram and Discord; record it. Never raises."""
    from src.outputs.alert_log import record_alert
    from src.outputs.discord import send_discord_message
    from src.outputs.telegram import _html_to_plain, send_telegram_message

    try:
        text = build_evening_review(datetime.now(pytz.timezone(DHAKA_TZ)))
        tg_ok = await send_telegram_message(text, label="evening review")
        dc_ok = await send_discord_message(_html_to_plain(text))
        record_alert({"type": "EVENING_REVIEW", "delivered": tg_ok or dc_ok,
                      "channels": {"telegram": tg_ok, "discord": dc_ok}})
        return tg_ok or dc_ok
    except Exception as exc:  # noqa: BLE001 — a report must never take the service down
        logger.warning("evening review failed (%r)", exc)
        return False


def schedule_evening_review(scheduler):
    """Arm the daily evening review on the shared scheduler."""
    from apscheduler.triggers.cron import CronTrigger

    scheduler.add_job(
        send_evening_review,
        trigger=CronTrigger(hour=EVENING_REVIEW_HOUR, minute=EVENING_REVIEW_MINUTE,
                            timezone=pytz.timezone(DHAKA_TZ)),
        id="atlas_evening_review", name="ATLAS Evening Review",
        replace_existing=True, misfire_grace_time=1800,
    )
    return scheduler
