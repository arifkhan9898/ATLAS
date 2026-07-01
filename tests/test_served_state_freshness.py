"""Audit fix C1 — a frozen rebuild loop must never serve a stale AtlasState as live.

AUDIT_REPORT.md C1: the rebuild heartbeat is the single writer of AtlasState. If
``_build_current_state`` raises every cycle (a persistent bug / malformed feed row),
``holder`` keeps the last-good state forever — yet ``GET /api/state`` gated only on
``state is None`` (served the stale stance verbatim) and ``GET /api/health`` read
"ok" off the still-live price snapshots. That is the purest ATLAS stale-as-live
failure (an old stance presented as current, with the health endpoint asserting
health).

The fix gates SERVED state on age:
  • ``served_state_age_seconds`` — pure age of the last successful rebuild.
  • ``assemble_health(..., state_max_age_seconds=…)`` — folds a ``state_stale`` term
    into ``degraded`` (default None = off, so existing callers are unchanged).
  • ``GET /api/state`` → 503 + ``stale_state: true`` once the held state is older than
    ``SERVED_STATE_MAX_AGE_SECONDS``.
  • ``GET /api/health`` → ``degraded`` + ``state_stale: true`` in the same case.

Offline + deterministic — no live loop; staleness is forced by back-dating
``holder._last_set_at``.
"""
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from config.settings import (
    BTC_SYMBOL,
    SERVED_STATE_MAX_AGE_SECONDS,
    STATE_REBUILD_SECONDS,
    XAU_SYMBOL,
)
from src.engine.brain import build_atlas_state
from src.outputs.api import (
    ConnectionManager,
    StateHolder,
    assemble_health,
    create_app,
    served_state_age_seconds,
)

DHAKA = timezone(timedelta(hours=6))
FIXED_NOW = datetime(2026, 6, 25, 18, 0, tzinfo=DHAKA)


def _snap(price: float = 100.0, *, stale: bool = False) -> dict:
    return {
        "price": price, "change_1h": 0.5, "change_24h": 1.2, "atr_pct": 40.0,
        "vwap": 99.0, "above_vwap": True, "spark": [98.0, 99.0, price],
        "cvd": 5.0, "is_stale": stale, "last_update": FIXED_NOW.isoformat(),
    }


def _fresh_price() -> dict:
    return {"price": 100.0, "is_stale": False}


def _synthetic_state() -> dict:
    return build_atlas_state(FIXED_NOW, _snap(), _snap(price=2000.0), dxy=None, us10y=None)


class _FakeCollector:
    def __init__(self, snaps: dict) -> None:
        self._snaps = snaps

    def snapshot(self, symbol: str) -> dict:
        return self._snaps[symbol]


# ═════════════════════════════════════════════════════════════════════════════
# served_state_age_seconds — pure age of the last successful rebuild
# ═════════════════════════════════════════════════════════════════════════════
def test_served_state_age_none_when_never_set():
    assert served_state_age_seconds(None, FIXED_NOW) is None


def test_served_state_age_counts_seconds():
    last = FIXED_NOW - timedelta(seconds=200)
    assert served_state_age_seconds(last, FIXED_NOW) == 200


def test_served_state_age_coerces_naive_to_dhaka():
    # A naive last-set + naive now must not raise (both coerced Dhaka-local).
    last = datetime(2026, 6, 25, 17, 58, 0)
    now = datetime(2026, 6, 25, 18, 0, 0)
    assert served_state_age_seconds(last, now) == 120


# ═════════════════════════════════════════════════════════════════════════════
# assemble_health — state_stale term (default OFF preserves existing behaviour)
# ═════════════════════════════════════════════════════════════════════════════
def test_health_state_stale_off_by_default_is_backcompat():
    # Old age but NO threshold passed → no state_stale term, stays ok (unchanged).
    old = FIXED_NOW - timedelta(seconds=10_000)
    health = assemble_health(
        _fresh_price(), _fresh_price(), "live", {"CNBC": "ok"}, old, FIXED_NOW, FIXED_NOW,
    )
    assert health["status"] == "ok"
    assert health["state_stale"] is False


def test_health_degraded_when_served_state_too_old():
    old = FIXED_NOW - timedelta(seconds=SERVED_STATE_MAX_AGE_SECONDS + 5)
    health = assemble_health(
        _fresh_price(), _fresh_price(), "live", {"CNBC": "ok"}, old, FIXED_NOW, FIXED_NOW,
        state_max_age_seconds=SERVED_STATE_MAX_AGE_SECONDS,
    )
    assert health["status"] == "degraded"     # everything else fresh, yet degraded
    assert health["state_stale"] is True


def test_health_ok_when_served_state_fresh():
    recent = FIXED_NOW - timedelta(seconds=STATE_REBUILD_SECONDS)
    health = assemble_health(
        _fresh_price(), _fresh_price(), "live", {"CNBC": "ok"}, recent, FIXED_NOW, FIXED_NOW,
        state_max_age_seconds=SERVED_STATE_MAX_AGE_SECONDS,
    )
    assert health["status"] == "ok"
    assert health["state_stale"] is False


# ═════════════════════════════════════════════════════════════════════════════
# Routes — /api/state and /api/health under a wedged (stale) held state
# ═════════════════════════════════════════════════════════════════════════════
def _wedged_app():
    """App whose held state is FRESH content but back-dated → simulates a wedged loop.

    The collector still returns live prices (so a naive /api/health would read 'ok');
    only the held-state age is old — exactly the C1 scenario.
    """
    app = create_app()
    app.state.testing = True
    holder = StateHolder()
    holder.set(_synthetic_state())
    holder._last_set_at = datetime.now(DHAKA) - timedelta(
        seconds=SERVED_STATE_MAX_AGE_SECONDS + 60
    )
    app.state.holder = holder
    app.state.manager = ConnectionManager()
    app.state.collector = _FakeCollector({BTC_SYMBOL: _snap(), XAU_SYMBOL: _snap(2000.0)})
    return app


def test_api_state_returns_503_when_state_is_stale():
    app = _wedged_app()
    with TestClient(app) as client:
        resp = client.get("/api/state")
    assert resp.status_code == 503                      # not a naive 200
    body = resp.json()
    assert body["stale_state"] is True
    assert body["seconds_since_state_update"] > SERVED_STATE_MAX_AGE_SECONDS
    # last-known content is still carried (for a 'last known' display), just flagged.
    assert body["stance"] in ("AGGRESSIVE", "CAUTIOUS", "STANDDOWN")


def test_api_health_degraded_when_state_is_stale_even_with_live_prices():
    app = _wedged_app()
    with TestClient(app) as client:
        resp = client.get("/api/health")
    assert resp.status_code == 200
    health = resp.json()
    # Prices are live/fresh, calendar+feeds default — the ONLY degrader is stale state.
    assert health["prices"]["btc"]["is_stale"] is False
    assert health["state_stale"] is True
    assert health["status"] == "degraded"


def test_api_state_200_when_state_is_fresh():
    app = create_app()
    app.state.testing = True
    holder = StateHolder()
    holder.set(_synthetic_state())                      # last_set_at = now (fresh)
    app.state.holder = holder
    app.state.manager = ConnectionManager()
    with TestClient(app) as client:
        resp = client.get("/api/state")
    assert resp.status_code == 200
    assert resp.json()["stance"] in ("AGGRESSIVE", "CAUTIOUS", "STANDDOWN")
