"""Audit guard — the DISPLAYED stance must equal the COMPUTED stance.

Requested by the data-honesty audit pack (AUDIT_REPORT.md Addendum 4): prove that
the stance the trader sees on the dashboard is byte-for-byte the stance the brain
actually decided, on identical input — no silent drift anywhere along the pipeline:

    decide_stance (brain.py)
        → build_atlas_state["stance"]              (schema field)
        → _build_current_state (api.py)            (orchestrator: alert merges + enrichment)
        → holder.set → WS broadcast (JSON)         (the wire the dashboard consumes)
        → App.jsx state.stance → StanceBar STANCE_CFG[stance]   (render)

Two properties are asserted:

  (A) PIPELINE FIDELITY — the orchestrator + JSON wire never mutate the stance.
      For the SAME (now, snapshots), _build_current_state["stance"] equals
      build_atlas_state["stance"], and a JSON round-trip preserves it. Parametrised
      across the STANDDOWN / CAUTIOUS / AGGRESSIVE rungs. ``standdown_active`` must
      stay consistent with the stance too.

  (B) RENDER COVERAGE (the real "report any drift" guard) — the StanceBar maps the
      stance with ``STANCE_CFG[stance] || STANCE_CFG.CAUTIOUS``. If the brain ever
      emitted a stance string the frontend has no config key for, the UI would
      SILENTLY show CAUTIOUS → displayed != computed. So we pin decide_stance's
      COMPLETE return set and assert the frontend's STANCE_CFG (parsed straight from
      dashboard/src/theme.js) covers every one of them. If a future stance value is
      added to the brain without a matching UI config, this fails loudly.

Offline + deterministic: FakeCollector snapshots, api._now_dhaka pinned, and
brain.get_next_tier1_event monkeypatched so the news rung is controlled without a
network calendar. Mirrors the fixtures in tests/test_api.py / test_integration_pipeline.py.
"""
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from config.settings import BTC_SYMBOL, XAU_SYMBOL
from src.engine import brain
from src.engine.brain import build_atlas_state, decide_stance
from src.outputs import api
from src.outputs.api import _build_current_state, create_app

DHAKA = timezone(timedelta(hours=6))
# 2026-06-25 is a Thursday (weekday) 18:00 Dhaka = "London Core" → base GREEN, so a
# strong bias with no news headwind can legitimately reach AGGRESSIVE.
FIXED_NOW = datetime(2026, 6, 25, 18, 0, tzinfo=DHAKA)


def _snap(price: float, *, change_1h=0.0, change_24h=0.0, vwap=None, cvd=0.0,
          atr_pct=40.0, stale=False) -> dict:
    """A §5-shaped price snapshot (offline — no collector)."""
    vwap = price if vwap is None else vwap
    return {
        "price": price,
        "change_1h": change_1h,
        "change_24h": change_24h,
        "atr_pct": atr_pct,
        "vwap": vwap,
        "above_vwap": price >= vwap,
        "spark": [vwap, (vwap + price) / 2, price],
        "cvd": cvd,
        "is_stale": stale,
        "last_update": FIXED_NOW.isoformat(),
    }


class _FakeCollector:
    """Minimal PriceCollector stand-in — snapshot(symbol) returns a fixed dict."""

    def __init__(self, btc: dict, xau: dict) -> None:
        self._by_symbol = {BTC_SYMBOL: btc, XAU_SYMBOL: xau}

    def snapshot(self, symbol: str) -> dict:
        return self._by_symbol[symbol]


# ── The three stance rungs, each pinned by a controllable input ──────────────────
# STANDDOWN: Tier-1 news imminent (<=30m). CAUTIOUS: Tier-1 approaching (<=90m).
# AGGRESSIVE: no news + a strong BTC bias in a GREEN window.
_STRONG_BTC = _snap(105.0, change_1h=3.0, change_24h=8.0, vwap=100.0, cvd=50.0)
_NEUTRAL_XAU = _snap(2000.0, vwap=2000.0)

_SCENARIOS = {
    "STANDDOWN": {"next_tier1": (({"name": "US CPI", "tier": 1}, 10)),
                  "btc": _STRONG_BTC, "xau": _NEUTRAL_XAU},
    "CAUTIOUS":  {"next_tier1": (({"name": "US CPI", "tier": 1}, 60)),
                  "btc": _STRONG_BTC, "xau": _NEUTRAL_XAU},
    "AGGRESSIVE": {"next_tier1": (None, None),
                   "btc": _STRONG_BTC, "xau": _NEUTRAL_XAU},
}


