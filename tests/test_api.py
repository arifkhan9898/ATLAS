"""Session 7 tests — the FastAPI + WebSocket server + orchestration (api.py).

Two halves, mirroring the Layer A / Layer B split (Sessions 1–6 discipline):

  LAYER A units (no server, no network):
    • StateHolder        — set/get round-trip, None-before-first-set, reference swap.
    • ConnectionManager  — connect/disconnect counting; broadcast prunes a broken
                           client without starving the healthy one.
    • assemble_health    — all-fresh → "ok"; a stale price / fallback calendar / a
                           "down" feed → "degraded"; uptime + seconds-since math.
    • merge_breaking_alerts — appends breaking news, de-dupes by msg, maps score→type.
    • wait_for_collector_ready — both-live → True; never-live → False after timeout.

  ROUTES (FastAPI TestClient, in-process, OFFLINE):
    The fixture builds the app in TEST mode (app.state.testing = True) with a
    pre-seeded synthetic AtlasState, so the lifespan skips all live startup — no
    Binance socket, no RSS feeds, no scheduler. The HTTP/WS contract is exercised
    deterministically.
      • GET /api/state  → 200 + every §5 key.
      • GET /api/health → 200 + a valid health dict.
      • WS  /ws         → state delivered immediately on connect (has §5 keys).
      • two WS clients  → both receive; client_count tracks them.

Async helpers are driven with ``asyncio.run`` (the project carries no pytest-asyncio,
matching test_news.py).
"""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from src.engine.brain import build_atlas_state
from src.outputs.api import (
    ConnectionManager,
    StateHolder,
    _build_current_state,
    assemble_health,
    build_today_events,
    create_app,
    event_reaction_to_alert,
    merge_breaking_alerts,
    merge_event_reactions,
    wait_for_collector_ready,
)

DHAKA = timezone(timedelta(hours=6))
FIXED_NOW = datetime(2026, 6, 25, 18, 0, tzinfo=DHAKA)

# Every §5 AtlasState key the dashboard + alerts depend on (schema must stay stable).
SECTION_5_KEYS = (
    "session_name", "session_quality", "session_quality_reason",
    "news_risk_level", "next_event_name", "next_event_minutes", "next_event_tier",
    "standdown_active", "standdown_reason",
    "btc_bias", "btc_bias_strength", "btc_bias_reason",
    "xau_bias", "xau_bias_strength", "xau_bias_reason",
    "btc", "xau", "dxy", "us10y",
    "stance", "stance_reason", "active_alerts", "last_updated",
)


def _snap(price: float = 100.0, *, stale: bool = False) -> dict:
    """A §5-shaped price snapshot (offline — no collector needed)."""
    return {
        "price": price, "change_1h": 0.5, "change_24h": 1.2, "atr_pct": 40.0,
        "vwap": 99.0, "above_vwap": True, "spark": [98.0, 99.0, price],
        "cvd": 5.0, "is_stale": stale, "last_update": FIXED_NOW.isoformat(),
    }


def _synthetic_state() -> dict:
    """A complete §5 AtlasState built offline from synthetic snapshots.

    build_atlas_state is pure (calendar cache = hardcoded events, no network), so
    this is a real, schema-correct state — better than hand-writing one that could
    drift from §5.
    """
    return build_atlas_state(FIXED_NOW, _snap(), _snap(price=2000.0), dxy=None, us10y=None)


# ═════════════════════════════════════════════════════════════════════════════
# Layer A — StateHolder
# ═════════════════════════════════════════════════════════════════════════════
def test_state_holder_none_before_first_set():
    holder = StateHolder()
    assert holder.get() is None
    assert holder.last_set_at is None


def test_state_holder_set_get_round_trip():
    holder = StateHolder()
    state = {"stance": "CAUTIOUS"}
    holder.set(state)
    assert holder.get() is state
    assert holder.last_set_at is not None


