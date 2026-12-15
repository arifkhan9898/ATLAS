"""Accuracy #7 — spot-gold market hours: suppress the PAXG bias while gold is shut."""
from datetime import datetime, timedelta, timezone

import pytest

from src.engine import brain
from src.engine.session import spot_gold_status

DHAKA = timezone(timedelta(hours=6))


def d(s):
    return datetime.fromisoformat(s).replace(tzinfo=DHAKA)


@pytest.mark.parametrize("when,open_,reason,reopen", [
    ("2027-01-08T12:00", True, None, None),                         # Fri midday Dhaka
    ("2027-01-09T03:55", True, None, None),                         # Fri 16:55 ET
    ("2027-01-09T04:00", False, "weekend", "2027-01-11T05:00"),     # Fri 17:00 EST
    ("2027-01-10T15:00", False, "weekend", "2027-01-11T05:00"),     # Sunday
    ("2027-01-11T05:00", True, None, None),                         # Sun 18:00 EST reopen
    ("2027-07-03T03:00", False, "weekend", "2027-07-05T04:00"),     # summer: EDT shift
    ("2027-07-05T04:00", True, None, None),
    ("2027-01-12T04:10", False, "daily break", "2027-01-12T05:00"),  # Mon 17:10 EST
    ("2026-12-25T04:30", False, "holiday", "2026-12-28T05:00"),     # Christmas → weekend
    ("2027-03-25T12:00", True, None, None),                         # day before Good Fri
    ("2027-03-26T04:30", False, "holiday", "2027-03-29T04:00"),     # Good Friday (EDT)
])
def test_spot_gold_status_table(when, open_, reason, reopen):
    st = spot_gold_status(d(when))
    assert st["open"] is open_ and st["reason"] == reason
    assert (st["reopens_at"] == d(reopen)) if reopen else st["reopens_at"] is None


def test_naive_now_is_dhaka_local():
    assert spot_gold_status(datetime(2027, 1, 10, 15, 0))["open"] is False


def _snap(**kw):
    base = {"price": 100.0, "change_1h": 0.0, "change_24h": 0.0, "atr_pct": 40.0,
            "vwap": 100.0, "above_vwap": False, "spark": [], "cvd": 0.0,
            "is_stale": False, "last_update": "2027-01-10T15:00:00+06:00"}
    base.update(kw)
    return base


STRONG_XAU = dict(price=103.0, vwap=100.0, change_1h=2.0, change_24h=6.0, cvd=50.0)


def test_closed_market_suppresses_xau_bias_and_keeps_raw():
    state = brain.build_atlas_state(d("2027-01-10T15:00"), _snap(), _snap(**STRONG_XAU))
    assert state["xau_bias"] == "NEUTRAL" and state["xau_bias_strength"] == 0
    assert "Spot gold closed (weekend)" in state["xau_bias_reason"]
    assert state["xau_bias_raw"]["bias"] == "BULLISH" and state["xau_bias_raw"]["strength"] > 60
    assert state["xau_market"] == {"open": False, "reason": "weekend",
                                   "reopens_at": "2027-01-11T05:00:00+06:00"}
    assert any("Spot gold closed" in a["msg"] and a["type"] == "INFO"
               for a in state["active_alerts"])


def test_open_market_is_untouched():
    state = brain.build_atlas_state(d("2027-01-12T18:00"), _snap(), _snap(**STRONG_XAU))
    assert state["xau_bias"] == "BULLISH"
    assert state["xau_bias_raw"] == {"bias": "BULLISH", "strength": state["xau_bias_strength"]}
    assert state["xau_market"]["open"] is True
    assert not any("Spot gold closed" in a["msg"] for a in state["active_alerts"])


def test_closed_gold_cannot_drive_aggressive():
    # Daily break on a weekday, London windows irrelevant: a strong XAU-only lean must
    # not reach AGGRESSIVE — its published strength is 0.
    state = brain.build_atlas_state(d("2027-01-12T04:10"), _snap(), _snap(**STRONG_XAU))
    assert state["stance"] != "AGGRESSIVE"
