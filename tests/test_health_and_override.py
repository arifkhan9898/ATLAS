"""Audit MEDIUM — Telegram deliverability on /api/health (AD6-7) + kill-switch (AD6-4).

AD6-7: app.state.telegram_ok was computed at startup but never surfaced on
/api/health, so a future cred regression showed only in a startup log line. Now
assemble_health carries `telegram_deliverable` and degrades on an explicit False.

AD6-4: there was NO way to force STANDDOWN independent of the brain. A sentinel file
(FORCE_STANDDOWN_FILE) now forces STANDDOWN each rebuild — a live, restart-free
operator kill-switch (advisory-only; ATLAS never trades).
"""
from datetime import datetime, timedelta, timezone

import pytest

from config.settings import BTC_SYMBOL, XAU_SYMBOL
from src.outputs import api
from src.outputs.api import (
    _build_current_state,
    _force_standdown_active,
    assemble_health,
    clamp_stance_for_override,
    create_app,
)

DHAKA = timezone(timedelta(hours=6))
NOW = datetime(2026, 6, 25, 18, 0, tzinfo=DHAKA)


def _fresh():
    return {"price": 100.0, "is_stale": False}


# ═════════════════════════════════════════════════════════════════════════════
# AD6-7 — telegram_deliverable on /api/health
# ═════════════════════════════════════════════════════════════════════════════
def test_health_undeliverable_telegram_is_degraded():
    h = assemble_health(_fresh(), _fresh(), "live", {"CNBC": "ok"}, NOW, NOW, NOW,
                        telegram_ok=False)
    assert h["status"] == "degraded"
    assert h["telegram_deliverable"] is False


def test_health_deliverable_telegram_is_ok():
    h = assemble_health(_fresh(), _fresh(), "live", {"CNBC": "ok"}, NOW, NOW, NOW,
                        telegram_ok=True)
    assert h["status"] == "ok"
    assert h["telegram_deliverable"] is True


def test_health_unchecked_telegram_does_not_degrade():
    # None (dev/test, not checked) must NOT flip degraded and defaults present.
    h = assemble_health(_fresh(), _fresh(), "live", {"CNBC": "ok"}, NOW, NOW, NOW)
    assert h["status"] == "ok"
    assert h["telegram_deliverable"] is None


# ═════════════════════════════════════════════════════════════════════════════
# AD6-4 — clamp_stance_for_override + the sentinel-file check
# ═════════════════════════════════════════════════════════════════════════════
def test_override_forces_standdown():
    state = {"stance": "AGGRESSIVE", "stance_reason": "x", "standdown_active": False}
    out = clamp_stance_for_override(state, force_standdown=True)
    assert out["stance"] == "STANDDOWN"
    assert out["standdown_active"] is True
    assert "override" in out["stance_reason"].lower()


def test_override_noop_when_inactive():
    state = {"stance": "AGGRESSIVE", "stance_reason": "x", "standdown_active": False}
    out = clamp_stance_for_override(dict(state), force_standdown=False)
    assert out["stance"] == "AGGRESSIVE"


def test_force_standdown_active_reads_sentinel(tmp_path, monkeypatch):
    sentinel = tmp_path / "force_standdown"
    monkeypatch.setattr(api, "FORCE_STANDDOWN_FILE", str(sentinel))
    assert _force_standdown_active() is False      # absent
    sentinel.write_text("")
    assert _force_standdown_active() is True        # present


# ═════════════════════════════════════════════════════════════════════════════
# Integration — the sentinel forces STANDDOWN through _build_current_state
# ═════════════════════════════════════════════════════════════════════════════
class _FakeCollector:
    def __init__(self, btc, xau):
        self._by = {BTC_SYMBOL: btc, XAU_SYMBOL: xau}

    def snapshot(self, symbol):
        return self._by[symbol]


def _snap(price):
    return {"price": price, "change_1h": 0.0, "change_24h": 0.0, "atr_pct": 40.0,
            "vwap": price, "above_vwap": True, "spark": [price, price], "cvd": 0.0,
            "is_stale": False, "last_update": NOW.isoformat()}


def test_build_current_state_override_forces_standdown(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "_now_dhaka", lambda: NOW)
    sentinel = tmp_path / "force_standdown"
    sentinel.write_text("")
    monkeypatch.setattr(api, "FORCE_STANDDOWN_FILE", str(sentinel))

    app = create_app()
    app.state.collector = _FakeCollector(_snap(100.0), _snap(2000.0))
    state = _build_current_state(app)
    assert state["stance"] == "STANDDOWN"
    assert state["standdown_active"] is True
