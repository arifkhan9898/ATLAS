"""ATLAS — outcome scoring: was the stance / bias actually right? (pure, network-free)

The bias weights and thresholds in settings.py were hand-picked and never measured
against what price did next. This module grades the logged predictions
(``src/outputs/outcome_log.py``) so they can be calibrated from evidence.

Everything here is PURE (no I/O, no clock): records in → numbers out.

GRADING
  • A prediction record holds, per asset, the bias + strength + price at time t.
  • Forward price = the price in the record nearest t+h (within the match tolerance),
    or — for the "session" horizon — the LAST record of the same contiguous session
    window. No forward record (gap, process down, still in progress) → unresolved,
    skipped. A stale price at either end → skipped (never grade on frozen data).
  • Directional call (BULLISH / BEARISH): edge = sign × forward return %.
      edge >  flat → hit;  edge < −flat → miss;  otherwise flat (noise band).
    hit_rate = hits / (hits + misses) — flats excluded, reported separately.
  • A naive always-long baseline is graded on the same records so a hit rate is
    read against "just guess up", not against 50%.
"""
from __future__ import annotations

from bisect import bisect_left
from datetime import datetime, timedelta

ASSETS = ("btc", "xau")
_SIGN = {"BULLISH": 1, "BEARISH": -1}


# ═════════════════════════════════════════════════════════════════════════════
# Record construction (pure — the caller supplies state + now)
# ═════════════════════════════════════════════════════════════════════════════
def build_prediction_record(state: dict, now: datetime) -> dict | None:
    """Flatten one AtlasState into a compact prediction record, or None if unusable.

    None when either asset has no positive price (cold start) — nothing to grade.
    """
    btc = state.get("btc") or {}
    xau = state.get("xau") or {}
    try:
        btc_price = float(btc.get("price") or 0)
        xau_price = float(xau.get("price") or 0)
    except (TypeError, ValueError):
        return None
    if btc_price <= 0 or xau_price <= 0:
        return None

    def _htf(snap: dict) -> str | None:     # accuracy #3: HTF label at prediction time
        return (snap.get("htf") or {}).get("label")

    def _div(snap: dict) -> str | None:     # accuracy #5: CVD divergence at prediction
        return (snap.get("flow") or {}).get("divergence")

    liquidity = state.get("xau_liquidity") or {}
    market = state.get("xau_market") or {}
    raw = state.get("xau_bias_raw") or {}
    return {
        "ts": now.isoformat(),
        "stance": state.get("stance"),
        "session_name": state.get("session_name"),
        "session_quality": state.get("session_quality"),
        "news_risk_level": state.get("news_risk_level"),
        "weekend": now.weekday() >= 5,
        "btc": {
            "bias": state.get("btc_bias"),
            "strength": state.get("btc_bias_strength"),
            "price": btc_price,
            "stale": bool(btc.get("is_stale")),
            "htf": _htf(btc),
            "flow_div": _div(btc),
            "crowding": (btc.get("derivatives") or {}).get("crowding"),   # accuracy #4
            "components": state.get("btc_bias_components"),             # accuracy #2
        },
        "xau": {
            "bias": state.get("xau_bias"),
            "strength": state.get("xau_bias_strength"),
            "price": xau_price,
            "stale": bool(xau.get("is_stale")),
            "htf": _htf(xau),
            "flow_div": _div(xau),
            "liquidity": liquidity.get("status"),
            "dxy": (xau.get("dxy_trend") or {}).get("label"),            # accuracy #6
            "peg": (xau.get("peg") or {}).get("status"),                 # accuracy #8
            "components": state.get("xau_bias_components"),             # accuracy #2
            # accuracy #7: spot-gold session + the pre-suppression read, so the
            # suppressed closed-market signal can still be graded separately.
            "market_open": market.get("open", True),
            "bias_raw": raw.get("bias"),
            "strength_raw": raw.get("strength"),
        },
    }


# ═════════════════════════════════════════════════════════════════════════════
# Forward-record resolution
# ═════════════════════════════════════════════════════════════════════════════
def _ts(rec: dict) -> datetime:
    return datetime.fromisoformat(rec["ts"])


