"""ATLAS — evening review digest (accuracy #12).

Once a day (EVENING_REVIEW_HOUR:MINUTE Dhaka) ATLAS reports on ITSELF: how today's
directional calls actually did (graded from the outcome log), how long each stance
held, and which alerts went out. A trader who only sees confident calls never learns
when to discount them — this is the feedback loop, in the same channels as the calls.

LAYER A (pure): ``stance_share``, ``alert_counts``, ``build_evening_review_card``
(→ Telegram HTML via ``format_evening_review``, Discord embed via ``to_discord``).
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


def _hit_text(stats: dict | None) -> str:
    """``61% (22/36) · edge +0.08%`` — or ``no graded calls``."""
    if not stats or not stats.get("n"):
        return "no graded calls"
    hr = stats.get("hit_rate")
    decided = stats["hits"] + stats["misses"]
    text = ("—" if hr is None else f"{hr * 100:.0f}%") + f" ({stats['hits']}/{decided})"
    edge = stats.get("mean_edge_pct")
    if edge is not None:
        text += f" · edge {edge:+.2f}%"
    if stats.get("low_sample"):
        text += " · small sample"
    return text


def build_evening_review_card(
    day: str,
    today_summary: dict,
    rolling_summary: dict,
    share: dict,
    alerts: dict,
    n_records: int,
    rolling_days: int,
    journal: dict | None = None,
) -> dict:
    """The evening review as an ATLAS card (rendered for Telegram and Discord).

    ``journal`` = journal_log.today_stats(): the trader's own trades today, shown
    only when any were opened or closed (no empty section on a no-trade day)."""
    from src.outputs.message_design import STANCE_DOT, card

    try:
        headline = datetime.strptime(day, "%Y-%m-%d").strftime("%A · %d %b %Y")
    except ValueError:
        headline = day
    sections = []
    if n_records == 0:
        sections.append((None, ["No predictions were logged today (service down or just started)."]))
    else:
        sections.append(("⏱ STANCE TIME", ["  ·  ".join(
            f"{STANCE_DOT[s]} {s.title()} {share.get(s, 0) * 100:.0f}%" for s in _STANCES)]))
        calls = []
        for asset in ("btc", "xau"):
            by_h = today_summary.get(asset) or {}
            calls.append(f"**{_NAMES[asset]}**  +1h {_hit_text((by_h.get('60') or {}).get('all'))}")
            calls.append(f"      to session end {_hit_text((by_h.get('session') or {}).get('all'))}")
        sections.append(("🎯 TODAY'S CALLS — bias direction vs the move", calls))
    rolling = []
    for asset in ("btc", "xau"):
        block = (rolling_summary.get(asset) or {}).get("60") or {}
        stats = block.get("all")
        line = f"**{_NAMES[asset]}**  {_hit_text(stats)}"
        base = block.get("baseline_long_hit_rate")
        hr = (stats or {}).get("hit_rate")
        if base is not None:
            line += f" · vs always-long {base * 100:.0f}%"
            if hr is not None:
                line += "  ✅ beating it" if hr > base else "  ⚠️ not beating it"
        rolling.append(line)
    sections.append((f"📈 LAST {rolling_days} DAYS · +1h", rolling))
    sent = {k: v for k, v in alerts.items() if not k.startswith("_")}
    alert_lines = ([" · ".join(f"{k.replace('_', ' ').title()} {v}" for k, v in sorted(sent.items()))]
                   if sent else ["None"])
    if alerts.get("_undelivered"):
        alert_lines.append(f"⚠️ {alerts['_undelivered']} alert(s) failed to deliver on every channel")
    sections.append(("🔔 ALERTS SENT", alert_lines))
    if journal and (journal.get("opened") or journal.get("closed")):
        from src.engine.journal import stats_text

        s = journal.get("summary") or {}
        jl = [f"Opened {journal.get('opened', 0)} · closed {len(journal.get('closed') or [])}"
              f" · still open {journal.get('still_open', 0)}"]
        if journal.get("closed"):
            jl.append(stats_text(s.get("all")))
            al = s.get("by_alignment") or {}
            for key, label in (("with", "✅ With bias"), ("against", "⚠️ Against bias")):
                if key in al:
                    jl.append(f"{label}: {stats_text(al[key])}")
        sections.append(("📒 YOUR TRADES TODAY", jl))
    return card(
        "🌙", "EVENING REVIEW", "info", headline,
        sections=sections,
        action=["Where the bias isn't beating always-long, trade it at reduced conviction."],
        time=datetime.now(pytz.timezone(DHAKA_TZ)),
    )


def format_evening_review(
    day: str,
    today_summary: dict,
    rolling_summary: dict,
    share: dict,
    alerts: dict,
    n_records: int,
    rolling_days: int,
) -> str:
    """Telegram HTML of the evening review card."""
    from src.outputs.message_design import to_telegram

    return to_telegram(build_evening_review_card(day, today_summary, rolling_summary, share,
                                                 alerts, n_records, rolling_days))


# ═════════════════════════════════════════════════════════════════════════════
# LAYER B — gather, send, schedule
# ═════════════════════════════════════════════════════════════════════════════
def build_evening_review(now: datetime) -> dict:
    """Gather today's + rolling inputs from the local logs → the review card."""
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
    return build_evening_review_card(
        day, graded(today), graded(rolling), stance_share(today),
        alert_counts(read_alerts(), day), len(today), EVENING_REVIEW_ROLLING_DAYS,
        journal=_journal_today(local),
    )


def _journal_today(now: datetime) -> dict | None:
    """Today's journal stats; None if the journal can't be read (never breaks the review)."""
    try:
        from src.outputs.journal_log import today_stats

        return today_stats(now)
    except Exception as exc:  # noqa: BLE001
        logger.warning("evening review: journal unavailable (%r)", exc)
        return None


async def send_evening_review() -> bool:
    """Build + send the review to Telegram and Discord; record it. Never raises."""
    from src.outputs.alert_log import record_alert
    from src.outputs.discord import send_discord_message
    from src.outputs.message_design import to_discord, to_telegram
    from src.outputs.telegram import send_telegram_message

    try:
        review = build_evening_review(datetime.now(pytz.timezone(DHAKA_TZ)))
        tg_ok = await send_telegram_message(to_telegram(review), label="evening review")
        dc_ok = await send_discord_message(to_discord(review))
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
