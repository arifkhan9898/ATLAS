# ATLAS — Implementation Plan (Defects + Tuning)

> Companion to [SYSTEM_ANALYSIS.md](SYSTEM_ANALYSIS.md). Sequenced, verifiable plan to
> action the audit's ❌ Defects and 🔧 Tuning items. **Nothing here is applied yet.**
> Every step lists the exact change, the tests to add/update, and a **verification gate**
> (command + expected result) that must pass before moving on.
>
> **Golden rules carried from CLAUDE.md:** no magic numbers (constants → `config/settings.py`),
> two-layer purity (pure Layer A is unit-tested, async Layer B is thin), ATLAS never
> trades, all times Dhaka. Each pure-function change gets a unit test in the same commit.

---

## Conventions for every step

- **Verify-before-proceed:** do not start step N+1 until step N's gate is green.
- **Baseline test command:** `python -m pytest -q` (currently **257 passed**).
- **Live re-check:** the service is long-running; after backend changes, restart it
  (`python -m src.main`) and read `/api/state`, `/api/health`, `/ws`.
- **Rollback:** each step is an isolated commit; `git revert <sha>` undoes one item.

---

## Phase 0 — Setup & green baseline

| Step | Action | Verification gate |
|---|---|---|
| 0.1 | Create a working branch off `main`: `git checkout -b fix/audit-actions` | `git status` clean on new branch |
| 0.2 | Capture baseline: `python -m pytest -q` | **257 passed**, 0 failed |
| 0.3 | Snapshot current live behavior to compare against later: `curl -s localhost:8000/api/state > before_state.json`; `curl -s localhost:8000/api/health > before_health.json` | both files non-empty, valid JSON |

> Decision point before Phase 2: the per-asset PAXG bias values (T1) are the one place
> human judgement is needed — see the table in **T1**. Confirm or adjust those numbers.

---

## Phase 1 — Defects (low-risk, highest value first)

### D1 — FOMC tier misclassification *(Major)* — calendar-side, do NOT edit the shared keyword list

**Problem.** `classify_tier` does substring matching against `TIER_1_KEYWORDS` (which
contains bare `"fomc"`) before `TIER_2_KEYWORDS`, so the live feed's six
`"FOMC Member … Speaks"` (Low-impact) rows resolve to **Tier 1** and trigger false
standdowns. Confirmed in this week's live feed.

**Why not the report's "drop 'fomc'" fix:** `TIER_1_KEYWORDS` is **shared** with
[scorer.py:39](../src/engine/scorer.py#L39) (breaking-news scoring, word-boundary
match). Editing the list would weaken FOMC *news* detection. Fix in `classify_tier` only.