def _nearest_index(times: list[datetime], target: datetime, tolerance: timedelta) -> int | None:
    """Index of the time nearest ``target`` within ±tolerance (times sorted), else None."""
    i = bisect_left(times, target)
    best = None
    for j in (i - 1, i):
        if 0 <= j < len(times):
            gap = abs(times[j] - target)
            if gap <= tolerance and (best is None or gap < abs(times[best] - target)):
                best = j
    return best


def _session_end_index(
    records: list[dict], times: list[datetime], i: int, max_gap: timedelta
) -> int | None:
    """Last index of the contiguous same-session block starting at ``i``.

    The block ends at a session change or a logging gap > ``max_gap``. If it runs to
    the final record, the session may still be in progress → None (unresolved). A
    block of one record (i itself) has no forward point → None.
    """
    name = records[i].get("session_name")
    j = i
    while j + 1 < len(records):
        if records[j + 1].get("session_name") != name or times[j + 1] - times[j] > max_gap:
            return j if j > i else None
        j += 1
    return None  # reached the end of the log — session not finished


def forward_index(
    records: list[dict],
    times: list[datetime],
    i: int,
    horizon: int | str,
    tolerance_min: int,
    sample_min: int,
) -> int | None:
    """Resolve the forward record for record ``i`` at ``horizon`` (minutes or "session")."""
    tolerance = timedelta(minutes=tolerance_min)
    if horizon == "session":
        return _session_end_index(records, times, i, timedelta(minutes=sample_min) + tolerance)
    j = _nearest_index(times, times[i] + timedelta(minutes=int(horizon)), tolerance)
    return j if j is not None and j > i else None


# ═════════════════════════════════════════════════════════════════════════════
# Grading
# ═════════════════════════════════════════════════════════════════════════════
def htf_alignment(sign: int | None, htf_label: str | None) -> str | None:
    """with / against / flat for a directional call vs the HTF trend (None if unknown)."""
    if sign is None or htf_label not in ("UP", "DOWN", "FLAT"):
        return None
    if htf_label == "FLAT":
        return "flat"
    return "with" if (htf_label == "UP") == (sign > 0) else "against"


def divergence_alignment(sign: int | None, divergence: str | None) -> str | None:
    """with / against / none for a directional call vs the CVD divergence flag."""
    if sign is None:
        return None
    if divergence not in ("BULLISH", "BEARISH"):
        return "none"
    return "with" if (divergence == "BULLISH") == (sign > 0) else "against"


def classify(edge_pct: float, flat_pct: float) -> str:
    """hit / miss / flat for a directional call's signed edge."""
    if edge_pct > flat_pct:
        return "hit"
    if edge_pct < -flat_pct:
        return "miss"
    return "flat"


