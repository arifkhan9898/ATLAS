"""Trade journal — parsing, maths, replay, report, actions, Telegram commands, API."""
import asyncio
import json
from datetime import datetime, timedelta

import pytz

from src.engine import journal as j
from src.outputs import journal_log, telegram_commands as tc
from src.outputs.message_design import to_telegram

DHAKA = pytz.timezone("Asia/Dhaka")
T = DHAKA.localize(datetime(2026, 12, 16, 17, 40))


def _state(btc_bias="BULLISH", stance="CAUTIOUS", btc_stale=False):
    return {"stance": stance, "stance_reason": "reason", "session_name": "London Core",
            "session_quality": "GREEN", "news_risk_level": "LOW", "btc_bias": btc_bias,
            "btc_bias_strength": 64, "xau_bias": "NEUTRAL", "xau_bias_strength": 5,
            "aggressive_checklist": {"met": 5, "total": 7}, "standdown_active": stance == "STANDDOWN",
            "btc": {"price": 100000.0, "is_stale": btc_stale}, "xau": {"price": 4000.0, "is_stale": False}}


# ── parsing ──────────────────────────────────────────────────────────────────
def test_parse_open_with_price_stops_and_note():
    c = j.parse_command("/long@AtlasBot BTC 97,250 sl 96800 tp 98500 breakout retest")
    assert c == {"cmd": "open", "side": "long", "asset": "btc", "entry": 97250.0,
                 "sl": 96800.0, "tp": 98500.0, "note": "breakout retest"}
    c = j.parse_command("/short gold sl 4025")
    assert c["asset"] == "xau" and c["entry"] is None and c["sl"] == 4025.0


def test_parse_close_variants_and_errors():
    assert j.parse_command("/close #3 97800 done")["id"] == 3
    c = j.parse_command("/close 3 97800")
    assert c["id"] == 3 and c["exit"] == 97800.0
    c = j.parse_command("/close 97800")
    assert c["id"] is None and c["exit"] == 97800.0
    assert j.parse_command("/close xau")["asset"] == "xau"
    assert j.parse_command("/long eth 3000")["cmd"] == "error"
    assert j.parse_command("/foo")["cmd"] == "error"
    assert j.parse_command("hello")["cmd"] == "ignore"
    assert j.parse_command("/cancel #4") == {"cmd": "cancel", "id": 4}
    assert j.parse_command("/journal 7") == {"cmd": "journal", "days": 7}


# ── maths ────────────────────────────────────────────────────────────────────
def test_alignment_and_metrics():
    assert j.alignment("long", "BULLISH") == "with"
    assert j.alignment("short", "BULLISH") == "against"
    assert j.alignment("short", "NEUTRAL") == "neutral"
    m = j.trade_metrics("long", 100.0, 103.0, 98.0, 0.02)
    assert m == {"pnl_pct": 3.0, "r": 1.5, "result": "win"}
    m = j.trade_metrics("short", 100.0, 101.0, 102.0, 0.02)
    assert m["pnl_pct"] == -1.0 and m["r"] == -0.5 and m["result"] == "loss"
    assert j.trade_metrics("long", 100.0, 100.01, None, 0.02)["result"] == "scratch"
    assert j.validate_stops("long", 100, 101, None) and j.validate_stops("short", 100, 99, None)
    assert j.validate_stops("long", 100, 99, 105) is None


def test_replay_skips_bad_and_out_of_order_events():
    events = [
        {"event": "close", "id": 1, "ts": T.isoformat(), "exit": 5},        # before open
        {"event": "open", "id": 1, "ts": T.isoformat(), "asset": "btc", "side": "long",
         "entry": 100.0, "sl": 99.0},
        {"event": "close", "id": 1, "ts": (T + timedelta(minutes=90)).isoformat(), "exit": 102.0},
        {"event": "open", "id": 2, "ts": T.isoformat(), "asset": "xau", "side": "short", "entry": 10.0},
        {"event": "cancel", "id": 2, "ts": T.isoformat()},
        {"event": "open", "id": "x"},
    ]
    trades = j.replay(events, 0.02)
    assert [t["status"] for t in trades] == ["closed", "cancelled"]
    assert trades[0]["r"] == 2.0 and trades[0]["held_minutes"] == 90
    assert j.next_trade_id(events) == 3


def test_summary_and_insight_compare_with_vs_against():
    def closed(align, r):
        return {"status": "closed", "asset": "btc", "side": "long", "pnl_pct": r, "r": r,
                "result": "win" if r > 0 else "loss",
                "context": {"alignment": align, "stance": "CAUTIOUS", "session_quality": "GREEN"}}
    trades = [closed("with", 1.0), closed("with", 2.0), closed("against", -1.0)]
    s = j.summarize_journal(trades, 20)
    assert s["by_alignment"]["with"]["win_rate"] == 1.0
    assert s["by_alignment"]["against"]["avg_r"] == -1.0
    assert s["all"]["total_r"] == 2.0
    ins = j.journal_insights(s)
    assert "WITH the ATLAS bias" in ins[0] and "small sample" in ins[0]
    assert j.stats_text(None) == "no closed trades"


# ── actions (I/O isolated by conftest) ───────────────────────────────────────
def test_open_close_cycle_records_context_and_grades():
    ok, c = journal_log.open_trade("btc", "long", None, 99000.0, None, "test", _state(), True, T)
    assert ok and c["headline"] == "LONG BTC @ 100,000.0" and c["severity"] == "ok"
    ev = journal_log.read_events()[0]
    assert ev["entry_source"] == "atlas" and ev["context"]["alignment"] == "with"
    assert ev["context"]["stance"] == "CAUTIOUS" and ev["context"]["bias_strength"] == 64
    ok, c = journal_log.close_trade(None, None, 102000.0, None, _state(), True,
                                    T + timedelta(hours=2))
    assert ok and "+2.00R" in c["headline"] and c["tag"] == "✅ WIN"
    rep = journal_log.report_summary(T + timedelta(hours=3), 30)
    assert rep["summary"]["by_alignment"]["with"]["n"] == 1 and rep["open"] == []