def test_state_holder_set_swaps_reference_not_mutates():
    holder = StateHolder()
    first = {"stance": "AGGRESSIVE"}
    second = {"stance": "STANDDOWN"}
    holder.set(first)
    holder.set(second)
    # A later set REPLACES the reference — the old dict is untouched, the new one is held.
    assert holder.get() is second
    assert first == {"stance": "AGGRESSIVE"}  # never mutated in place


# ═════════════════════════════════════════════════════════════════════════════
# Layer A — ConnectionManager
# ═════════════════════════════════════════════════════════════════════════════
class _FakeWS:
    """Minimal stand-in for a Starlette WebSocket (broadcast only needs send_json)."""

    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.sent: list = []

    async def send_json(self, data) -> None:
        if self.fail:
            raise RuntimeError("client gone")
        self.sent.append(data)


def test_connection_manager_connect_disconnect_counts():
    mgr = ConnectionManager()
    assert mgr.client_count == 0
    a, b = _FakeWS(), _FakeWS()
    mgr.connect(a)
    mgr.connect(b)
    assert mgr.client_count == 2
    mgr.disconnect(a)
    assert mgr.client_count == 1
    mgr.disconnect(a)  # idempotent — disconnecting twice is harmless
    assert mgr.client_count == 1


def test_connection_manager_broadcast_prunes_broken_client():
    mgr = ConnectionManager()
    good = _FakeWS()
    bad = _FakeWS(fail=True)
    mgr.connect(good)
    mgr.connect(bad)

    asyncio.run(mgr.broadcast({"stance": "CAUTIOUS"}))

    # The healthy client still got the payload; the broken one was pruned.
    assert good.sent == [{"stance": "CAUTIOUS"}]
    assert mgr.client_count == 1
    assert bad not in mgr._clients


# ═════════════════════════════════════════════════════════════════════════════
# Layer A — assemble_health
# ═════════════════════════════════════════════════════════════════════════════
def _fresh() -> dict:
    return {"price": 100.0, "is_stale": False}


def test_assemble_health_all_fresh_is_ok_with_correct_math():
    started = datetime(2026, 6, 25, 12, 0, 0, tzinfo=DHAKA)
    last_state = datetime(2026, 6, 25, 12, 4, 30, tzinfo=DHAKA)
    now = datetime(2026, 6, 25, 12, 5, 0, tzinfo=DHAKA)

    health = assemble_health(
        _fresh(), _fresh(), "live", {"Reuters": "ok", "CoinDesk": "ok"},
        last_state, started, now, dashboard_clients=3,
    )

    assert health["status"] == "ok"
    assert health["uptime_seconds"] == 300            # 12:00:00 → 12:05:00
    assert health["seconds_since_state_update"] == 30  # 12:04:30 → 12:05:00
    assert health["last_state_update"].startswith("2026-06-25T12:04:30")
    assert health["calendar_source"] == "live"
    assert health["news_feeds"] == {"Reuters": "ok", "CoinDesk": "ok"}
    assert health["dashboard_clients"] == 3
    assert health["prices"]["btc"] == {"price": 100.0, "is_stale": False}


def test_assemble_health_stale_price_is_degraded():
    now = FIXED_NOW
    health = assemble_health(
        {"price": 100.0, "is_stale": True}, _fresh(), "live", {"Reuters": "ok"},
        now, now, now,
    )
    assert health["status"] == "degraded"
    assert health["prices"]["btc"]["is_stale"] is True


def test_assemble_health_fallback_calendar_is_degraded():
    now = FIXED_NOW
    health = assemble_health(
        _fresh(), _fresh(), "fallback", {"Reuters": "ok"}, now, now, now,
    )
    assert health["status"] == "degraded"
    assert health["calendar_source"] == "fallback"


