"""Accuracy #11 — the path-to-AGGRESSIVE checklist (advisory, never moves the stance)."""
from src.outputs.api import build_aggressive_checklist


def _state(**over):
    s = {"stance": "AGGRESSIVE", "stance_reason": "ok", "session_name": "London Core",
         "session_quality": "GREEN", "news_risk_level": "LOW", "next_event_name": None,
         "next_event_minutes": None, "btc_bias": "BULLISH", "btc_bias_strength": 72,
         "xau_bias": "NEUTRAL", "xau_bias_strength": 10, "standdown_active": False,
         "standdown_reason": None, "active_alerts": [{"type": "INFO", "msg": "x"}],
         "btc": {"atr_pct": 40, "is_stale": False}, "xau": {"atr_pct": 30, "is_stale": False}}
    s.update(over)
    return s


def _failed(cl):
    return {i["key"] for i in cl["items"] if not i["ok"]}


def test_all_met_when_aggressive():
    cl = build_aggressive_checklist(_state())
    assert cl["all_met"] and cl["met"] == cl["total"] == 7 and cl["held_by"] is None


def test_each_condition_fails_independently():
    assert _failed(build_aggressive_checklist(_state(session_quality="YELLOW"))) == {"session"}
    assert _failed(build_aggressive_checklist(_state(news_risk_level="MEDIUM",
                                                     next_event_name="US CPI",
                                                     next_event_minutes=120))) == {"news"}
    assert _failed(build_aggressive_checklist(_state(btc={"atr_pct": 95, "is_stale": False}))) == {"volatility"}
    assert _failed(build_aggressive_checklist(_state(btc_bias_strength=55))) == {"bias"}
    assert _failed(build_aggressive_checklist(_state(xau={"atr_pct": 30, "is_stale": True}))) == {"data"}
    assert _failed(build_aggressive_checklist(
        _state(active_alerts=[{"type": "DANGER", "msg": "war"}]))) == {"alerts"}
    assert _failed(build_aggressive_checklist(_state(standdown_active=True))) == {"standdown"}


def test_news_detail_names_the_event():
    cl = build_aggressive_checklist(_state(news_risk_level="MEDIUM", next_event_name="US CPI",
                                           next_event_minutes=120))
    news = next(i for i in cl["items"] if i["key"] == "news")
    assert "US CPI in 120m" in news["detail"]


def test_held_by_names_the_guard_when_all_met_but_cautious():
    cl = build_aggressive_checklist(_state(stance="CAUTIOUS", stance_reason="XAU book thin"))
    assert cl["all_met"] and cl["held_by"] == "XAU book thin"


def test_neutral_strength_never_counts_as_strong():
    cl = build_aggressive_checklist(_state(btc_bias="NEUTRAL", btc_bias_strength=90))
    assert "bias" in _failed(cl)