def test_stale_state_never_becomes_the_fill():
    ok, c = journal_log.open_trade("btc", "long", None, None, None, None,
                                   _state(btc_stale=True), True, T)
    assert not ok and "no live BTC price" in to_telegram(c)
    ok, _ = journal_log.open_trade("btc", "long", None, None, None, None, _state(), False, T)
    assert not ok
    # A manual price with stale state is logged, graded "unknown" — never "with".
    ok, _ = journal_log.open_trade("btc", "long", 100.0, None, None, None, _state(), False, T)
    assert ok and journal_log.read_events()[0]["context"]["alignment"] == "unknown"


def test_close_needs_target_when_several_open_and_cancel_removes():
    journal_log.open_trade("btc", "long", 100.0, None, None, None, _state(), True, T)
    journal_log.open_trade("btc", "short", 100.0, None, None, None, _state(), True, T)
    ok, c = journal_log.close_trade(None, None, 101.0, None, _state(), True, T)
    assert not ok and "#1, #2" in to_telegram(c)
    assert journal_log.cancel_trade(2, T)[0]
    assert journal_log.close_trade(None, None, 101.0, None, _state(), True, T)[0]
    assert not journal_log.cancel_trade(99, T)[0]


def test_against_bias_and_standdown_warn():
    _, c = journal_log.open_trade("btc", "short", 100.0, 101.0, None, None, _state(), True, T)
    assert c["severity"] == "warning" and "against the ATLAS bias" in c["action"][0]
    _, c = journal_log.open_trade("btc", "long", 100.0, 99.0, None, None,
                                  _state(stance="STANDDOWN"), True, T)
    assert "STAND DOWN" in c["action"][0]


# ── Telegram commands ────────────────────────────────────────────────────────
def test_extract_command_filters_chat_and_age():
    upd = {"message": {"text": "/status", "chat": {"id": 123}, "date": T.timestamp()}}
    assert tc.extract_command(upd, "123", T) == ("ok", "/status")
    assert tc.extract_command(upd, "999", T) is None              # stranger → ignored
    assert tc.extract_command(upd, None, T) is None
    assert tc.extract_command(upd, "123", T + timedelta(hours=1))[0] == "stale"
    assert tc.extract_command({"message": {"text": "hi", "chat": {"id": 123}}}, "123", T) is None


def test_dispatch_and_status_honesty():
    gs = lambda: (_state(), True)  # noqa: E731
    assert "TRADE #1 OPENED" in to_telegram(tc.dispatch("/long btc 100 sl 99", gs, T))
    assert "1 open" in to_telegram(tc.dispatch("/trades", gs, T))
    assert "COMMANDS" in to_telegram(tc.dispatch("/help", gs, T))
    assert tc.dispatch("just chatting", gs, T) is None
    live = to_telegram(tc.dispatch("/status", gs, T))
    assert "CAUTIOUS" in live and "5/7" in live and "1 open trade" in live
    stale = to_telegram(tc.dispatch("/status", lambda: (_state(), False), T))
    assert "STALE" in stale and "CAUTIOUS" not in stale


# ── API + evening review ─────────────────────────────────────────────────────
def test_api_journal_routes(monkeypatch):
    from fastapi.testclient import TestClient

    from src.outputs import api

    monkeypatch.setattr(api, "_journal_state", lambda app: (_state(), True))
    app = api.create_app()
    app.state.testing = True
    with TestClient(app) as client:
        r = client.post("/api/journal/trades", json={"asset": "BTC", "side": "long", "sl": 99000})
        assert r.status_code == 200 and r.json()["ok"]
        assert client.post("/api/journal/trades", json={"asset": "eth", "side": "long"}).status_code == 400
        r = client.post("/api/journal/trades/1/close", json={"exit": 101000})
        assert r.status_code == 200 and "+1.00R" in r.json()["headline"]
        rep = client.get("/api/journal?days=7").json()
        assert rep["summary"]["all"]["n"] == 1 and rep["days"] == 7


def test_evening_review_shows_todays_trades():
    from src.outputs import review

    journal_log.open_trade("btc", "long", 100.0, 99.0, None, None, _state(), True, T)
    journal_log.close_trade(1, None, 102.0, None, _state(), True, T + timedelta(hours=1))
    stats = journal_log.today_stats(T + timedelta(hours=2))
    assert stats["opened"] == 1 and len(stats["closed"]) == 1
    txt = to_telegram(review.build_evening_review_card("2026-12-16", {}, {}, {}, {}, 0, 14,
                                                       journal=stats))
    assert "YOUR TRADES TODAY" in txt and "With bias" in txt
    quiet = to_telegram(review.build_evening_review_card("2026-12-16", {}, {}, {}, {}, 0, 14,
                                                         journal={"opened": 0, "closed": []}))
    assert "YOUR TRADES TODAY" not in quiet


def test_command_loop_without_creds_returns(monkeypatch):
    monkeypatch.setattr(tc, "get_secret", lambda name: None)
    assert asyncio.run(tc.run_command_loop(lambda: (None, False))) is None


def test_journal_file_is_append_only_jsonl():
    journal_log.open_trade("xau", "short", 4000.0, 4010.0, None, None, _state(), True, T)
    journal_log.cancel_trade(1, T)
    with open(journal_log.JOURNAL_PATH, encoding="utf-8") as f:
        lines = [json.loads(x) for x in f]
    assert [e["event"] for e in lines] == ["open", "cancel"]