def test_assemble_health_down_feed_is_degraded():
    now = FIXED_NOW
    health = assemble_health(
        _fresh(), _fresh(), "live", {"Reuters": "down", "CoinDesk": "ok"}, now, now, now,
    )
    assert health["status"] == "degraded"
    assert health["news_feeds"]["Reuters"] == "down"


def test_assemble_health_none_last_state_yields_none_fields():
    now = FIXED_NOW
    health = assemble_health(
        _fresh(), _fresh(), "live", {"Reuters": "ok"},
        last_state_at=None, started_at=None, now=now,
    )
    assert health["last_state_update"] is None
    assert health["seconds_since_state_update"] is None
    assert health["uptime_seconds"] == 0              # no started_at → 0, not a crash
    assert health["status"] == "ok"                   # fresh prices/calendar/feeds
    assert health["dashboard_clients"] == 0           # caller default


# ═════════════════════════════════════════════════════════════════════════════
# Layer A — merge_breaking_alerts
# ═════════════════════════════════════════════════════════════════════════════
def test_merge_breaking_alerts_appends_and_maps_score_to_type():
    brain = [{"type": "INFO", "time": "18:00", "msg": "clean structure"}]
    items = [
        {"score": 5, "headline": "War escalates", "source": "Reuters", "published_dhaka": FIXED_NOW},
        {"score": 4, "headline": "Surprise rate cut", "source": "ForexLive", "published_dhaka": FIXED_NOW},
    ]
    out = merge_breaking_alerts(brain, items)

    assert len(out) == 3
    assert out[0] == brain[0]                          # brain alerts kept, in order
    assert out[1]["type"] == "DANGER"                  # 5/5 → DANGER
    assert "War escalates" in out[1]["msg"] and "Reuters" in out[1]["msg"]
    assert out[2]["type"] == "WARNING"                 # 4/5 → WARNING
    assert out[1]["time"] == "18:00"                   # published-time HH:MM


def test_merge_breaking_alerts_dedupes_by_msg():
    same = {"score": 5, "headline": "War escalates", "source": "Reuters", "published_dhaka": FIXED_NOW}
    out = merge_breaking_alerts([], [same, dict(same)])
    assert len(out) == 1                               # identical msg collapses to one


def test_merge_breaking_alerts_skips_item_already_in_brain_feed():
    item = {"score": 5, "headline": "War escalates", "source": "Reuters", "published_dhaka": FIXED_NOW}
    # Pre-seed the brain feed with the EXACT msg the converter would produce.
    existing_msg = "BREAKING [5/5] War escalates (Reuters)"
    brain = [{"type": "DANGER", "time": "18:00", "msg": existing_msg}]
    out = merge_breaking_alerts(brain, [item])
    assert len(out) == 1                               # not duplicated


# ═════════════════════════════════════════════════════════════════════════════
# Layer A — wait_for_collector_ready
# ═════════════════════════════════════════════════════════════════════════════
class _FakeCollector:
    def __init__(self, snaps: dict) -> None:
        self._snaps = snaps

    def snapshot(self, symbol: str) -> dict:
        return self._snaps[symbol]


def test_wait_for_collector_ready_true_when_both_live():
    from config.settings import BTC_SYMBOL, XAU_SYMBOL

    coll = _FakeCollector({BTC_SYMBOL: _snap(), XAU_SYMBOL: _snap(price=2000.0)})
    assert asyncio.run(wait_for_collector_ready(coll, timeout=1.0, poll_interval=0.05)) is True


def test_wait_for_collector_ready_false_when_stale_until_timeout():
    from config.settings import BTC_SYMBOL, XAU_SYMBOL

    coll = _FakeCollector({
        BTC_SYMBOL: _snap(stale=True),
        XAU_SYMBOL: _snap(price=2000.0, stale=True),
    })
    # Never goes live → returns False after the (short) timeout, not a hang.
    assert asyncio.run(wait_for_collector_ready(coll, timeout=0.2, poll_interval=0.05)) is False


