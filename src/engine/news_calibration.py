"""ATLAS — news-score calibration (accuracy #10). Pure, network-free.

The 1–5 headline score and the §8 direction table were hand-built. This grades them:
each logged headline is paired with the outcome log's price samples (the nearest
sample at the time it was seen and +h minutes later) to measure

  • how far price moved (|move|) per score, against the UNCONDITIONAL mean |move| of
    any h-minute window in the same period (``vs_base`` > 1 = the score finds movers);
  • for directional calls (bullish/bearish), the hit rate and mean signed edge.

Nothing here changes scoring; it produces the evidence to re-tune it.
"""
from __future__ import annotations

from bisect import bisect_left
from datetime import datetime

ASSETS = ("btc", "xau")


def _epoch(ts: str | datetime) -> float | None:
    try:
        dt = ts if isinstance(ts, datetime) else datetime.fromisoformat(str(ts))
        return dt.timestamp()
    except (TypeError, ValueError):
        return None


def price_series(predictions: list[dict], asset: str) -> tuple[list[float], list[float]]:
    """(times, prices) for one asset from the outcome log, stale samples dropped."""
    pts = []
    for r in predictions:
        a = r.get(asset) or {}
        t = _epoch(r.get("ts"))
        price = a.get("price")
        if t is None or a.get("stale") or not price:
            continue
        pts.append((t, float(price)))
    pts.sort()
    return [t for t, _ in pts], [p for _, p in pts]


def price_at(times: list[float], prices: list[float], t: float, tol_s: float) -> float | None:
    """Price of the sample nearest ``t`` if within ``tol_s`` seconds, else None."""
    if not times:
        return None
    i = bisect_left(times, t)
    best = None
    for j in (i - 1, i):
        if 0 <= j < len(times) and abs(times[j] - t) <= tol_s:
            if best is None or abs(times[j] - t) < abs(times[best] - t):
                best = j
    return None if best is None else prices[best]


def grade_headlines(
    headlines: list[dict], predictions: list[dict], horizons: tuple, tolerance_min: float,
    flat_pct: dict,
) -> list[dict]:
    """One row per (headline, asset, horizon) with a resolvable move."""
    tol = tolerance_min * 60
    series = {a: price_series(predictions, a) for a in ASSETS}
    rows = []
    for h in headlines:
        t0 = _epoch(h.get("seen_at") or h.get("ts"))
        if t0 is None:
            continue
        for asset in ASSETS:
            times, prices = series[asset]
            p0 = price_at(times, prices, t0, tol)
            if p0 is None:
                continue
            for hz in horizons:
                p1 = price_at(times, prices, t0 + hz * 60, tol)
                if p1 is None:
                    continue
                move = (p1 - p0) / p0 * 100.0
                direction = h.get(f"{asset}_dir", "mixed")
                row = {"score": h.get("score"), "asset": asset, "horizon": hz,
                       "move": move, "abs_move": abs(move), "dir": direction,
                       "result": None, "edge": None}
                if direction in ("bullish", "bearish"):
                    edge = move if direction == "bullish" else -move
                    band = flat_pct.get(asset, 0.0)
                    row["edge"] = edge
                    row["result"] = "hit" if edge > band else ("miss" if edge < -band else "flat")
                rows.append(row)
    return rows


def baseline_abs_moves(predictions: list[dict], horizons: tuple, tolerance_min: float) -> dict:
    """{asset: {h: mean |move|}} over every logged sample used as a start point."""
    tol = tolerance_min * 60
    out: dict = {}
    for asset in ASSETS:
        times, prices = price_series(predictions, asset)
        out[asset] = {}
        for hz in horizons:
            moves = []
            for t, p in zip(times, prices):
                p1 = price_at(times, prices, t + hz * 60, tol)
                if p1 is not None:
                    moves.append(abs((p1 - p) / p * 100.0))
            out[asset][hz] = sum(moves) / len(moves) if moves else None
    return out


def summarize_news(rows: list[dict], baseline: dict, min_samples: int) -> dict:
    """{asset: {h: {score: stats}}} — JSON-serialisable (keys are strings)."""
    out: dict = {}
    for asset in ASSETS:
        for hz in sorted({r["horizon"] for r in rows if r["asset"] == asset}):
            base = (baseline.get(asset) or {}).get(hz)
            block = {}
            for score in sorted({r["score"] for r in rows if r["asset"] == asset and r["horizon"] == hz}):
                sel = [r for r in rows if r["asset"] == asset and r["horizon"] == hz and r["score"] == score]
                mean_abs = sum(r["abs_move"] for r in sel) / len(sel)
                dirs = [r for r in sel if r["result"] is not None]
                hits = sum(r["result"] == "hit" for r in dirs)
                misses = sum(r["result"] == "miss" for r in dirs)
                block[str(score)] = {
                    "n": len(sel),
                    "mean_abs_move_pct": round(mean_abs, 4),
                    "vs_base": round(mean_abs / base, 2) if base else None,
                    "directional_n": len(dirs),
                    "hit_rate": round(hits / (hits + misses), 3) if hits + misses else None,
                    "mean_edge_pct": (round(sum(r["edge"] for r in dirs) / len(dirs), 4)
                                      if dirs else None),
                    "low_sample": len(sel) < min_samples,
                }
            out.setdefault(asset, {})[str(hz)] = {
                "baseline_abs_move_pct": round(base, 4) if base else None, "by_score": block}
    return out


def format_news_report(summary: dict, n_headlines: int, days: int) -> str:
    """Plain-text report (CLI / API)."""
    lines = [f"ATLAS NEWS-SCORE CALIBRATION — last {days} days, {n_headlines} logged headlines",
             "vs_base = mean |move| after headlines of that score ÷ mean |move| of any window "
             "(>1 = the score finds movers); hit = inferred direction right beyond the flat band", ""]
    names = {"btc": "BTC", "xau": "XAU (PAXG)"}
    for asset, by_h in summary.items():
        for hz, block in by_h.items():
            base = block["baseline_abs_move_pct"]
            lines.append(f"{names[asset]} +{hz}m  (baseline |move| "
                         f"{'—' if base is None else f'{base:.3f}%'})")
            for score, s in block["by_score"].items():
                hr = "—" if s["hit_rate"] is None else f"{s['hit_rate'] * 100:.0f}%"
                vb = "—" if s["vs_base"] is None else f"{s['vs_base']:.2f}x"
                low = "  (low sample)" if s["low_sample"] else ""
                lines.append(f"  score {score}: n={s['n']:<4} |move| {s['mean_abs_move_pct']:.3f}% "
                             f"({vb})  dir hit {hr} of {s['directional_n']}{low}")
            lines.append("")
    if not summary:
        lines.append("No headline could be paired with price samples yet.")
    return "\n".join(lines)
