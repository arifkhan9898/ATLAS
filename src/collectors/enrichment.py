"""ATLAS — attach the slower, optional enrichment blocks to the price snapshots.

ONE place every AtlasState builder calls (api rebuild loop, morning brief, catch-up
brief) so the dashboard and the alerts always see the same inputs:
  • btc["derivatives"] — funding / OI / long-short crowding (accuracy #4)
Each block is fresh-gated by its collector (None when unavailable) and the snapshot
dicts are COPIED, never mutated, so the collector's own state is untouched.
"""
from __future__ import annotations

from datetime import datetime

from src.collectors.derivatives import get_derivatives_snapshot


def enrich_snapshots(btc_snap: dict, xau_snap: dict, now: datetime) -> tuple[dict, dict]:
    """Return (btc, xau) copies carrying the enrichment blocks."""
    btc = dict(btc_snap)
    xau = dict(xau_snap)
    btc["derivatives"] = get_derivatives_snapshot(now)
    return btc, xau