# ═════════════════════════════════════════════════════════════════════════════
# Routes — FastAPI TestClient in TEST mode (offline, pre-seeded state)
# ═════════════════════════════════════════════════════════════════════════════
@pytest.fixture
def client_app():
    """An offline TestClient + the app, with a synthetic AtlasState pre-seeded.

    Setting app.state.testing before entering TestClient makes the lifespan skip all
    live startup (no network), so the routes serve the pre-seeded holder.
    """
    app = create_app()
    app.state.testing = True
    holder = StateHolder()
    holder.set(_synthetic_state())
    app.state.holder = holder
    app.state.manager = ConnectionManager()
    with TestClient(app) as client:
        yield client, app


def test_get_state_returns_full_section5(client_app):
    client, _app = client_app
    resp = client.get("/api/state")
    assert resp.status_code == 200
    body = resp.json()
    for key in SECTION_5_KEYS:
        assert key in body, f"missing §5 key: {key}"
    assert body["stance"] in ("AGGRESSIVE", "CAUTIOUS", "STANDDOWN")
    assert isinstance(body["active_alerts"], list)
    assert isinstance(body["btc"], dict) and "price" in body["btc"]


def test_get_state_503_when_not_warmed_up():
    """A holder that never got a state → honest 503 warming_up (not a None body)."""
    app = create_app()
    app.state.testing = True
    app.state.holder = StateHolder()           # never set()
    app.state.manager = ConnectionManager()
    with TestClient(app) as client:
        resp = client.get("/api/state")
        assert resp.status_code == 503
        assert resp.json() == {"status": "warming_up"}


def test_get_health_returns_valid_dict(client_app):
    client, _app = client_app
    resp = client.get("/api/health")
    assert resp.status_code == 200
    health = resp.json()
    for key in (
        "status", "uptime_seconds", "last_state_update", "seconds_since_state_update",
        "prices", "calendar_source", "news_feeds", "dashboard_clients", "now",
    ):
        assert key in health, f"missing health key: {key}"
    assert health["status"] in ("ok", "degraded")
    assert "btc" in health["prices"] and "xau" in health["prices"]
    assert health["dashboard_clients"] == 0     # no WS clients connected in this test


def test_health_reads_live_collector_not_held_state():
    """D3: /api/health must reflect the LIVE collector snapshot, not the (possibly
    stale) held AtlasState. Seed a held state whose prices are stale, attach a
    collector returning FRESH snapshots, and assert health reports btc not stale."""
    from config.settings import BTC_SYMBOL, XAU_SYMBOL

    app = create_app()
    app.state.testing = True
    holder = StateHolder()
    # Held state's prices are STALE — if health read this, it would report stale.
    stale_state = build_atlas_state(
        FIXED_NOW, _snap(stale=True), _snap(price=2000.0, stale=True),
        dxy=None, us10y=None,
    )
    holder.set(stale_state)
    app.state.holder = holder
    app.state.manager = ConnectionManager()
    # The live collector returns FRESH (is_stale False) snapshots.
    app.state.collector = _FakeCollector(
        {BTC_SYMBOL: _snap(), XAU_SYMBOL: _snap(price=2000.0)}
    )
    with TestClient(app) as client:
        resp = client.get("/api/health")
        assert resp.status_code == 200
        prices = resp.json()["prices"]
        assert prices["btc"]["is_stale"] is False    # proves it read the live collector
        assert prices["xau"]["is_stale"] is False


def test_root_index_points_at_endpoints(client_app):
    client, _app = client_app
    resp = client.get("/")
    assert resp.status_code == 200
    # After `npm run build`, "/" serves the built dashboard (HTML), not the JSON
    # index — the Session 8 one-command path. Only assert the JSON contract when the
    # dashboard hasn't been built (dev mode); either way the root must respond 200.
    if "application/json" not in resp.headers.get("content-type", ""):
        return
    body = resp.json()
    assert body["advisory_only"] is True        # ATLAS never executes trades (§2)
    assert body["endpoints"]["state"] == "/api/state"
    assert body["endpoints"]["websocket"] == "/ws"


