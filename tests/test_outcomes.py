"""Outcome tracking — grading logged predictions against forward prices."""
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from src.engine import outcomes as oc
from src.outputs import outcome_log as ol

DHAKA = timezone(timedelta(hours=6))
T0 = datetime(2027, 1, 5, 15, 0, tzinfo=DHAKA)          # a Tuesday
FLAT = {"btc": 0.10, "xau": 0.05}


def rec(minutes, btc_price, xau_price=4000.0, btc_bias="BULLISH", strength=70,
        session="London Open", stale=False, stance="AGGRESSIVE"):
    t = T0 + timedelta(minutes=minutes)
    return {
        "ts": t.isoformat(), "stance": stance, "session_name": session,
        "weekend": t.weekday() >= 5,
        "btc": {"bias": btc_bias, "strength": strength, "price": btc_price, "stale": stale},
        "xau": {"bias": "NEUTRAL", "strength": 5, "price": xau_price, "stale": False,
                "liquidity": "NORMAL"},
    }


def _grade(records, horizons=(60,)):
    return oc.grade_records(records, horizons, FLAT, 3, 5)


# ── record construction ──────────────────────────────────────────────────────
def test_build_prediction_record_shape_and_cold_start():
    state = {"stance": "CAUTIOUS", "session_name": "Asia Open", "session_quality": "YELLOW",
             "news_risk_level": "LOW", "btc_bias": "BULLISH", "btc_bias_strength": 64,
             "xau_bias": "BEARISH", "xau_bias_strength": 30,
             "btc": {"price": 100000.0, "is_stale": False},
             "xau": {"price": 4000.0, "is_stale": True},
             "xau_liquidity": {"status": "THIN"}}
    r = oc.build_prediction_record(state, T0)
    assert r["btc"] == {"bias": "BULLISH", "strength": 64, "price": 100000.0, "stale": False,
                        "htf": None, "flow_div": None, "crowding": None,
                        "components": None}
    assert r["xau"]["stale"] is True and r["xau"]["liquidity"] == "THIN"
    assert r["weekend"] is False
    state["btc"]["price"] = 0
    assert oc.build_prediction_record(state, T0) is None


# ── grading ──────────────────────────────────────────────────────────────────
def test_bullish_hit_miss_and_flat():
    hit = _grade([rec(0, 100.0), rec(60, 100.5)])
    assert [(r["asset"], r["result"]) for r in hit if "result" in r] == [("btc", "hit")]
    miss = _grade([rec(0, 100.0), rec(60, 99.5)])
    assert next(r for r in miss if r["asset"] == "btc")["result"] == "miss"
    flat = _grade([rec(0, 100.0), rec(60, 100.05)])
    assert next(r for r in flat if r["asset"] == "btc")["result"] == "flat"


def test_bearish_sign_is_flipped():
    rows = _grade([rec(0, 100.0, btc_bias="BEARISH"), rec(60, 99.0)])
    r = next(r for r in rows if r["asset"] == "btc")
    assert r["result"] == "hit" and abs(r["edge"] - 1.0) < 1e-9


def test_neutral_has_no_directional_result():
    rows = _grade([rec(0, 100.0), rec(60, 100.5)])
    xau = next(r for r in rows if r["asset"] == "xau")
    assert "result" not in xau and xau["ret"] == 0.0


def test_forward_record_must_be_within_tolerance():
    assert _grade([rec(0, 100.0), rec(70, 101.0)]) == []          # 10 min off → unresolved
    assert len(_grade([rec(0, 100.0), rec(62, 101.0)])) == 2       # 2 min off → ok


def test_stale_prices_are_never_graded():
    assert all(r["asset"] != "btc" for r in _grade([rec(0, 100.0, stale=True), rec(60, 101.0)]))
    assert all(r["asset"] != "btc" for r in _grade([rec(0, 100.0), rec(60, 101.0, stale=True)]))


def test_session_horizon_uses_last_record_of_window():
    records = [rec(0, 100.0), rec(5, 100.2), rec(10, 101.0),
               rec(15, 90.0, session="London Core")]
    rows = [r for r in _grade(records, ("session",)) if r["asset"] == "btc"]
    first = rows[0]
    assert abs(first["ret"] - 1.0) < 1e-9          # graded at 101.0, not the next window


