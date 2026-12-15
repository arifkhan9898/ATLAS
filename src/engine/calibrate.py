"""ATLAS — walk-forward calibration of the bias weights (accuracy #2). Pure + thin CLI.

The bias weights (VWAP 35 / momentum 25 / trend 25 / flow 15) and the neutral band
were hand-picked. Every logged prediction now carries its raw signal ``components``
(accuracy #2, brain.compute_asset_bias), and the outcome grader gives each one a
forward return — so past calls can be re-scored under other parameters.

Method (walk-forward, so the test data is always in the FUTURE of what picked the
parameters): rows sorted by time, split into CALIBRATE_FOLDS chunks; for fold i the
best (weights, band) on chunks[:i] — by edge per opportunity (Σ edge ÷ all rows, so
selectivity alone isn't rewarded), with at least
CALIBRATE_MIN_TRAIN_CALLS calls — is scored on chunk i next to the CURRENT settings.

Guard rails: refuses with ``status="insufficient"`` below CALIBRATE_MIN_ROWS; only
says ``suggest`` when the candidate beat current out-of-sample in a majority of folds
AND in total; never writes settings — a human applies a suggestion after review.
"""
from __future__ import annotations

import sys
from itertools import product

from config.settings import (
    BIAS_NEUTRAL_BAND,
    BIAS_WEIGHT_CVD,
    BIAS_WEIGHT_MOMENTUM,
    BIAS_WEIGHT_TREND,
    BIAS_WEIGHT_VWAP,
    CALIBRATE_BANDS,
    CALIBRATE_FOLDS,
    CALIBRATE_MIN_ROWS,
    CALIBRATE_MIN_TEST_CALLS,
    CALIBRATE_MIN_TRAIN_CALLS,
    CALIBRATE_REPORT_DAYS,
    CALIBRATE_WEIGHT_STEP,
)

SIGNALS = ("vwap", "momentum", "trend", "flow")
CURRENT = {"weights": (BIAS_WEIGHT_VWAP, BIAS_WEIGHT_MOMENTUM, BIAS_WEIGHT_TREND, BIAS_WEIGHT_CVD),
           "band": BIAS_NEUTRAL_BAND}


def usable_rows(rows: list[dict], asset: str, horizon) -> list[dict]:
    """Published graded rows with components for one asset/horizon, oldest first."""
    out = [r for r in rows
           if r.get("asset") == asset and r.get("horizon") == horizon
           and r.get("published", True) and isinstance(r.get("components"), dict)
           and all(isinstance(r["components"].get(k), (int, float)) for k in SIGNALS)]
    return sorted(out, key=lambda r: str(r.get("ts") or ""))


def evaluate(rows: list[dict], weights: tuple, band: float, flat_pct: float) -> dict:
    """Re-score every row under (weights, band) → call count, hit rate, mean edge."""
    calls = hits = misses = 0
    edge_sum = 0.0
    for r in rows:
        c = r["components"]
        score = sum(w * c[k] for w, k in zip(weights, SIGNALS))
        strength = abs(score) * 100 * float(c.get("multiplier") or 1.0)
        if strength < band or score == 0:
            continue
        edge = (1 if score > 0 else -1) * r["ret"]
        calls += 1
        edge_sum += edge
        if edge > flat_pct:
            hits += 1
        elif edge < -flat_pct:
            misses += 1
    return {"calls": calls, "hits": hits, "misses": misses,
            "hit_rate": round(hits / (hits + misses), 3) if hits + misses else None,
            "mean_edge_pct": round(edge_sum / calls, 4) if calls else None,
            "coverage": round(calls / len(rows), 3) if rows else 0.0,
            # the objective: edge earned per OPPORTUNITY (every row), so dropping calls
            # only helps when the dropped calls were net losers — selectivity alone
            # (fewer, slightly better calls) is not rewarded.
            "edge_per_row_pct": round(edge_sum / len(rows), 5) if rows else None}


def weight_grid(step: float = CALIBRATE_WEIGHT_STEP) -> list[tuple]:
    """Every 4-weight combination on the simplex at ``step`` resolution (sums to 1)."""
    n = round(1 / step)
    return [tuple(round(x * step, 4) for x in (a, b, c, n - a - b - c))
            for a, b, c in product(range(n + 1), repeat=3) if a + b + c <= n]


def best_params(rows: list[dict], flat_pct: float, grid: list[tuple], bands: tuple,
                min_calls: int) -> dict | None:
    """Highest edge per opportunity among params making at least ``min_calls`` calls."""
    best = None
    for weights, band in product(grid, bands):
        ev = evaluate(rows, weights, band, flat_pct)
        if ev["calls"] < min_calls or ev["edge_per_row_pct"] is None:
            continue
        if best is None or ev["edge_per_row_pct"] > best["train"]["edge_per_row_pct"]:
            best = {"weights": weights, "band": band, "train": ev}
    return best