def test_ws_sends_state_immediately_on_connect(client_app):
    client, _app = client_app
    with client.websocket_connect("/ws") as ws:
        data = ws.receive_json()
        for key in ("stance", "session_name", "btc_bias", "btc", "xau", "active_alerts"):
            assert key in data


def test_ws_two_clients_both_receive_and_are_counted(client_app):
    client, app = client_app
    with client.websocket_connect("/ws") as ws1:
        first = ws1.receive_json()
        assert "stance" in first
        with client.websocket_connect("/ws") as ws2:
            second = ws2.receive_json()
            assert "stance" in second
            # Both clients are tracked while their connections are open.
            assert app.state.manager.client_count == 2


# ═════════════════════════════════════════════════════════════════════════════
# Session 8 — dashboard enrichment (build_today_events + rebuilt-state keys)
# ═════════════════════════════════════════════════════════════════════════════
def test_build_today_events_status_flags_for_fixed_now():
    """For a fixed `now`, each event gets the right done/next/upcoming flag + shape."""
    now = datetime(2026, 6, 25, 18, 0, tzinfo=DHAKA)
    events = [
        {  # 09:00 — already passed → done
            "name": "Asia PMI", "datetime_dhaka": "2026-06-25T09:00:00+06:00",
            "tier": 3, "btc_dir_if_hot": "mixed", "xau_dir_if_hot": "mixed",
        },
        {  # 18:30 — soonest upcoming, matches next_event_name → next
            "name": "US CPI", "datetime_dhaka": "2026-06-25T18:30:00+06:00",
            "tier": 1, "btc_dir_if_hot": "bearish", "xau_dir_if_hot": "bullish",
        },
        {  # 21:00 — upcoming but not the counted-down event → upcoming
            "name": "Late PMI", "datetime_dhaka": "2026-06-25T21:00:00+06:00",
            "tier": 3, "btc_dir_if_hot": "mixed", "xau_dir_if_hot": "mixed",
        },
    ]
    out = build_today_events(events, now, next_event_name="US CPI")

    assert [e["status"] for e in out] == ["done", "next", "upcoming"]
    # Display shape: time HH:MM, tier carried, §8 directions mapped to btc_dir/xau_dir.
    assert out[0]["time"] == "09:00"
    assert out[1]["time"] == "18:30"
    assert out[1]["tier"] == 1
    assert out[1]["btc_dir"] == "bearish" and out[1]["xau_dir"] == "bullish"
    assert set(out[0].keys()) == {"name", "time", "tier", "btc_dir", "xau_dir", "status"}


def test_build_today_events_no_next_when_name_absent():
    """If next_event_name doesn't match any event, nothing is flagged 'next'."""
    now = datetime(2026, 6, 25, 12, 0, tzinfo=DHAKA)
    events = [
        {"name": "US CPI", "datetime_dhaka": "2026-06-25T18:30:00+06:00", "tier": 1,
         "btc_dir_if_hot": "bearish", "xau_dir_if_hot": "bullish"},
    ]
    out = build_today_events(events, now, next_event_name=None)
    assert out[0]["status"] == "upcoming"     # future, but not the counted-down event
    assert all(e["status"] != "next" for e in out)


