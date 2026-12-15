"""Accuracy #10 — scored-headline log + news-score calibration."""
from datetime import datetime, timedelta

import pytz
from fastapi.testclient import TestClient

from src.engine import news_calibration as nc
from src.outputs import news_log

DHAKA = pytz.timezone("Asia/Dhaka")
T0 = DHAKA.localize(datetime(2026, 12, 15, 10, 0))
FLAT = {"btc": 0.10, "xau": 0.05}


def _preds(btc_path, step=5, stale_at=()):
    out = []
    for i, p in enumerate(btc_path):
        out.append({"ts": (T0 + timedelta(minutes=step * i)).isoformat(),
                    "btc": {"price": p, "stale": i in stale_at},
                    "xau": {"price": 4000.0, "stale": False}})
    return out


def _head(minute, score, btc_dir="mixed"):
    return {"seen_at": (T0 + timedelta(minutes=minute)).isoformat(), "score": score,
            "btc_dir": btc_dir, "xau_dir": "mixed"}


def test_price_at_nearest_within_tolerance():
    times, prices = [0.0, 300.0, 600.0], [1.0, 2.0, 3.0]
    assert nc.price_at(times, prices, 290, 120) == 2.0
    assert nc.price_at(times, prices, 1000, 120) is None
    assert nc.price_at([], [], 0, 10) is None


def test_grade_directional_hit_and_flat_xau():
    preds = _preds([100.0 + i for i in range(20)])        # BTC up 1/5min
    rows = nc.grade_headlines([_head(0, 5, "bullish")], preds, (30,), 5, FLAT)
    btc = next(r for r in rows if r["asset"] == "btc")
    assert btc["result"] == "hit" and btc["move"] > 5
    xau = next(r for r in rows if r["asset"] == "xau")
    assert xau["result"] is None and xau["abs_move"] == 0   # mixed → no direction graded


def test_bearish_call_on_rally_is_miss_and_stale_samples_skipped():
    preds = _preds([100.0 + i for i in range(20)], stale_at={0})
    rows = nc.grade_headlines([_head(5, 4, "bearish")], preds, (30,), 2, FLAT)
    assert next(r for r in rows if r["asset"] == "btc")["result"] == "miss"
    assert not [r for r in nc.grade_headlines([_head(0, 4)], preds, (30,), 2, FLAT)
                if r["asset"] == "btc"]   # the t0 sample is stale → unresolvable


def test_summary_vs_baseline():
    path = [100.0] * 30
    path[13] = 103.0                     # one spike 65 min in
    preds = _preds(path)
    rows = nc.grade_headlines([_head(35, 5)], preds, (30,), 2, FLAT)
    base = nc.baseline_abs_moves(preds, (30,), 2)
    summ = nc.summarize_news(rows, base, 30)
    s5 = summ["btc"]["30"]["by_score"]["5"]
    assert s5["n"] == 1 and s5["vs_base"] > 1 and s5["low_sample"]
    assert "score 5" in nc.format_news_report(summ, 1, 30)
    assert "No headline" in nc.format_news_report({}, 0, 30)


def test_record_headline_floor_and_roundtrip():
    low = {"score": 1, "seen_at": T0, "published_dhaka": T0}
    assert news_log.record_headline(low) is False
    item = {"score": 4, "tier": 1, "headline": "Fed cuts rates", "source": "Reuters",
            "direction": {"btc": "bullish", "xau": "bullish", "theme": "rate cut"},
            "seen_at": T0, "published_dhaka": T0 - timedelta(minutes=2), "alert_eligible": True}
    assert news_log.record_headline(item) is True
    got = news_log.read_headlines(T0 - timedelta(hours=1), T0 + timedelta(hours=1))
    assert len(got) == 1 and got[0]["btc_dir"] == "bullish" and got[0]["alert_eligible"]


def test_record_headline_never_raises(monkeypatch):
    monkeypatch.setattr(news_log, "NEWS_LOG_DIR", "/proc/definitely/not/writable")
    assert news_log.record_headline({"score": 5, "seen_at": T0}) is False


def test_api_endpoint(monkeypatch):
    from src.outputs import api
    monkeypatch.setattr(news_log, "build_news_report",
                        lambda now, days: {"days": days, "headlines": 0, "graded": 0, "summary": {}})
    app = api.create_app()
    app.state.testing = True
    with TestClient(app) as client:
        r = client.get("/api/news-calibration?days=500")
        assert r.status_code == 200 and r.json()["days"] == 90