**Change** — [calendar.py:174-194](../src/collectors/calendar.py#L174), add guards before the Tier-1 substring check:
```python
def classify_tier(title: str, raw_impact: str) -> int:
    text = (title or "").lower()
    # Fed-speak / governor speeches are Tier 2 (CLAUDE.md §8), NOT the Tier-1 standdown
    # set — even though the title contains "fomc". Guard before the substring match.
    if "fomc member" in text or ("member" in text and "speak" in text):
        return 2
    # GDP Advance is the Tier-1 growth print, but Forex Factory titles it
    # "Advance GDP q/q" (reversed) so the curated "gdp advance" keyword misses it.
    if ("gdp" in text or "gross domestic" in text) and "advance" in text:
        return 1
    if any(kw in text for kw in TIER_1_KEYWORDS):
        return 1
    if any(kw in text for kw in TIER_2_KEYWORDS):
        return 2
    return 2 if (raw_impact or "").strip().lower() == "high" else 3
```
> This also fixes the **GDP-Advance tier-order miss** discovered during planning
> (curated `"gdp advance"` ≠ feed's `"Advance GDP q/q"`). Still calendar-only — scorer untouched.

**Tests to add** — [tests/test_calendar.py](../tests/test_calendar.py) (classify_tier block ~line 113):
```python
assert cal.classify_tier("FOMC Member Williams Speaks", "Low") == 2     # was 1 (bug)
assert cal.classify_tier("FOMC Member Waller Speaks", "Low") == 2
assert cal.classify_tier("Core PCE Price Index m/m", "High") == 1        # genuine T1 preserved
assert cal.classify_tier("FOMC Statement", "High") == 1                  # decision preserved
assert cal.classify_tier("Federal Funds Rate", "High") == 1
assert cal.classify_tier("Advance GDP q/q", "High") == 1                 # order-robust
assert cal.classify_tier("Final GDP q/q", "High") == 2                   # not the standdown set
```

**Verification gate.**
1. `python -m pytest tests/test_calendar.py -q` → all pass (incl. new cases).
2. Live proof: `python -m src.collectors.calendar` then inspect the printed Tier-1 list,
   **or** run:
   ```bash
   python -c "import asyncio; from src.collectors import calendar as c; from datetime import datetime; import pytz; asyncio.run(c.refresh_calendar(datetime.now(pytz.timezone('Asia/Dhaka')))); now=datetime.now(pytz.timezone('Asia/Dhaka')); print([e['name'] for e in c.get_events_for_day(now) if e['tier']==1])"
   ```
   **Expected:** zero `"FOMC Member … Speaks"` entries in the Tier-1 list (only genuine
   Tier-1 like Core PCE). Before the fix this week's list contained 6 spurious speeches.

> **Apply D8 together with D1** — the D1 test `classify_tier("Federal Funds Rate","High")==1`
> only passes once D8 (below) lands.

---

### D8 — Genuine FOMC rate decision silently mis-tiered to Tier 2 *(Major — found during verification)*

**Problem.** `TIER_1_KEYWORDS` contains `"fed funds rate"`, but Forex Factory titles the
decision **"Federal Funds Rate"** — and `"fed funds rate"` is **not a substring** of
`"federal funds rate"` ("federal" ≠ "fed "). So `classify_tier("Federal Funds Rate","High")`
returns **2**, not 1: ATLAS does **not** stand down for the actual Fed rate decision. This is
the *under-firing* direction (worse than D1's over-firing). `derive_directional_bias` and
`_TYPE_CODE_MAP` already key on the correct `"federal funds"`, so only the tier was wrong.

**Change (ADDITIVE — do NOT replace).** [settings.py:208](../config/settings.py#L208): the
keyword list is shared with the news [scorer.py:39](../src/engine/scorer.py#L39), so **add**
`"federal funds rate"` and **keep** `"fed funds rate"` (a phrasing news may still use):
```python
    "rate decision", "interest rate decision", "fed funds rate", "federal funds rate",
```
> Strictly non-degrading: additive only — every prior match still fires, plus the real
> decision title now classifies Tier 1 in both the calendar and the news scorer.

**Test** — [tests/test_calendar.py](../tests/test_calendar.py): `classify_tier("Federal Funds Rate","High") == 1`
(the same assertion listed under D1).

**Verification gate.** `python -m pytest tests/test_calendar.py tests/test_config.py -q` green;
spot-check `classify_tier("Federal Funds Rate","High")` → `1`.

---

### D2 — Live GDP Advance loses directional bias *(Minor)*

**Problem.** `derive_directional_bias` returns `("mixed","mixed")` for all GDP, but the
hardcoded fallback encodes GDP Advance as `("bullish","bearish")`. Same event, different
edge by source. **Note:** the existing test [test_calendar.py:161](../tests/test_calendar.py#L161)
currently *codifies the bug* (`"Advance GDP q/q" → ("mixed","mixed")`) and must be updated.

**Change** — [calendar.py:222](../src/collectors/calendar.py#L222), in `derive_directional_bias`:
```python
    if any(kw in text for kw in _GROWTH_KW):
        # GDP Advance (strong growth) → BTC bullish / XAU bearish (USD up), matching
        # events_2026.py. Other GDP prints (Final/Prelim) stay direction-neutral.
        if "advance" in text:
            return ("bullish", "bearish")
        return ("mixed", "mixed")
```

**Tests** — update the one existing case + add the negative case:
```python
assert cal.derive_directional_bias("Advance GDP q/q") == ("bullish", "bearish")  # UPDATED
assert cal.derive_directional_bias("Final GDP q/q") == ("mixed", "mixed")        # NEW
```

**Verification gate.**
1. `python -m pytest tests/test_calendar.py -q` → green.
2. Parity check: a live `Advance GDP` now matches `events_2026.py`'s `("bullish","bearish")`
   ([events_2026.py:87](../config/events_2026.py#L87)).

---

### D3 — `/api/health` reports staleness from up-to-30s-old held state *(Minor)*

**Problem.** `get_health` reads `btc`/`xau` from the held `AtlasState` (rebuilt every
`STATE_REBUILD_SECONDS=30`), so freshness lags reality by up to 30s — contradicting the
endpoint's "operational truth" purpose. The pure `assemble_health` is fine; only the
route's data sourcing is wrong.

**Change** — [api.py:615-632](../src/outputs/api.py#L615), source live snapshots when the collector exists:
```python
    @app.get("/api/health")
    async def get_health(request: Request):
        app_state = request.app.state
        held = app_state.holder.get()
        collector = getattr(app_state, "collector", None)
        if collector is not None:
            try:
                btc_snap = collector.snapshot(BTC_SYMBOL)
                xau_snap = collector.snapshot(XAU_SYMBOL)
            except KeyError:
                btc_snap = (held or {}).get("btc", {}) or {}
                xau_snap = (held or {}).get("xau", {}) or {}
        else:
            btc_snap = (held or {}).get("btc", {}) or {}
            xau_snap = (held or {}).get("xau", {}) or {}
        health = assemble_health(btc_snap=btc_snap, xau_snap=xau_snap, ...)  # unchanged args
        return JSONResponse(content=health)
```
> `assemble_health` (pure) is unchanged — test mode (`collector=None`) still falls back to
> held state, so existing offline tests keep passing.

**Tests** — [tests/test_api.py](../tests/test_api.py): add a fake collector exposing
`snapshot()` returning a fresh snap; assert `/api/health` `prices.btc.is_stale` reflects
the live snapshot, not the (stale) pre-seeded held state.

**Verification gate.**
1. `python -m pytest tests/test_api.py -q` → green (existing + new).
2. Live: `curl -s localhost:8000/api/health` twice ~5s apart → `seconds_since_state_update`
   for prices tracks real message time; a quiet-then-active asset is not falsely `degraded`.

---

### D4 / D5 / D6 — Documentation drift in CLAUDE.md *(Cosmetic — do D6 LAST)*

| Item | Edit in [CLAUDE.md](../CLAUDE.md) | Verification |
|---|---|---|
| D4 | §3 & §6: "Forex Factory (scrape)" → "faireconomy weekly JSON feed (Forex Factory data)" | matches [settings.py:109](../config/settings.py#L109) (`resp.json()`, no scrape) |
| D5 | §6 breaking-news row: replace the stale 3-feed list with the 10 shipped feeds | matches [settings.py:119-150](../config/settings.py#L119) |
| D6 | §13 Progress Log: Session 7 "24 passing", and the suite total → the **final** count after all new tests land | run `python -m pytest -q` at the very end; write that number |

> D6 is done at the end of the project so the recorded test count is final.

### D7 — `SESSION_QUALITIES` unused in `src/` *(Cosmetic)*

**No runtime change.** It is the validation oracle used by tests. *Optional:* add a
one-line comment at [settings.py:52](../config/settings.py#L52) noting "test oracle".
No verification needed beyond the suite staying green.

---

## Phase 2 — High-value tuning: per-asset bias calibration (T1)

This is the headline BTC-vs-PAXG fix and the only structural change. It makes
`compute_asset_bias` aware of which asset it is scoring so PAXG's smaller moves are
normalized against PAXG's own scale (today gold is pinned near NEUTRAL — live XAU was
`NEUTRAL 3`).

### T1 — Per-asset bias full-vote percentages *(High)*

**Decision point — confirm these values** (full-vote = the % move that counts as a full ±1):

| Signal | Constant (BTC, unchanged) | Recommended PAXG | Rationale |
|---|---|---|---|
| VWAP position | `BIAS_VWAP_FULL_PCT = 1.0` | **0.4** | PAXG trades much closer to VWAP; 1% is a large gold deviation |
| 1h momentum | `BIAS_MOMENTUM_FULL_PCT = 1.0` | **0.3** | 1%/1h is routine for BTC, rare for gold |
| 24h trend | `BIAS_TREND_FULL_PCT = 3.0` | **1.5** | 3%/day is normal BTC, extreme gold |

> Weights (`BIAS_WEIGHT_*`, summing to 1.0) are **unchanged** — only the normalization
> denominators differ per asset, so the sum-to-1 invariant and `strength = |score|*100`
> range are preserved.

**Change A** — [settings.py:73-75](../config/settings.py#L73): keep the BTC scalars as the
default and add a per-symbol override map:
```python
# Per-asset overrides for the bias full-vote normalisation. Absent symbol → the
# default (BTC) scalars above. PAXG's smaller ranges need tighter denominators so
# gold's genuine moves aren't compressed toward NEUTRAL (SYSTEM_ANALYSIS.md §3, T1).
BIAS_FULL_PCT_BY_SYMBOL: dict[str, dict[str, float]] = {
    XAU_SYMBOL: {"vwap": 0.4, "momentum": 0.3, "trend": 1.5},
}
```

**Change B** — [brain.py:111](../src/engine/brain.py#L111): add an optional `symbol` arg and
resolve the three denominators from the map (default = current constants), then use them
at lines 142/146/148. Default `symbol=None` ⇒ identical to today (back-compat).

**Change C** — [brain.py:484-485](../src/engine/brain.py#L484): pass the symbols:
```python
    btc_bias = compute_asset_bias(btc_snapshot, symbol=BTC_SYMBOL)
    xau_bias = compute_asset_bias(xau_snapshot, symbol=XAU_SYMBOL)
```

**Tests** — [tests/test_brain.py](../tests/test_brain.py):
- Existing positional calls (`compute_asset_bias(snap(...))`) must still pass unchanged
  (proves back-compat of the default).
- New: same PAXG snapshot (e.g. +0.8% 24h, 0.3% above VWAP) scored with `symbol=XAU_SYMBOL`
  yields a **higher strength** than with the default — assert the inequality and that BTC
  with `symbol=BTC_SYMBOL` equals the default-arg result.

**Verification gate.**
1. `python -m pytest -q` → all green (back-compat + new cases).
2. Live: restart, `curl -s localhost:8000/api/state | python -c "import sys,json;d=json.load(sys.stdin);print(d['xau_bias'],d['xau_bias_strength'],'|',d['btc_bias'],d['btc_bias_strength'])"`
   **Expected:** XAU strength is materially higher than the ~3 baseline for a comparable
   move; BTC unchanged vs `before_state.json`.

---

## Phase 3 — Medium tuning

### T2 — Per-asset / magnitude-aware CVD *(Medium — careful: weight-sum invariant)*

**Problem.** `flow_sig = _sign(cvd)` with a shared `BIAS_WEIGHT_CVD=0.15`: PAXG CVD (~3.7)
is ~20× smaller than BTC's (~73.6), so one thin print flips gold's flow vote with full
authority. **Do not** simply lower PAXG's CVD weight — the four weights must sum to 1.0
([settings.py:64-71](../config/settings.py#L64)); changing one alone shrinks the score range.

**Recommended low-risk interim** — a min-magnitude gate (keeps weights intact):
- Add `CVD_MIN_MAGNITUDE_BY_SYMBOL = {XAU_SYMBOL: <floor>}` to settings.
- In `compute_asset_bias`, `flow_sig = _sign(cvd) if abs(cvd) >= floor else 0` (default floor 0 ⇒ unchanged for BTC).

**Tests** — `compute_asset_bias` with a tiny PAXG `cvd` below the floor → `flow_sig` contributes 0
(bias reason omits "order flow"); above floor → unchanged.

**Verification gate.** `python -m pytest -q` green; live XAU bias reason no longer flips
"order flow" on near-zero CVD. *(Full per-asset CVD distribution normalization is deferred —
see T4 / future work.)*

### T3 — Widen the staleness margin *(Medium)*

**Change** — [settings.py:97](../config/settings.py#L97): `STALE_SECONDS = 30` → **45** (or 60).
`STATE_REBUILD_SECONDS` stays 30, restoring margin so a quiet symbol doesn't flap `is_stale`
at a rebuild boundary. **Not per-asset** — both symbols share one combined stream and stale
together (verified live).

**Verification gate.** `python -m pytest -q` green (no test pins 30; `snapshot()` reads the
constant at [prices.py:444](../src/collectors/prices.py#L444)). Live: forced-staleness demo
in `python -m src.collectors.prices` still flips `is_stale=True` after `STALE_SECONDS*2`.

### T7 — Activate the source-credibility dock *(Medium)*

**Problem.** `SOURCE_CREDIBILITY_DOCK=0.8` but the lowest feed weight is exactly `0.8`, so
`0.8 < 0.8` never docks ([scorer.py:203](../src/engine/scorer.py#L203)).

**Change** — [settings.py:149](../config/settings.py#L149): lower the weakest crypto-only feed
(Cointelegraph) `0.8 → 0.75` (or document the dock as forward-looking and leave as-is).

**Tests** — [tests/test_scorer.py](../tests/test_scorer.py): `score_headline(<tier-1 text>, 0.75)`
returns base-1 (e.g. a lone Tier-1 → 3, below `ALERT_SCORE_MIN`).

**Verification gate.** `python -m pytest tests/test_scorer.py -q` green.

### T8 — Harden the calendar country filter *(Medium/Low)*

**Change** — [calendar.py:147](../src/collectors/calendar.py#L147): accept a set of US labels
(`{"USD","US","United States"}`, case-insensitive) instead of exact `== "USD"`; back it with a
`CALENDAR_COUNTRY_LABELS` set in settings. Prevents a feed relabel from silently forcing
permanent fallback.

**Tests** — `parse_feed_entry` accepts `"US"`/`"United States"` variants, still rejects `"EUR"`.

**Verification gate.** `python -m pytest tests/test_calendar.py -q` green.

---

## Phase 4 — Low priority / optional

| ID | Change | Verification |
|---|---|---|
| **T9** | Lift hard-coded timeouts into settings: `BINANCE_REST_TIMEOUT=10` ([prices.py:328](../src/collectors/prices.py#L328)) and the Telegram send timeout. | grep shows no remaining literal timeouts; `python -m pytest -q` green |
| **T6** | Optional longer PAXG seed: per-symbol `KLINE_SEED_LIMIT` (BTC 288 / PAXG 576) — needs per-symbol deque `maxlen` + REST `limit`. | ATR/VWAP for PAXG stabilize; suite green; live PAXG snapshot sane |
| **T10** | Doc-only: comment the `STALE_THRESHOLD_S=65` ↔ 30s-heartbeat coupling in [dashboard/src/config.js](../dashboard/src/config.js). | visual; no test impact |
| **T5** *(opt-in)* | Per-asset volatility: feed `max(btc_atr_pct, xau_atr_pct)` into `get_session_state`/`decide_stance` ([brain.py:476-498](../src/engine/brain.py#L476)). **Changes documented BTC-proxy behavior — needs sign-off.** | new test: a PAXG-only high ATR percentile downgrades session / sets CAUTIOUS; suite green |
| **T4** *(future)* | Surprise-magnitude weighting using captured `forecast`/`actual`. Larger feature — treat as its own mini-session. | design doc first; new pure scaling fn + tests |

> **Explicitly skip (verified safe):** `ATR_SPIKE_PERCENTILE=80` and the dashboard
> `atr_pct < 75` cut — `atr_pct` is a self-normalizing percentile, so a shared threshold
> is correct. Do not change.

---

## Phase 5 — Final regression & sign-off

| Step | Action | Gate |
|---|---|---|
| 5.1 | Full suite: `python -m pytest -q` | all pass; note the new total |
| 5.2 | Cold-start the service: `python -m src.main` | startup log in order; serves `/api/state`, `/api/health`, `/ws` without error |
| 5.3 | Diff live state vs baseline: compare `before_state.json` → new `/api/state` | XAU bias strength up (T1); stance logic intact; no Tier-1 fed-speak (D1); `/api/health` fresh (D3) |
| 5.4 | Dashboard smoke: open `/`, confirm panels render, ConnectionStatus LIVE, no fabricated values | visual |
| 5.5 | D6: write the final test count + Session-7 "24 passing" into CLAUDE.md §13 | numbers match `pytest` output |
| 5.6 | Commit each item separately; open PR `fix/audit-actions` summarizing D1–D7 + T1–T9 | CI/suite green |

---

## Suggested execution order (dependency-aware)

1. **Phase 0** (baseline) →
2. **D1, D2** (calendar, same file/tests — do together) → **D3** (api) →
3. **T1** (per-asset bias — the big win) →
4. **T3, T7, T8, T2** (independent medium items) →
5. **T9** (cleanup) → optional **T6 / T5 / T4 / T10** →
6. **D4, D5, D7** (docs) → **Phase 5** → **D6** (final counts) → PR.

Each arrow is a verification gate: the suite must be green and the live `/api/state` /
`/api/health` must read correctly before proceeding.