def test_build_current_state_includes_dashboard_enrichment():
    """The rebuilt state carries BOTH additive dashboard keys with valid shapes."""
    from config.settings import BTC_SYMBOL, XAU_SYMBOL

    app = create_app()
    app.state.collector = _FakeCollector(
        {BTC_SYMBOL: _snap(), XAU_SYMBOL: _snap(price=2000.0)}
    )
    state = _build_current_state(app)

    assert "day_schedule" in state and "today_events" in state
    # day_schedule = the 10 windows with exactly one active (CLAUDE.md §7).
    assert len(state["day_schedule"]) == 10
    assert sum(1 for w in state["day_schedule"] if w["status"] == "active") == 1
    for w in state["day_schedule"]:
        assert w["status"] in ("done", "active", "upcoming")
        assert "display_quality" in w
    # today_events carries the display shape and valid status flags.
    assert isinstance(state["today_events"], list)
    for ev in state["today_events"]:
        assert ev["status"] in ("done", "next", "upcoming")
        assert set(ev.keys()) == {"name", "time", "tier", "btc_dir", "xau_dir", "status"}


# ═════════════════════════════════════════════════════════════════════════════
# event_reaction_to_alert / merge_event_reactions (T4 surface — pure helpers)
# ═════════════════════════════════════════════════════════════════════════════
def _reaction(level: str, msg: str = "Core CPI HOT +0.4pp beat", time: str = "18:30") -> dict:
    """A minimal surprise-reaction dict (only the keys the helpers read)."""
    return {"level": level, "time": time, "phrase": msg}


def test_event_reaction_to_alert_shock_is_danger():
    alert = event_reaction_to_alert(_reaction("SHOCK"))
    assert alert == {"type": "DANGER", "time": "18:30", "msg": "Core CPI HOT +0.4pp beat"}


def test_event_reaction_to_alert_non_shock_is_warning():
    for level in ("BEAT", "STRONG"):
        alert = event_reaction_to_alert(_reaction(level))
        assert alert["type"] == "WARNING"


def test_merge_event_reactions_appends_onto_feed():
    alerts = [{"type": "INFO", "time": "17:00", "msg": "clean structure"}]
    reactions = [_reaction("STRONG", msg="CPI reaction")]
    merged = merge_event_reactions(alerts, reactions)
    assert len(merged) == 2
    assert merged[0]["msg"] == "clean structure"        # original preserved, in order
    assert merged[1]["msg"] == "CPI reaction"
    assert merged[1]["type"] == "WARNING"


def test_merge_event_reactions_dedupes_by_msg():
    # A reaction whose msg already appears in the feed is NOT appended twice.
    alerts = [{"type": "WARNING", "time": "18:30", "msg": "dup phrase"}]
    reactions = [_reaction("SHOCK", msg="dup phrase")]
    merged = merge_event_reactions(alerts, reactions)
    assert len(merged) == 1
    assert merged[0]["msg"] == "dup phrase"


def test_merge_event_reactions_empty_is_passthrough():
    alerts = [{"type": "INFO", "time": "17:00", "msg": "x"}]
    assert merge_event_reactions(alerts, []) == alerts


# ── _shutdown_lifespan: the failed-startup cleanup path (fix #15) ─────────────
def test_shutdown_lifespan_safe_on_partial_state():
    import types

    from src.outputs import api

    app = types.SimpleNamespace(
        state=types.SimpleNamespace(background_tasks=[], scheduler=None, collector=None)
    )
    asyncio.run(api._shutdown_lifespan(app))   # must not raise on empty/partial state


def test_shutdown_lifespan_cancels_tasks_and_stops_collector():
    import types

    from src.outputs import api

    async def _run():
        started = asyncio.Event()

        async def _never():
            started.set()
            await asyncio.sleep(3600)

        task = asyncio.create_task(_never())
        await started.wait()   # ensure it's actually running before we tear down

        class _Col:
            stopped = False

            def stop(self):
                self.stopped = True

        col = _Col()
        app = types.SimpleNamespace(
            state=types.SimpleNamespace(background_tasks=[task], scheduler=None, collector=col)
        )
        await api._shutdown_lifespan(app)
        assert task.cancelled() or task.done()   # the leaked task is cancelled + awaited
        assert col.stopped is True               # the collector is stopped

    asyncio.run(_run())
