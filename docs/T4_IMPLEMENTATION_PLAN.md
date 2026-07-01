# ATLAS — T4 Implementation Plan (Surprise-Magnitude Weighting)

> Companion to [SYSTEM_ANALYSIS.md](SYSTEM_ANALYSIS.md) and [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md).
> **Status:** plan only — nothing implemented. Grounded in a live investigation of the
> feed + code on 2026-06-28 (3-agent design pass).
> **Discipline (carried from CLAUDE.md):** pure Layer A is unit-tested; `brain.py` stays
> pure (orchestrator enriches); no magic numbers (constants → `config/settings.py`);
> advisory only; never raises. Verify in a worktree first, then gated commits on a branch.

---

## 0. What T4 is — and what it is NOT

Today ATLAS grades events by **direction + keyword tier only**. A CPI 0.1pp above
forecast and one 0.6pp above forecast produce the **identical** signal. T4 reads the
`forecast`/`actual` the calendar already captures, computes the **surprise**, classifies
it **hot/cold per event family**, and **scales conviction by magnitude** — turning
"hot CPI → BTC↓/XAU↑" into "CPI **+0.4pp beat → high-conviction** BTC↓/XAU↑."

**T4 is a confirmation/conviction layer, not a real-time trigger.** `actual` arrives via
the 30-min calendar refresh, so it lands **up to ~30 min after release** — well after the
"3rd candle" window and after the brain's standdown window clears. T4 *confirms or
contradicts* the pre-event "if hot" lean with a graded conviction; it never overrides
stance proximity logic (`decide_stance` is untouched).

**Out of scope:** free-text breaking news (`score_headline` stays severity-by-keyword — a
headline has no forecast anchor); real-time reaction; changing `decide_stance` priority.

---

## 1. Investigation findings that shape the design (verified against the live feed + code)

These are the realities the plan is built around — ignore them and T4 breaks:

