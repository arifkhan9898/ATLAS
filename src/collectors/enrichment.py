"""ATLAS — attach the slower, optional enrichment blocks to the price snapshots.

ONE place every AtlasState builder calls (api rebuild loop, morning brief, catch-up
brief) so the dashboard and the alerts always see the same inputs:
  • btc["derivatives"] — funding / OI / long-short crowding (accuracy #4)
  • xau["dxy_trend"]   — ~2h DXY change, gold's inverse driver (accuracy #6)
  • xau["peg"]         — PAXG premium vs COMEX gold futures, de-peg flag (accuracy #8)
Each block is fresh-gated by its collector (None when unavailable) and the snapshot
dicts are COPIED, never mutated, so the collector's own state is untouched.
"""
from __future__ import annotations

from datetime import datetime

from src.collectors.derivatives import get_derivatives_snapshot
from src.collectors.gold_ref import get_peg_snapshot
from src.collectors.macro import get_dxy_trend


def enrich_snapshots(btc_snap: dict, xau_snap: dict, now: datetime) -> tuple[dict, dict]:
    """Return (btc, xau) copies carrying the enrichment blocks."""
    btc = dict(btc_snap)
    xau = dict(xau_snap)
    btc["derivatives"] = get_derivatives_snapshot(now)
    xau["dxy_trend"] = get_dxy_trend(now)
    xau["peg"] = get_peg_snapshot(now)
    return btc, xau