def walk_forward(rows: list[dict], flat_pct: float, *, folds: int = CALIBRATE_FOLDS,
                 grid: list[tuple] | None = None, bands: tuple = CALIBRATE_BANDS,
                 min_rows: int = CALIBRATE_MIN_ROWS,
                 min_test_calls: int = CALIBRATE_MIN_TEST_CALLS,
                 min_train_calls: int = CALIBRATE_MIN_TRAIN_CALLS,
                 current: dict = CURRENT) -> dict:
    """The calibration verdict for one asset/horizon (JSON-serialisable)."""
    if len(rows) < min_rows:
        return {"status": "insufficient", "rows": len(rows), "need": min_rows,
                "message": f"only {len(rows)} graded calls with components — need {min_rows}; "
                           "keep collecting, no suggestion is made on thin data"}
    grid = grid or weight_grid()
    size = len(rows) // folds
    chunks = [rows[i * size:(i + 1) * size] for i in range(folds - 1)] + [rows[(folds - 1) * size:]]
    results = []
    for i in range(1, folds):
        train = [r for chunk in chunks[:i] for r in chunk]
        test = chunks[i]
        cand = best_params(train, flat_pct, grid, bands, min_train_calls)
        cur_test = evaluate(test, current["weights"], current["band"], flat_pct)
        if cand is None:
            continue
        cand_test = evaluate(test, cand["weights"], cand["band"], flat_pct)
        if cand_test["calls"] < min_test_calls or cur_test["calls"] < min_test_calls:
            continue
        results.append({"fold": i, "candidate": {"weights": cand["weights"], "band": cand["band"]},
                        "candidate_test": cand_test, "current_test": cur_test,
                        "candidate_better": cand_test["edge_per_row_pct"] > cur_test["edge_per_row_pct"]})
    if not results:
        return {"status": "insufficient", "rows": len(rows), "need": min_rows,
                "message": "no fold produced enough out-of-sample calls to compare"}
    wins = sum(r["candidate_better"] for r in results)

    def pooled(key):
        n = sum(r[key]["calls"] / r[key]["coverage"] for r in results if r[key]["coverage"])
        edge = sum(r[key]["mean_edge_pct"] * r[key]["calls"] for r in results)
        return round(edge / n, 5) if n else None

    cand_oos, cur_oos = pooled("candidate_test"), pooled("current_test")
    final = best_params(rows, flat_pct, grid, bands, min_train_calls)
    suggest = wins * 2 > len(results) and cand_oos is not None and cur_oos is not None \
        and cand_oos > cur_oos and final is not None
    return {
        "status": "suggest" if suggest else "keep_current",
        "rows": len(rows),
        "folds": results,
        "candidate_wins": wins,
        "folds_compared": len(results),
        "oos_edge_per_row_candidate": cand_oos,
        "oos_edge_per_row_current": cur_oos,
        "current": {"weights": current["weights"], "band": current["band"]},
        "suggested": ({"weights": dict(zip(SIGNALS, final["weights"])), "band": final["band"]}
                      if suggest else None),
    }


def format_verdict(asset: str, horizon, verdict: dict) -> str:
    lines = [f"ATLAS CALIBRATION — {asset.upper()} +{horizon}m — {verdict['rows']} calls"]
    if verdict["status"] == "insufficient":
        lines.append(f"  REFUSED: {verdict['message']}")
        return "\n".join(lines)
    for f in verdict["folds"]:
        lines.append(f"  fold {f['fold']}: candidate {f['candidate']['weights']} band {f['candidate']['band']}"
                     f" → edge {f['candidate_test']['mean_edge_pct']:+.4f}% ({f['candidate_test']['calls']} calls)"
                     f" vs current {f['current_test']['mean_edge_pct']:+.4f}% ({f['current_test']['calls']})")
    lines.append(f"  out-of-sample edge per opportunity: candidate {verdict['oos_edge_per_row_candidate']}"
                 f" vs current {verdict['oos_edge_per_row_current']}"
                 f" — candidate won {verdict['candidate_wins']}/{verdict['folds_compared']} folds")
    if verdict["status"] == "suggest":
        s = verdict["suggested"]
        lines.append(f"  SUGGESTION (review, then edit config/settings.py by hand): "
                     f"weights {s['weights']}, BIAS_NEUTRAL_BAND {s['band']}")
    else:
        lines.append("  KEEP CURRENT: no candidate beat the current settings out-of-sample")
    return "\n".join(lines)


def main(argv: list[str]) -> None:  # pragma: no cover — thin CLI over the local logs
    """python -m src.engine.calibrate [days] [btc|xau] [horizon minutes]"""
    from datetime import datetime, timedelta

    import pytz

    from config.settings import DHAKA_TZ, OUTCOME_MATCH_TOLERANCE_MINUTES, OUTCOME_SAMPLE_MINUTES
    from src.engine.outcomes import grade_records
    from src.outputs.outcome_log import FLAT_PCT, read_predictions

    days = int(argv[1]) if len(argv) > 1 else CALIBRATE_REPORT_DAYS
    assets = [argv[2]] if len(argv) > 2 else ["btc", "xau"]
    horizon = int(argv[3]) if len(argv) > 3 else 60
    now = datetime.now(pytz.timezone(DHAKA_TZ))
    records = read_predictions(now - timedelta(days=days), now)
    rows = grade_records(records, (horizon,), FLAT_PCT, OUTCOME_MATCH_TOLERANCE_MINUTES,
                         OUTCOME_SAMPLE_MINUTES)
    for asset in assets:
        verdict = walk_forward(usable_rows(rows, asset, horizon), FLAT_PCT[asset])
        print(format_verdict(asset, horizon, verdict))
        print()


if __name__ == "__main__":  # pragma: no cover
    main(sys.argv)