def test_session_still_in_progress_is_unresolved():
    rows = _grade([rec(0, 100.0), rec(5, 101.0)], ("session",))
    assert rows == []


def test_session_block_breaks_on_logging_gap():
    records = [rec(0, 100.0), rec(5, 101.0), rec(60, 50.0), rec(65, 50.0, session="London Core")]
    rows = [r for r in _grade(records, ("session",)) if r["asset"] == "btc"]
    assert abs(rows[0]["ret"] - 1.0) < 1e-9        # block ended at the gap (t=5)


# ── summary ──────────────────────────────────────────────────────────────────
def test_summarize_buckets_and_baseline():
    records = []
    for k in range(10):
        base = 100.0 + k
        records += [rec(k * 180, base), rec(k * 180 + 60, base * (1.01 if k < 7 else 0.99))]
    rows = _grade(records)
    summ = oc.summarize(rows, ((20, 40), (40, 60), (60, 80), (80, 101)), 30)
    block = summ["btc"]["60"]
    assert block["all"]["hits"] == 7 and block["all"]["misses"] == 3
    assert block["all"]["hit_rate"] == 0.7 and block["all"]["low_sample"] is True
    assert block["by_strength"]["60-80"]["n"] == 10
    assert block["by_stance"]["AGGRESSIVE"]["n"] == 10
    assert block["baseline_long_hit_rate"] == 0.7       # all calls were long here
    assert summ["xau"]["60"]["neutral"]["n"] == 10


def test_format_report_handles_empty():
    text = oc.format_report(oc.summarize([], ((20, 40),), 30), 0, 14)
    assert "No predictions logged yet" in text


# ── I/O layer ────────────────────────────────────────────────────────────────
def test_record_once_per_slot_and_read_back(tmp_path, monkeypatch):
    monkeypatch.setattr(ol, "OUTCOME_LOG_DIR", str(tmp_path))
    state = {"stance": "CAUTIOUS", "btc_bias": "BULLISH", "btc_bias_strength": 50,
             "xau_bias": "NEUTRAL", "xau_bias_strength": 5,
             "btc": {"price": 100.0}, "xau": {"price": 4000.0}}
    b1 = ol.maybe_record_prediction(state, T0, None)
    b2 = ol.maybe_record_prediction(state, T0 + timedelta(minutes=2), b1)    # same slot
    b3 = ol.maybe_record_prediction(state, T0 + timedelta(minutes=5), b2)    # next slot
    assert b1 == b2 != b3
    rows = ol.read_predictions(T0 - timedelta(days=1), T0 + timedelta(days=1))
    assert len(rows) == 2
    (tmp_path / f"{T0:%Y-%m}.jsonl").open("a").write("not json\n")
    assert len(ol.read_predictions(T0 - timedelta(days=1), T0 + timedelta(days=1))) == 2


