"""Accuracy #12 — the evening self-review digest."""
import asyncio
import json
from datetime import datetime, timedelta

import pytz

from src.outputs import review

DHAKA = pytz.timezone("Asia/Dhaka")


def test_stance_share_and_alert_counts():
    recs = [{"stance": "CAUTIOUS"}] * 3 + [{"stance": "AGGRESSIVE"}]
    share = review.stance_share(recs)
    assert share == {"AGGRESSIVE": 0.25, "CAUTIOUS": 0.75, "STANDDOWN": 0.0}
    assert review.stance_share([]) == {"AGGRESSIVE": 0.0, "CAUTIOUS": 0.0, "STANDDOWN": 0.0}
    alerts = [{"ts": "2026-12-15T09:00:00+06:00", "type": "BREAKING", "delivered": True},
              {"ts": "2026-12-15T10:00:00+06:00", "type": "BREAKING", "delivered": False},
              {"ts": "2026-12-14T10:00:00+06:00", "type": "PRE_EVENT", "delivered": True}]
    assert review.alert_counts(alerts, "2026-12-15") == {"BREAKING": 2, "_undelivered": 1}


def test_format_handles_empty_day():
    txt = review.format_evening_review("2026-12-15", {}, {}, {}, {"_undelivered": 0}, 0, 14)
    assert "No predictions were logged today" in txt and "ALERTS SENT</b>\nNone" in txt


def test_format_shows_hit_rates_and_baseline():
    stats = {"n": 10, "hits": 6, "misses": 3, "flats": 1, "hit_rate": 0.667,
             "mean_edge_pct": 0.12, "low_sample": True}
    summ = {"btc": {"60": {"all": stats, "baseline_long_hit_rate": 0.55},
                    "session": {"all": stats}}}
    txt = review.format_evening_review("2026-12-15", summ, summ,
                                       {"AGGRESSIVE": 0.1, "CAUTIOUS": 0.8, "STANDDOWN": 0.1},
                                       {"BREAKING": 2, "_undelivered": 1}, 50, 14)
    assert "67% (6/9)" in txt and "always-long 55%" in txt and "beating it" in txt
    assert "Cautious 80%" in txt and "Breaking 2" in txt and "failed to deliver" in txt
    assert "<b>XAU</b>  +1h no graded calls" in txt


def test_build_review_reads_logs(tmp_path, monkeypatch):
    now = DHAKA.localize(datetime(2026, 12, 15, 23, 40))
    monkeypatch.setattr("src.outputs.outcome_log.OUTCOME_LOG_DIR", str(tmp_path), raising=False)
    recs = []
    for i in range(30):
        t = now - timedelta(hours=10) + timedelta(minutes=5 * i)
        recs.append({"ts": t.isoformat(), "stance": "CAUTIOUS", "session_name": "London Open",
                     "weekend": False,
                     "btc": {"bias": "BULLISH", "strength": 70, "price": 100.0 + i, "stale": False},
                     "xau": {"bias": "NEUTRAL", "strength": 5, "price": 4000.0, "stale": False}})
    monkeypatch.setattr("src.outputs.outcome_log.read_predictions", lambda a, b: recs)
    monkeypatch.setattr("src.outputs.alert_log.read_alerts", lambda limit=None: [])
    from src.outputs.message_design import to_telegram
    txt = to_telegram(review.build_evening_review(now))
    assert "EVENING REVIEW" in txt and "15 Dec 2026" in txt and "Cautious 100%" in txt
    assert "<b>BTC</b>  +1h" in txt and "%" in txt


def test_send_never_raises(monkeypatch):
    def boom(now):
        raise RuntimeError("x")
    monkeypatch.setattr(review, "build_evening_review", boom)
    assert asyncio.run(review.send_evening_review()) is False