def grade_records(
    records: list[dict],
    horizons: tuple,
    flat_pct: dict[str, float],
    tolerance_min: int,
    sample_min: int,
) -> list[dict]:
    """Every resolvable (record, asset, horizon) → one graded row.

    ``flat_pct`` is keyed by asset ("btc" / "xau"). Rows carry the context needed for
    bucketing (strength, session, stance, weekend, liquidity) plus ``ret`` (forward
    return %), and for directional calls ``edge`` + ``result``.
    """
    records = sorted(records, key=_ts)
    times = [_ts(r) for r in records]
    rows: list[dict] = []
    for i, rec in enumerate(records):
        for horizon in horizons:
            j = forward_index(records, times, i, horizon, tolerance_min, sample_min)
            if j is None:
                continue
            fwd = records[j]
            for asset in ASSETS:
                a0, a1 = rec.get(asset) or {}, fwd.get(asset) or {}
                p0, p1 = a0.get("price"), a1.get("price")
                if not p0 or not p1 or a0.get("stale") or a1.get("stale"):
                    continue
                ret = (p1 - p0) / p0 * 100.0
                row = {
                    "asset": asset,
                    "horizon": horizon,
                    "bias": a0.get("bias"),
                    "strength": a0.get("strength"),
                    "stance": rec.get("stance"),
                    "session_name": rec.get("session_name"),
                    "weekend": bool(rec.get("weekend")),
                    "liquidity": a0.get("liquidity"),
                    "ret": ret,
                    "ts": rec.get("ts"),
                    "components": a0.get("components"),
                    # naive always-long baseline on the same record
                    "baseline": classify(ret, flat_pct[asset]),
                }
                # Closed spot-gold market (accuracy #7): the PUBLISHED call was NEUTRAL;
                # grade the raw read instead but keep it out of the published buckets.
                closed = a0.get("market_open") is False
                row["published"] = not closed
                if closed:
                    row["bias"] = a0.get("bias_raw")
                    row["strength"] = a0.get("strength_raw")
                sign = _SIGN.get(row["bias"])
                row["htf_alignment"] = htf_alignment(sign, a0.get("htf"))
                row["divergence"] = divergence_alignment(sign, a0.get("flow_div"))
                crowd = {"LONGS": "BULLISH", "SHORTS": "BEARISH"}.get(a0.get("crowding"))
                row["crowding"] = (None if asset != "btc"
                                   else divergence_alignment(sign, crowd))
                # gold vs the dollar: "with" = the call agrees with the INVERSE DXY move
                inv = {"UP": "BEARISH", "DOWN": "BULLISH"}.get(a0.get("dxy"))
                row["dxy"] = (None if asset != "xau"
                              else divergence_alignment(sign, inv))
                if sign is not None:
                    row["edge"] = sign * ret
                    row["result"] = classify(row["edge"], flat_pct[asset])
                rows.append(row)
    return rows


def _band_label(strength, bands: tuple) -> str | None:
    if not isinstance(strength, (int, float)):
        return None
    for lo, hi in bands:
        if lo <= strength < hi:
            return f"{lo}-{min(hi, 100)}"
    return None


def _stats(rows: list[dict], min_samples: int) -> dict:
    hits = sum(r["result"] == "hit" for r in rows)
    misses = sum(r["result"] == "miss" for r in rows)
    flats = sum(r["result"] == "flat" for r in rows)
    decided = hits + misses
    return {
        "n": len(rows),
        "hits": hits,
        "misses": misses,
        "flats": flats,
        "hit_rate": round(hits / decided, 3) if decided else None,
        "mean_edge_pct": round(sum(r["edge"] for r in rows) / len(rows), 4) if rows else None,
        "low_sample": len(rows) < min_samples,
    }


def summarize(rows: list[dict], bands: tuple, min_samples: int) -> dict:
    """Bucket graded rows into the accuracy report (JSON-serialisable).

    Shape: {asset: {horizon: {
        "all": stats, "baseline_long_hit_rate": float|None,
        "by_strength": {band: stats}, "by_session": {name: stats},
        "by_stance": {stance: stats}, "weekend": stats, "weekday": stats,
        "neutral": {"n", "mean_abs_move_pct"}}}}
    """
    out: dict = {}
    for asset in ASSETS:
        asset_rows = [r for r in rows if r["asset"] == asset]
        horizons = sorted({r["horizon"] for r in asset_rows}, key=lambda h: (isinstance(h, str), h))
        out[asset] = {}
        for horizon in horizons:
            all_hr = [r for r in asset_rows if r["horizon"] == horizon]
            hr = [r for r in all_hr if r.get("published", True)]
            directional = [r for r in hr if "result" in r]
            neutral = [r for r in hr if "result" not in r]
            closed_raw = [r for r in all_hr if not r.get("published", True) and "result" in r]
            base_hits = sum(r["baseline"] == "hit" for r in hr)
            base_misses = sum(r["baseline"] == "miss" for r in hr)

            def group(key_fn):
                groups: dict[str, list] = {}
                for r in directional:
                    k = key_fn(r)
                    if k is not None:
                        groups.setdefault(str(k), []).append(r)
                return {k: _stats(v, min_samples) for k, v in sorted(groups.items())}

            out[asset][str(horizon)] = {
                "all": _stats(directional, min_samples),
                "baseline_long_hit_rate": (
                    round(base_hits / (base_hits + base_misses), 3)
                    if base_hits + base_misses else None
                ),
                "by_strength": group(lambda r: _band_label(r["strength"], bands)),
                "by_session": group(lambda r: r["session_name"]),
                "by_stance": group(lambda r: r["stance"]),
                # accuracy #3: does trading WITH the 1h/4h trend actually beat against?
                "by_htf": group(lambda r: r.get("htf_alignment")),
                # accuracy #5: are calls opposed by a CVD divergence really worse?
                "by_divergence": group(lambda r: r.get("divergence")),
                # accuracy #4: calls WITH a crowded side ("with") should do worse
                "by_crowding": group(lambda r: r.get("crowding")),
                # accuracy #6: gold calls against the dollar ("with") should do better
                "by_dxy": group(lambda r: r.get("dxy")),
                "weekend": _stats([r for r in directional if r["weekend"]], min_samples),
                "weekday": _stats([r for r in directional if not r["weekend"]], min_samples),
                # Suppressed raw reads while spot gold was shut (XAU only) — evidence
                # for whether the suppression is right (it should show no edge).
                "closed_market_raw": _stats(closed_raw, min_samples),
                "neutral": {
                    "n": len(neutral),
                    "mean_abs_move_pct": (
                        round(sum(abs(r["ret"]) for r in neutral) / len(neutral), 4)
                        if neutral else None
                    ),
                },
            }
    return out