def test_record_never_raises_on_bad_dir(monkeypatch, tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    monkeypatch.setattr(ol, "OUTCOME_LOG_DIR", str(blocker / "sub"))
    assert ol.record_prediction({"ts": T0.isoformat()}) is False


def test_read_spans_month_boundary(tmp_path, monkeypatch):
    monkeypatch.setattr(ol, "OUTCOME_LOG_DIR", str(tmp_path))
    jan = datetime(2027, 1, 31, 23, 50, tzinfo=DHAKA)
    feb = datetime(2027, 2, 1, 0, 10, tzinfo=DHAKA)
    ol.record_prediction({"ts": jan.isoformat()})
    ol.record_prediction({"ts": feb.isoformat()})
    assert len(ol.read_predictions(jan - timedelta(hours=1), feb + timedelta(hours=1))) == 2


def test_api_outcomes_endpoint(tmp_path, monkeypatch):
    from src.outputs import api
    monkeypatch.setattr(ol, "OUTCOME_LOG_DIR", str(tmp_path))
    app = api.create_app()
    app.state.testing = True
    with TestClient(app) as client:
        resp = client.get("/api/outcomes?days=500")
    assert resp.status_code == 200
    body = resp.json()
    assert body["days"] == 90 and body["records"] == 0


# ── accuracy #7: closed spot-gold market ─────────────────────────────────────
def _closed_xau(minutes, xau_price, raw="BULLISH", open_=False):
    r = rec(minutes, 100.0, xau_price=xau_price)
    r["xau"].update({"bias": "NEUTRAL", "strength": 0, "market_open": open_,
                     "bias_raw": raw, "strength_raw": 70})
    return r


def test_record_carries_market_and_raw_bias():
    state = {"btc": {"price": 1.0}, "xau": {"price": 1.0}, "xau_bias": "NEUTRAL",
             "xau_bias_strength": 0, "xau_market": {"open": False},
             "xau_bias_raw": {"bias": "BEARISH", "strength": 66}}
    r = oc.build_prediction_record(state, T0)
    assert r["xau"]["market_open"] is False
    assert (r["xau"]["bias_raw"], r["xau"]["strength_raw"]) == ("BEARISH", 66)


def test_closed_market_rows_graded_raw_but_kept_out_of_published():
    rows = _grade([_closed_xau(0, 4000.0), _closed_xau(60, 4010.0)])
    x = next(r for r in rows if r["asset"] == "xau")
    assert x["published"] is False and x["result"] == "hit" and x["bias"] == "BULLISH"
    summ = oc.summarize(rows, ((20, 40), (40, 60), (60, 80), (80, 101)), 30)
    block = summ["xau"]["60"]
    assert block["all"]["n"] == 0                       # not a published call
    assert block["closed_market_raw"]["hits"] == 1
    assert "spot closed (raw)" in oc.format_report(summ, 2, 14)


def test_legacy_records_without_market_field_count_as_published():
    rows = _grade([rec(0, 100.0), rec(60, 100.5)])
    assert all(r["published"] for r in rows)


# ── accuracy #3: HTF alignment bucket ────────────────────────────────────────
def test_htf_alignment_classification():
    assert oc.htf_alignment(1, "UP") == "with"
    assert oc.htf_alignment(-1, "UP") == "against"
    assert oc.htf_alignment(1, "FLAT") == "flat"
    assert oc.htf_alignment(None, "UP") is None and oc.htf_alignment(1, None) is None


def test_by_htf_bucket():
    a, b = rec(0, 100.0), rec(60, 101.0)
    a["btc"]["htf"] = "DOWN"                 # bullish call against a downtrend
    rows = _grade([a, b])
    summ = oc.summarize(rows, ((20, 40), (40, 60), (60, 80), (80, 101)), 30)
    assert summ["btc"]["60"]["by_htf"]["against"]["hits"] == 1
    assert "HTF against" in oc.format_report(summ, 2, 14)


# ── accuracy #5: CVD divergence bucket ──────────────────────────────────────
def test_divergence_alignment_and_bucket():
    assert oc.divergence_alignment(1, "BEARISH") == "against"
    assert oc.divergence_alignment(-1, "BEARISH") == "with"
    assert oc.divergence_alignment(1, None) == "none"
    assert oc.divergence_alignment(None, "BULLISH") is None
    a, b = rec(0, 100.0), rec(60, 99.0)
    a["btc"]["flow_div"] = "BEARISH"           # bullish call against a bearish divergence
    summ = oc.summarize(_grade([a, b]), ((20, 40), (40, 60), (60, 80), (80, 101)), 30)
    assert summ["btc"]["60"]["by_divergence"]["against"]["misses"] == 1


def test_by_crowding_bucket_btc_only():
    a, b = rec(0, 100.0), rec(60, 99.0)
    a["btc"]["crowding"] = "LONGS"             # bullish call WITH crowded longs
    summ = oc.summarize(_grade([a, b]), ((20, 40), (40, 60), (60, 80), (80, 101)), 30)
    assert summ["btc"]["60"]["by_crowding"]["with"]["misses"] == 1


def test_by_dxy_bucket_xau_only():
    a, b = rec(0, 100.0, xau_price=4000.0), rec(60, 100.0, xau_price=4040.0)
    a["xau"].update(bias="BULLISH", strength=60, dxy="DOWN")   # gold up call, dollar falling
    summ = oc.summarize(_grade([a, b]), ((20, 40), (40, 60), (60, 80), (80, 101)), 30)
    assert summ["xau"]["60"]["by_dxy"]["with"]["hits"] == 1