@pytest.mark.parametrize("scenario", list(_SCENARIOS))
def test_displayed_stance_equals_computed_stance(scenario, monkeypatch):
    """(A) The stance on the wire == the stance the brain computed, for identical input."""
    cfg = _SCENARIOS[scenario]
    btc, xau = cfg["btc"], cfg["xau"]

    # Pin time + news so BOTH the reference call and the orchestrator see one input.
    monkeypatch.setattr(api, "_now_dhaka", lambda: FIXED_NOW)
    monkeypatch.setattr(brain, "get_next_tier1_event", lambda now: cfg["next_tier1"])

    # What the brain actually COMPUTED (the source of truth).
    computed = build_atlas_state(FIXED_NOW, btc, xau, dxy=None, us10y=None)

    # What the orchestrator hands to holder.set → WS broadcast (what the dashboard sees).
    app = create_app()
    app.state.collector = _FakeCollector(btc, xau)
    served = _build_current_state(app)

    # 1) The intended rung actually fired (coverage — the scenarios reach all three).
    assert computed["stance"] == scenario, (
        f"scenario {scenario!r} produced {computed['stance']!r} — fixture drift"
    )
    # 2) The orchestrator did NOT alter the stance the brain computed.
    assert served["stance"] == computed["stance"]
    assert served["standdown_active"] == computed["standdown_active"]
    assert served["standdown_active"] == (served["stance"] == "STANDDOWN")
    # 3) The JSON wire (exactly what the WebSocket transmits) preserves it verbatim.
    wire = json.loads(json.dumps(served))
    assert wire["stance"] == computed["stance"]
    assert wire["stance_reason"] == computed["stance_reason"]


def _decide_stance_return_set() -> set[str]:
    """Every distinct value decide_stance can return, by exercising each ladder rung."""
    seen = set()
    # Rung 1 — Tier-1 <= 30m → STANDDOWN.
    seen.add(decide_stance("GREEN", 0, 0, 10, 40.0, False)["stance"])
    # Rung 2 — RED session → STANDDOWN.
    seen.add(decide_stance("RED", 0, 0, None, None, False)["stance"])
    # Rung 3 — Tier-1 <= 90m → CAUTIOUS.
    seen.add(decide_stance("GREEN", 0, 0, 60, 40.0, False)["stance"])
    # Rung 4 — ATR spike → CAUTIOUS.
    seen.add(decide_stance("GREEN", 0, 0, None, 95.0, False)["stance"])
    # Rung 5 — stale → CAUTIOUS.
    seen.add(decide_stance("GREEN", 90, 90, None, 40.0, True)["stance"])
    # Rung 6 — GREEN + strong bias → AGGRESSIVE.
    seen.add(decide_stance("GREEN", 90, 10, None, 40.0, False)["stance"])
    # Rung 7 — GREEN, weak bias → CAUTIOUS (default).
    seen.add(decide_stance("GREEN", 10, 10, None, 40.0, False)["stance"])
    # YELLOW default → CAUTIOUS.
    seen.add(decide_stance("YELLOW", 90, 90, None, 40.0, False)["stance"])
    return seen


def _frontend_stance_cfg_keys() -> set[str]:
    """Parse the StanceBar's STANCE_CFG keys straight from dashboard/src/theme.js."""
    theme = Path(__file__).resolve().parents[1] / "dashboard" / "src" / "theme.js"
    text = theme.read_text(encoding="utf-8")
    block = re.search(r"STANCE_CFG\s*=\s*\{(.*?)\n\};", text, re.DOTALL)
    assert block, "STANCE_CFG block not found in theme.js — layout changed"
    return set(re.findall(r"(\w+)\s*:\s*\{", block.group(1)))


def test_decide_stance_returns_only_the_three_canonical_values():
    """The brain's stance vocabulary is EXACTLY the §5 set — nothing the UI can't map."""
    assert _decide_stance_return_set() == {"AGGRESSIVE", "CAUTIOUS", "STANDDOWN"}


def test_frontend_can_render_every_stance_the_brain_can_emit():
    """(B) Every stance the brain can compute has a StanceBar STANCE_CFG key.

    Guards the render-drift vector: STANCE_CFG[stance] || STANCE_CFG.CAUTIOUS would
    SILENTLY mask an unmapped stance as CAUTIOUS (displayed != computed). If the brain
    gains a new stance value without a matching UI config, this fails.
    """
    brain_stances = _decide_stance_return_set()
    ui_keys = _frontend_stance_cfg_keys()
    missing = brain_stances - ui_keys
    assert not missing, f"stances the dashboard cannot render (fall back to CAUTIOUS): {missing}"
