"""Invariant #5 — XAU (PAXG) spread / liquidity awareness."""
from datetime import datetime, timedelta, timezone

from config import settings
from src.collectors import prices
from src.outputs import api

DHAKA = timezone(timedelta(hours=6))
NOW = datetime(2027, 1, 5, 3, 0, tzinfo=DHAKA)


# ── pure spread math ─────────────────────────────────────────────────────────
def test_compute_spread_bps_basic():
    assert abs(prices.compute_spread_bps(99.95, 100.05) - 10.0) < 1e-9


def test_compute_spread_bps_rejects_bad_quotes():
    for bid, ask in [(None, 1.0), (1.0, None), (0.0, 1.0), (1.0, 0.0), (2.0, 1.0)]:
        assert prices.compute_spread_bps(bid, ask) is None


# ── collector wiring ─────────────────────────────────────────────────────────
def test_stream_url_subscribes_book_for_gold_only():
    url = prices.PriceCollector()._stream_url()
    assert "paxgusdt@bookTicker" in url
    assert "btcusdt@bookTicker" not in url


def test_book_frame_updates_spread_and_staleness(monkeypatch):
    col = prices.PriceCollector()
    monkeypatch.setattr(prices, "_now_dhaka", lambda: NOW)
    col._handle_message(
        '{"stream":"paxgusdt@bookTicker","data":{"s":"PAXGUSDT","b":"3999.0","a":"4001.0"}}'
    )
    snap = col.snapshot("PAXGUSDT")
    assert abs(snap["spread_bps"] - 5.0) < 1e-6
    assert col.snapshot("BTCUSDT")["spread_bps"] is None        # untracked → unknown
    later = NOW + timedelta(seconds=settings.SPREAD_STALE_SECONDS + 1)
    monkeypatch.setattr(prices, "_now_dhaka", lambda: later)
    assert col.snapshot("PAXGUSDT")["spread_bps"] is None       # frozen quote → unknown


# ── assessment + clamp ───────────────────────────────────────────────────────
def test_assess_liquidity_states():
    assert api.assess_xau_liquidity(None, "Dead Zone", 8.0)["status"] == "UNKNOWN"
    assert api.assess_xau_liquidity(3.0, "London Core", 8.0) == {
        "status": "NORMAL", "spread_bps": 3.0, "in_london": True}
    thin = api.assess_xau_liquidity(12.345, "Asia Open", 8.0)
    assert thin == {"status": "THIN", "spread_bps": 12.35, "in_london": False}


def _state(stance="AGGRESSIVE"):
    return {"stance": stance, "stance_reason": "x", "standdown_active": False,
            "standdown_reason": None, "active_alerts": []}


def test_thin_book_caps_xau_driven_aggressive():
    liq = api.assess_xau_liquidity(15.0, "Asia Open", 8.0)
    st = api.clamp_stance_for_xau_spread(_state(), liq, 75, 60, NOW)
    assert st["stance"] == "CAUTIOUS"
    assert "outside London" in st["stance_reason"]
    assert st["active_alerts"][0]["type"] == "WARNING"


def test_thin_book_leaves_btc_only_aggressive_but_warns():
    liq = api.assess_xau_liquidity(15.0, "Asia Open", 8.0)
    st = api.clamp_stance_for_xau_spread(_state(), liq, 30, 60, NOW)
    assert st["stance"] == "AGGRESSIVE"
    assert len(st["active_alerts"]) == 1


def test_normal_or_unknown_book_is_a_noop():
    for liq in (api.assess_xau_liquidity(2.0, "London Core", 8.0),
                api.assess_xau_liquidity(None, "Asia Open", 8.0)):
        st = api.clamp_stance_for_xau_spread(_state(), liq, 90, 60, NOW)
        assert st["stance"] == "AGGRESSIVE" and st["active_alerts"] == []


def test_never_deescalates():
    liq = api.assess_xau_liquidity(15.0, "Asia Open", 8.0)
    st = api.clamp_stance_for_xau_spread(_state("STANDDOWN"), liq, 90, 60, NOW)
    assert st["stance"] == "STANDDOWN"