1. **`actual` is absent until released.** The live `ff_calendar_thisweek.json` carries
   only `title/country/date/impact/forecast/previous` — **0/31 USD rows had an `actual`
   key**. Forex Factory *adds* `actual` post-release; with a 30-min refresh it lands ~30
   min late. `parse_feed_entry` ([calendar.py:166-173](../src/collectors/calendar.py#L166))
   does `raw.get("actual")` → `None` = not-yet-released. The **hardcoded fallback has no
   `actual` at all** ([events_2026.py:40-67](../config/events_2026.py#L40)). → **T4 must
   `.get("actual")` and no-op gracefully when it's None / on fallback.**
2. **`forecast` is often the empty string `''`** (13/31 rows — speeches, Trump, API,
   stress test). The live "no anchor" case is `''`, not `None`. → no-op on `''`.
3. **Value formats are narrow but unit-significant.** Across all values the only
   suffix/sign residue is `{ '', '%', 'K', 'M', 'B' }`. `%` is a **unit to strip** (return
   points: `0.3% → 0.3`, *not* 0.003); `K/M/B` are **multipliers** (×1e3/1e6/1e9). Never
   subtract across classes (`0.3%` vs `225K`).
4. **The data is dead-ended.** `forecast/previous/actual` are parsed, enriched
   ([calendar.py:281-283](../src/collectors/calendar.py#L281)) and cached, but **nothing
   reads `actual`** — the docstring even reserves it "for future surprise-aware logic."
   It is **not threaded into `build_active_alerts`** (which only sees name/minutes/tier).
5. **No reader returns a just-released event.** `get_next_tier1_event` filters
   strictly-future ([calendar.py:458](../src/collectors/calendar.py#L458)); `get_events_for_day`
   returns the whole day. → **T4 needs a NEW sync reader** for recently-*released* events.
6. **Two sign inversions** (the easy place to get it wrong):
   - **Unemployment rate inverts vs NFP** — both live in `_JOBS_KW`, but unemployment is
     *strong when it FALLS*. A naïve `actual>forecast=hot` gives the wrong sign.
   - **Cold inflation flips the divergence** to (bullish, bearish).
   - **FOMC rate is usually held = forecast** (surprise ≈ 0 = inline); the real surprise
     is in the dot-plot/Powell, which has **no structured field** — don't fabricate
     conviction from an unchanged rate.

---

## 2. Architecture decision (and the alternative)

**Recommended: a new pure module + a new calendar reader, surfaced via the api rebuild
merge — `brain.py` stays pure.**

- **Pure logic** → new `src/engine/surprise.py` (parser + surprise + conviction +
  hot/cold→direction). Fully unit-tested, no I/O, no clock.
- **A new sync calendar reader** → `get_recent_released_events(now, within_minutes)` in
  `calendar.py` (reads the cache for events whose Dhaka time is in `[now − window, now]`
  and whose `actual` is populated).
- **Surfacing** → in the orchestrator seam `_build_current_state`
  ([api.py:366-394](../src/outputs/api.py#L366)), exactly where `merge_breaking_alerts`,
  `day_schedule`, and `today_events` are already merged additively. It appends a graded
  "event reaction" alert to `active_alerts` and attaches an `event_reaction` state field.

**Why not put it in `build_active_alerts` (next to the pre-event divergence note)?** That
would force `build_atlas_state` to fetch released events and run surprise math, pulling
network-derived, time-sensitive logic into the *pure* brain. The established precedent
since Session 7 is: **brain = deterministic-from-snapshot; the orchestrator merges
external/real-time enrichment** (breaking-news alerts are merged in api, not brain, for
exactly this reason). T4 is real-time-data-derived → it belongs in the same seam. This is
the lower-risk, precedent-consistent choice. *(The pre-event divergence note stays in
brain because it's deterministic from the schedule; T4 is its post-release, data-driven
counterpart.)*

---

## 3. The pure layer — `src/engine/surprise.py`

### 3a. `parse_econ_value(s: str | None) -> float | None`
Never raises (§11). Returns a float in **base units**, or None.
- `None` / `''` / whitespace-only / unparseable → `None`.
- Strip whitespace; preserve leading `-` (tolerate `+`).
- Trailing `%` → strip, return **points** (`"0.3%" → 0.3`).
- Suffix `K/M/B` (and defensively `T`), case-insensitive → ×1e3/1e6/1e9/1e12.
- Defensive (not seen this week but real on FF): strip thousands commas and leading `$`;
  ranges (`"a - b"`) → `None`; comparators (`"<0.1%"`) → strip and parse.
- **Recommended richer return** to prevent cross-class subtraction:
  `parse_econ_value(s) -> tuple[float, str] | None` where the tag is `"pct"` | `"count"`
  | `"raw"`. (Minimum viable: the scalar + a separate `is_percent(s)` helper.)

**Test matrix** (input → expected base-unit float):
```
"0.3%"→0.3   "-5.0%"→-5.0   "0.0%"→0.0
"225K"→225000   "25.5K"→25500   "-3.9M"→-3900000   "67B"→67e9   "-82.4B"→-82.4e9
"8"→8.0   "48.9"→48.9
""→None   None→None   "   "→None
"1.25M"→1.25e6   "+0.4%"→0.4   " 0.3% "→0.3   "1,234"→1234   "1.2T"→1.2e12
"$638K"→638000   "<0.1%"→0.1   "3.2 - 3.5%"→None   "k"→None   "%"→None   "N/A"→None   "abc"→None
```

### 3b. `compute_event_surprise(event: dict) -> dict | None`
Returns `None` (no-op) unless: `actual` and `forecast` both present/non-empty, both parse,
and **share a format class**. Otherwise computes:
- **Family + polarity** from the event title, reusing `calendar.py`'s family tuples
  (`_INFLATION_KW/_RATE_KW/_JOBS_KW/_GROWTH_KW`) and `derive_directional_bias` as the
  direction oracle. Encode a **per-metric polarity flag** so *unemployment* inverts vs NFP.
- **Surprise measure (unit-aware):**
  - pp-quoted metrics (CPI/PCE m/m, unemployment, Fed funds) → **absolute** `actual − forecast`.
  - count/ratio metrics (NFP in K, GDP %) → **relative** `(actual − forecast)/|forecast|`.
- **Hot/cold:** beyond a per-family **inline deadband**, classify HOT/COLD in the metric's
  *strong* direction (respecting the inversion). Then take direction from
  `derive_directional_bias`: **HOT → the stored `*_dir_if_hot`; COLD → the opposite leg;
  mixed legs stay mixed** — EXCEPT a per-family COLD override (`_FAMILY_COLD_DIRS`) for
  the §8 asymmetry: *unemployment* weak-side → XAU safe-haven **bullish**, not the "mixed"
  a flip would give (CLAUDE.md §8). Actual data wins over the conditional "if hot."
- Returns `{family, hot_cold, surprise, magnitude_m, btc_dir, xau_dir, conviction, multiplier, phrase}`.

### 3c. Conviction scaler
`m = |surprise| / deadband` →

| `m` | level | multiplier | phrasing |
|---|---|---|---|
| ≤ 1 | INLINE | 1.0 | "in line → no surprise edge" |
| 1–2 | BEAT/MISS | 1.3 | "HOT, +0.1pp beat → moderate conviction" |
| 2–4 | STRONG | 1.6 | "HOT, +0.3pp beat → high conviction" |
| > 4 | SHOCK | 2.0 | "SHOCK, +0.6pp beat → max conviction" |

Multiplier scales **conviction/strength only, never invents direction**. The alert string
is the load-bearing output: `"{HOT|COLD|INLINE}, {±X.Xpp|±XX%} {beat|miss|in line} →
{…} conviction — BTC {dir} / XAU {dir}"`, with the §8 `· divergence` tag when btc/xau oppose.

**Per-family deadbands** (new constants): inflation 0.1pp, unemployment 0.1pp, NFP 0.08
(rel), GDP 0.10 (rel), rate 0.01pp.

---

## 4. New constants — `config/settings.py`
```python
SURPRISE_DEADBAND_BY_FAMILY = {            # noise floor; |surprise| ≤ this = INLINE
    "inflation": 0.10, "unemployment": 0.10, "rate": 0.01,   # absolute pp
    "nfp": 0.08, "gdp": 0.10,                                 # relative fraction
}
SURPRISE_CONVICTION_TIERS = (              # (m_upper, level, multiplier)
    (1.0, "INLINE", 1.0), (2.0, "BEAT", 1.3), (4.0, "STRONG", 1.6), (float("inf"), "SHOCK", 2.0),
)
SURPRISE_RECENT_WINDOW_MINUTES = 120       # how long a released event stays "reactable"
```

---

## 5. New calendar reader — `get_recent_released_events(now, within_minutes)`
Sync, over `_calendar_cache` (mirrors `get_events_for_day`/`get_next_tier1_event`):
returns enriched events whose Dhaka datetime ∈ `[now − within_minutes, now]` **and**
`event.get("actual")` is non-empty, soonest-first. No-ops to `[]` on the hardcoded
fallback (no actuals) — graceful by construction.

---

## 6. Surfacing — `_build_current_state` (api rebuild merge)
Additive, mirroring `merge_breaking_alerts` / `build_today_events`:
1. `released = get_recent_released_events(now, SURPRISE_RECENT_WINDOW_MINUTES)`.
2. For each, `r = compute_event_surprise(ev)`; keep non-None, non-INLINE.
3. Append a graded alert to `state["active_alerts"]` (WARNING, or DANGER on SHOCK) — it
   then flows to the dashboard and is eligible for Telegram/Discord.
4. Attach `state["event_reaction"]` (the latest/most-significant reaction) as a flagged
   additive field (like `cvd`/`is_stale`/`today_events`).
5. **Optional dashboard UX:** extend `build_today_events`
   ([api.py:319-327](../src/outputs/api.py#L319)) to carry `surprise`/`conviction`/`actual`
   on "done" events (data already in hand).
6. **Optional push (Phase 5):** a new `format_event_reaction` for Telegram
   (`send_telegram_message` is ready) and a `build_event_reaction_embed` for Discord
   (magnitude → `DISCORD_COLOR_CRITICAL`/`HIGH`). v1 can be dashboard + alert-feed only.

---

## 7. Phased plan with verification gates

> Baseline: `python -m pytest -q` is **275 passed** today. Branch off `main` (e.g.
> `feat/t4-surprise`); full suite green after each commit.

| Phase | Scope | Verification gate |
|---|---|---|
| **0** | Branch + baseline | `pytest -q` → 275 passed |
| **1** | `engine/surprise.py`: `parse_econ_value` + tests (the full §3a matrix) | `pytest tests/test_surprise.py -q` green; every matrix row asserted |
| **2** | `compute_event_surprise` + conviction scaler + constants + tests (per-family hot/cold incl. **unemployment inversion**, **cold-inflation flip**, FOMC-inline, inline-deadband, mixed-stays-mixed) | unit tests green; assert a hot CPI → `(bearish,bullish)` high-conviction and a cold CPI → `(bullish,bearish)` |
| **3** | `get_recent_released_events` + tests (in-window+actual present → returned; future / no-actual / fallback → `[]`) | `pytest tests/test_calendar.py -q` green |
| **4** | Surface in `_build_current_state`: graded alert + `event_reaction` field + tests (synthetic released event → graded alert appears; no released event → unchanged; pre-release → no-op) | `pytest tests/test_api.py -q` green; full suite green |
| **5** *(optional)* | Dashboard `build_today_events` field + the React EventTimeline marker | build clean; full suite green |
| **6** *(optional)* | Telegram/Discord post-release push formatters | senders no-op without creds; format tests green |
| **7** | Live proof | inject a synthetic released event (or wait for a real release) → graded alert in `/api/state` `active_alerts` + `event_reaction`; fallback day → no-op |

**Live-proof note.** Because real `actual` is rare/intermittent, the deterministic gate is
the unit suite; the live proof feeds a **crafted released-event dict** through
`compute_event_surprise` + the merge and asserts the graded alert, then confirms a normal
(no-actual) day is unchanged.

---

## 8. Caveats & non-goals (call these out in the PR)
- **Confirmation, not a trigger** — ~30-min latency; never beats the 3rd-candle window.
- **Fallback days produce nothing** — hardcoded events carry no `actual`; T4 silently no-ops.
- **FOMC** — rate usually inline; the real surprise (dot-plot/Powell) has no field → don't
  fabricate conviction. Flag, don't grade.
- **Stagflation (§8)** — cold GDP + hot inflation same day = "no fade, directional dump";
  v1 should *flag* the combination, not soften BTC-bearish (a cross-event read, future).
- **RSS path untouched** — `score_headline`/`poll_once` stay as-is; T4 is calendar-only.
- **Parser is the risk surface** — defensive + exhaustively tested; unseen formats → None.

---

## 9. Effort, risk, recommended scope
- **Effort:** Medium–High. The parser + per-family semantics + tests are the bulk; the
  surfacing is small and precedent-following.
- **Risk:** Low to the running system (purely additive; brain.py untouched; no-ops when
  data absent). The real risk is *semantic correctness* (the sign inversions) — covered by
  targeted tests.
- **Recommended v1:** Phases 0–4 + 7 (pure module + calendar reader + alert-feed/state
  surfacing + live proof). Defer dashboard marker (5) and Telegram/Discord push (6) to a
  follow-up once the graded signal is proven on the dashboard feed.