# ═════════════════════════════════════════════════════════════════════════════
# Plain-text report
# ═════════════════════════════════════════════════════════════════════════════
def _fmt_stats(label: str, s: dict) -> str:
    hr = "  —  " if s["hit_rate"] is None else f"{s['hit_rate'] * 100:5.1f}%"
    edge = "   —   " if s["mean_edge_pct"] is None else f"{s['mean_edge_pct']:+.3f}%"
    flag = "  (low sample)" if s["low_sample"] else ""
    return f"  {label:<22} n={s['n']:<5} hit {hr}  edge {edge}  flat {s['flats']}{flag}"


def format_report(summary: dict, n_records: int, days: int) -> str:
    """Human-readable accuracy report (CLI / future Telegram digest)."""
    lines = [f"ATLAS OUTCOME REPORT — last {days} days, {n_records} logged predictions",
             "hit = bias direction right beyond the flat band; edge = mean signed move "
             "in the bias direction", ""]
    names = {"btc": "BTC", "xau": "XAU (PAXG)"}
    for asset, by_h in summary.items():
        for horizon, block in by_h.items():
            h_label = "to session end" if horizon == "session" else f"+{int(horizon) // 60}h"
            base = block["baseline_long_hit_rate"]
            lines.append(
                f"{names[asset]} {h_label}  (naive always-long: "
                f"{'—' if base is None else f'{base * 100:.1f}%'})"
            )
            lines.append(_fmt_stats("ALL directional", block["all"]))
            for band, s in block["by_strength"].items():
                lines.append(_fmt_stats(f"strength {band}", s))
            for stance, s in block["by_stance"].items():
                lines.append(_fmt_stats(f"stance {stance}", s))
            for align, s in block.get("by_htf", {}).items():
                lines.append(_fmt_stats(f"HTF {align}", s))
            for align, s in block.get("by_divergence", {}).items():
                lines.append(_fmt_stats(f"CVD div {align}", s))
            for align, s in block.get("by_crowding", {}).items():
                lines.append(_fmt_stats(f"crowd {align}", s))
            for align, s in block.get("by_dxy", {}).items():
                lines.append(_fmt_stats(f"DXY {align}", s))
            lines.append(_fmt_stats("weekend", block["weekend"]))
            if block["closed_market_raw"]["n"]:
                lines.append(_fmt_stats("spot closed (raw)", block["closed_market_raw"]))
            lines.append("")
    if n_records == 0:
        lines.append("No predictions logged yet — the service records one every few minutes.")
    return "\n".join(lines)
