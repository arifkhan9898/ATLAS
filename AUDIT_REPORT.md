# ATLAS — Stance-Derivation Audit Report

> **Scope:** Prove the stance-derivation logic is correct, complete, and never
> overconfident. Audit for look-ahead / timing bugs specific to ATLAS.
> **Date:** 2026-07-01 · **Mode:** VERIFICATION ONLY — *find & report, do not fix*
> (per the AUDIT PROTOCOL in CLAUDE.md). No code was changed.
> **Baseline:** code as read on 2026-07-01; every finding carries `file:line` cites —
> re-verify if code moves.

## Method

Nine audit dimensions were each investigated against the **actual source** (not
docs), then **adversarially verified** by an independent code-read, then swept by a
**completeness critic** for missed seams. Every claim below was additionally
re-confirmed by a direct read of the cited code. Severity follows the standard tags
plus the **ATLAS-SPECIFIC RULE**: any path where the system could present *stale,
missing, or failed data as if it were live/current* is **CRITICAL** — that failure is
invisible to the trader and corrupts downstream decisions.

## Headline verdict

**The stance *logic* is sound and conservative-by-construction.** The 7-rule ladder
(`decide_stance`, [brain.py:293-386](src/engine/brain.py#L293-L386)) puts both
STANDDOWN rules ahead of all CAUTIOUS rules, gates AGGRESSIVE last behind a clean
GREEN + strong-bias + fresh + calm + no-news + weekday state, and stale price data
provably pre-empts AGGRESSIVE. Given correct inputs, it never goes overconfident.

**The exposure is at the input-supply / orchestration seams that *feed* the stance.**
The stance is only as conservative as its inputs, and three input paths can present
old or incomplete data as current *without tripping any staleness or health signal* —
exactly the ATLAS-CRITICAL failure mode. Plus, the single top-line verdict is
structurally blind to real-time breaking news and post-release volatility, so
AGGRESSIVE can sit directly beside a live DANGER alert.

| # | Severity | Finding | Anchor |
|---|---|---|---|
| 1 | **CRITICAL** ✅ RESOLVED | Frozen rebuild loop serves a stale AtlasState; `/api/state` gates only on `None` and `/api/health` reports "ok" | [api.py:686](src/outputs/api.py#L686), [api.py:210](src/outputs/api.py#L210) |
| 2 | **CRITICAL** ✅ RESOLVED | Calendar exhausts after 2026-12-23; if the live feed is also thin/down → `(None,None)` → news LOW → AGGRESSIVE into an unlisted Tier-1 | [events_2026.py:122](config/events_2026.py#L122) |
| 3 | **CRITICAL** ✅ RESOLVED | `merge_calendars` silently drops the current week's hardcoded Tier-1 whenever the live feed is present-but-Tier-1-incomplete (sanity gate counts rows, not Tier-1 coverage) | [calendar.py:337-340](src/collectors/calendar.py#L337-L340) |
| 4 | **HIGH** ✅ RESOLVED | Breaking news (score-5 DANGER) never downgrades the stance — AGGRESSIVE can coexist with a live DANGER breaking alert | [api.py:415-417](src/outputs/api.py#L415-L417) |
| 5 | **HIGH** ✅ RESOLVED | A released Tier-1 SHOCK surprise never downgrades the stance — AGGRESSIVE during the post-print dump | [api.py:437-443](src/outputs/api.py#L437-L443) |
| 6 | MEDIUM ✅ RESOLVED | Post-release blackout not enforced on the stance — just-released Tier-1 is invisible to `decide_stance` | [calendar.py:484](src/collectors/calendar.py#L484) |
| 7 | MEDIUM ✅ RESOLVED | PAXG de-peg / premium from spot gold moves bias/stance with zero de-peg detection | [brain.py:182-191](src/engine/brain.py#L182-L191) |
| 8 | MEDIUM ✅ RESOLVED | Thin/partial REST seed → `is_stale=False` + mislabeled `change_24h` → possible manufactured strong bias reaching AGGRESSIVE | [prices.py:471-478](src/collectors/prices.py#L471-L478) |
| 9 | MEDIUM ✅ RESOLVED | No refresh plan for the static hardcoded calendar list (root cause of #2) | [events_2026.py:78-123](config/events_2026.py#L78-L123) |
| 10 | LOW | Jun-NFP hardcoded on 2026-07-03 collides with the observed US Independence Day holiday | [events_2026.py:83](config/events_2026.py#L83) |
| 11 | LOW | XAU spread-widening outside London is documented but **not** implemented in the stance | [session.py:137](src/engine/session.py#L137) |
| 12 | LOW | `news_risk_level` MEDIUM (Tier-1 91-240m) can sit beside AGGRESSIVE — stance re-derives from 30/90 only | [brain.py:334](src/engine/brain.py#L334) |
| 13 | LOW | `STALE_SECONDS=45` tolerance: AGGRESSIVE may fire on price data up to 45s old (by design) | [settings.py:137](config/settings.py#L137) |
| 14 | LOW | Rule 6 keys on `max(strength)` with no directional-agreement check — conflicting strong biases still read AGGRESSIVE "both strong" | [brain.py:362-376](src/engine/brain.py#L362-L376) |
| 15 | LOW | Missing RSS timestamp defaults to `now` (treated fresh) — safe direction, minor over-alert risk | [news.py:124-125](src/collectors/news.py#L124-L125) |
| 16 | INFO | Live feed emits extra Tier-1 FOMC-day rows / Tier-3 asymmetry — divergence is conservative-only | [calendar.py:216](src/collectors/calendar.py#L216) |

---

> ## ✅ RESOLUTION STATUS (2026-07-02)
> Authorized fix pass over this report, strict severity order.
> - **CRITICAL** (C1, C2, C3) + the TELEGRAM_CHAT_ID bug — **all RESOLVED**
>   (2026-07-01). Full suite 531 → 556.
> - **HIGH tier — all RESOLVED** (2026-07-02): **H1/H2** (breaking + surprise stance
>   clamps), **LC1** (stance-change push, escalation-only), **A1 / AD6-2 / D4.1**
>   (per-source health attached to AtlasState + a `SourceHealth` cockpit row), **LC3**
>   (detected-but-undelivered breaking now surfaced, marked), **Addendum-8 A1/A7**
>   (`requirements.txt` re-pinned to the CVE-fixed, verified-installed stack;
>   `starlette` pinned explicitly). Full suite 556 → 587, coverage 83%. brain.py stayed
>   pure — every stance clamp lives in the orchestrator.
> - **MEDIUM tier — all code-defect items RESOLVED** (2026-07-02). Full suite 587 → 634,
>   coverage 84%. brain.py stayed pure — all stance changes are orchestrator clamps.
>   - **M1** post-release blackout (`clamp_stance_for_post_release` + `get_last_tier1_event`);
>     **M2** XAU-proxy guard (`clamp_stance_for_xau_only` — require BTC concurrence);
>     **M3** thin-seed → is_stale (< a full day of candles); **M4** calendar-horizon CI
>     tripwire (`test_calendar_horizon_guard`).
>   - **A2** DST-aware session windows (`SESSION_WINDOWS_US_DST` + `_is_us_dst`);
>     **A3** separate WS-liveness clock (`last_ws_message_time` — a dead tape reads stale
>     through re-seeds); **A4/P1** brief bounded-retry + honest actual-time caption + fires
>     2 min early.
>   - **AD6-4** manual STANDDOWN kill-switch (`FORCE_STANDDOWN_FILE` sentinel);
>     **AD6-7** `telegram_deliverable` on `/api/health`; **AD6-5/D4.2** StanceBar +
>     derived panels desaturate when stale.
>   - **P2** calendar browser-UA + hourly cadence; **P3** per-feed backoff; **P4** alert-log
>     size-cap rotation + bounded read.
>   - **LC2** (no event-driven recheck) is a by-design mental-model note — the wedge case
>     is C1 (fixed); the 30 s heartbeat cadence is intentional, not a defect.
> - **LOW tier — genuine code defects RESOLVED** (2026-07-02). Full suite 634 → 653.
>   **L1** Jun-NFP moved off the observed 07-03 holiday → 07-02; **L3** a MEDIUM news
>   gauge (Tier-1 ≤240 min) now caps AGGRESSIVE at CAUTIOUS; **L5** a divergent
>   dual-strong AGGRESSIVE is annotated "biases DIVERGE" (stance unchanged); **A5** brief
>   catch-up on a post-06:00 boot with none sent; **A6/LC5** the pre-event dedup is
>   persisted + past-pruned (no restart re-send, bounded); **D4.3** an open-but-no-frame
>   socket reads "Connecting…" not "LIVE"; **S3** the httpx token-in-URL log mitigation is
>   centralized (`configure_logging`); **A8** test tooling split to `requirements-dev.txt`;
>   **A9** `python-dotenv` bumped to 1.2.2 (verified). The **INFO / by-design** items
>   (L4/L6/L7/L8/L9, LC4, D4.4/D4.5, P5–P8) are correct-as-is per the report and left as
>   notes; **A7** (two simultaneous Tier-1s → only one named) is a cosmetic edge left as
>   noted (standdown timing is correct for both).
> - **Pre-Session-9 DEPLOY items — OUT OF SCOPE for a bug-fix pass** (Addendum-8 A2–A5,
>   A10, A11: process supervision / durable logging / external monitoring / network-auth /
>   rollback). The report files these as "not yet built", not defects in shipped code —
>   they belong to Session 9.
> - **One manual step** stands open regardless of tier: a real Telegram send to confirm
>   the bot is `/start`-ed (shape-valid ≠ delivered).

---

## CRITICAL findings

### C1 — Frozen rebuild loop serves a stale AtlasState as if current

> **✅ RESOLVED — 2026-07-01 (CRITICAL-tier fix pass).** Served state is now gated on
> age. New `SERVED_STATE_MAX_AGE_SECONDS = STATE_REBUILD_SECONDS × 3` (90s,
> [config/settings.py](config/settings.py)); pure `served_state_age_seconds()` +
> `assemble_health(..., state_max_age_seconds=…)` fold a `state_stale` term into
> `degraded` and expose it; `GET /api/state` returns **503** with
> `stale_state:true` + `seconds_since_state_update` once the held state exceeds the
> budget; `GET /api/health` reads **degraded** for a wedged loop even while prices are
> live. brain.py untouched (orchestration-layer fix). Test:
> `tests/test_served_state_freshness.py` (9 — pure age, health term, and both routes
> under a back-dated held state). Full suite 531 → 540.

**What.** The rebuild heartbeat is the single writer of `AtlasState`
([api.py:447-470](src/outputs/api.py#L447-L470)). Its body is wrapped in
`try/except-continue` ([api.py:467-470](src/outputs/api.py#L467-L470)). If
`_build_current_state` raises on *every* cycle (a persistent bug, a malformed
calendar/news item, a snapshot shape change), `holder.set` and `broadcast` are never
reached, so `holder` keeps the **last successfully-built state indefinitely**.

- `GET /api/state` returns that held dict gating **only** on `state is None`
  ([api.py:686-689](src/outputs/api.py#L686-L689)) — it never compares
  `holder.last_set_at` to `now`. The stale `stance`, `standdown_active`, and
  `last_updated` are served verbatim.
- `StateHolder` *records* `_last_set_at` and exposes `last_set_at`
  ([api.py:121-135](src/outputs/api.py#L121-L135)) — the freshness signal exists but
  is never enforced by any consumer.
- `GET /api/health` computes `seconds_since_state_update`
  ([api.py:221](src/outputs/api.py#L221)) but the `degraded` flag
  ([api.py:210](src/outputs/api.py#L210)) is built only from **fresh** live snapshots
  + calendar source + feed status (the D3 fix). So with live price feeds, health
  reports **"ok"** while the served state is minutes-to-hours old.

**Scenario.** A malformed live calendar row makes `_build_current_state` throw every
30s from 14:00 onward. A 15:15 Tier-1 CPI crosses inside the 30-min standdown window
at 14:45. `/api/state` still returns the 14:00 state: `stance` reads whatever it was
(e.g. AGGRESSIVE), `standdown_active=false`, `last_updated=14:00`. `/api/health`
reports "ok" (prices are live). No standdown ever reaches an HTTP consumer.

**Why CRITICAL.** This is the *purest* instance of the ATLAS stale-as-live rule: an
old stance presented as current, with the operational-truth endpoint actively
asserting health.

**Mitigation already present (partial).** The dashboard WS path is *partly* protected:
when the loop is stuck, broadcasts stop, and the dashboard's client-side 1s staleness
ticker flips `isStale` at >65s ([useAtlasState.js](dashboard/src/hooks/useAtlasState.js),
invariant #4), desaturating the panels. But `/api/state` (any non-dashboard consumer)
and `/api/health` have **no** such protection.

**Report-only recommendation.** Gate served state on age: if
`now - holder.last_set_at > N × STATE_REBUILD_SECONDS`, have `/api/state` return 503
(or stamp a top-level `stale_state: true`) and have `assemble_health` fold
`seconds_since_state_update` into the `degraded` flag. Add a test that forces
`_build_current_state` to raise repeatedly and asserts the served state becomes
visibly stale. *(Do not apply — audit only.)*

---

### C2 — Calendar exhaustion → desk goes AGGRESSIVE into an unlisted Tier-1

> **✅ RESOLVED — 2026-07-01 (CRITICAL-tier fix pass).** An exhausted horizon is now
> treated as UNKNOWN risk, never "quiet". New pure
> `calendar.calendar_horizon_exhausted(now)` (True when the cache has no event after
> `now`); pure `api.clamp_stance_for_calendar_gap(state, exhausted)` — applied in
> `_build_current_state` after the (pure) brain — downgrades AGGRESSIVE→CAUTIOUS and
> raises `news_risk_level` LOW→MEDIUM with an honest reason; `assemble_health(...,
> calendar_exhausted=…)` surfaces it + degrades `/api/health`. The clamp is a no-op
> whenever future events exist (normal operation). Test:
> `tests/test_calendar_horizon.py` (12, incl. the end-to-end "blocks AGGRESSIVE on an
> exhausted cache / allows it when intact"). Full suite 540 → 552. (Root-cause refresh
> of the static list itself, M4, remains for the MEDIUM tier.)

**What.** The hardcoded fallback list ends at its **last event, 2026-12-23** (Nov Core
PCE, [events_2026.py:122](config/events_2026.py#L122)). It is static Python source
that is never regenerated (see #9). After that date, if the live faireconomy feed is
also thin/down, the sanity gate reverts the cache to the (now entirely past) hardcoded
list ([calendar.py:427-434](src/collectors/calendar.py#L427-L434)).

The failure chain, each link re-verified:
1. `get_next_tier1_event` filters `tier == 1 AND datetime > now`; empty → `(None, None)`
   ([calendar.py:481-487](src/collectors/calendar.py#L481-L487)).
2. `compute_news_risk_level(None, …)` → `"LOW"`
   ([brain.py:282-283](src/engine/brain.py#L282-L283)).
3. `decide_stance` rules 1 and 3 are both `is not None`-guarded
   ([brain.py:317](src/engine/brain.py#L317), [brain.py:334](src/engine/brain.py#L334)),
   so a `None` minutes skips both protective rungs.
4. Rule 6 then permits AGGRESSIVE on GREEN + strong bias
   ([brain.py:362](src/engine/brain.py#L362)).

Nothing distinguishes "genuinely quiet" from "calendar exhausted."
`get_calendar_source()` reports only `live`/`fallback`
([calendar.py:445-452](src/collectors/calendar.py#L445-L452)) — it does **not**
distinguish a fallback that still has future events from one entirely in the past — so
`/api/health` cannot escalate either.

Note also that the multi-week Tier-1 look-ahead depends **entirely** on the hardcoded
future events: the faireconomy feed is *this-week-only*
([settings.py:177](config/settings.py#L177)), and `merge_calendars` only pulls
hardcoded events *after* the current week's end
([calendar.py:337-340](src/collectors/calendar.py#L337-L340)). Once the hardcoded list
is exhausted, look-ahead collapses to ≤7 days even when the feed is up.

**Scenario.** 2027-01-05, the feed returns HTTP 500 so the cache stays hardcoded (all
past). A real FOMC lands later that week. `get_next_tier1_event → (None, None)`;
`news_risk_level → "LOW"`; a GREEN London window with BTC strength 72 hits rule 6 →
**AGGRESSIVE "conditions favorable"** — the desk is told to size up into a week that
actually contains a Tier-1, with zero standdown and no health signal.

**Report-only recommendation.** Add a horizon-exhaustion guard: when
`max(event datetimes) < now` (or no future Tier-1 exists within N days), surface a
`calendar_exhausted` state to `assemble_health` and force `news_risk` to at least
MEDIUM / block AGGRESSIVE — treat an empty-of-future fallback as *unknown* risk, never
as "quiet". Longer term, generate the fallback programmatically (rolling ~12 months)
or add a CI assertion that fails when `max(EVENTS_2026)` is within ~30 days of now.

---

### C3 — `merge_calendars` silently deletes a current-week Tier-1 when the live feed is Tier-1-incomplete

> **✅ RESOLVED — 2026-07-01 (CRITICAL-tier fix pass).** `merge_calendars` is now
> Tier-1-coverage-aware ([calendar.py](src/collectors/calendar.py)): a current-week
> hardcoded **Tier-1** is RETAINED on any day the live set contributes no Tier-1 (a
> union of Tier-1s that only ever adds caution), so a Tier-1-incomplete live feed can
> no longer delete the week's standdown. Non-Tier-1 current-week rows are still
> dropped (live owns the minor schedule), and a same-day live Tier-1 still suppresses
> the hardcoded duplicate. Test: `tests/test_calendar_merge_coverage.py` (4); the 33
> existing merge/calendar tests still pass. Full suite 552 → 556.

**What.** This is a *broader* trigger than C2 — it needs only a **partial** live-feed
gap, not a total outage. `merge_calendars` keeps ALL live events + only hardcoded
events dated strictly **after** `week_end`
([calendar.py:337-340](src/collectors/calendar.py#L337-L340)). So the moment
`source == "live"`, **every** hardcoded event within the current week is deleted.

The sanity gate that decides `live` vs `fallback` counts **total** USD events
(`len(live) < CALENDAR_MIN_EVENTS_SANITY (3)`,
[calendar.py:427](src/collectors/calendar.py#L427)) — **not** Tier-1 coverage. So a
feed that returns ≥3 minor USD rows (PMI, jobless claims, consumer confidence) but
omits the week's FOMC/CPI passes the gate, activates "live", and drops the hardcoded
FOMC/CPI that would otherwise supply the standdown. The Tier-1 can be missing from the
live payload for several reasons already in the parse path: a non-USD relabel
([calendar.py:149](src/collectors/calendar.py#L149)), a naive-datetime skip
([calendar.py:161-164](src/collectors/calendar.py#L161-L164)), an unparseable date, or
simply the weekly JSON not listing it.

Result: `get_next_tier1_event` returns a later event or `(None, None)` →
`news_risk` LOW → AGGRESSIVE into the un-replaced Tier-1. It is **invisible**:
`get_calendar_source()` reads "live" and `/api/health` reads "ok".

**Scenario.** Live feed returns 4 USD Medium rows for the current week; the hardcoded
list has a Tier-1 FOMC that week. `merge_calendars` drops the FOMC (it is within the
week, not `> week_end`); no live Tier-1 replaces it. The desk gets no FOMC standdown
while the calendar source honestly reports "live".

**Report-only recommendation.** Make the merge Tier-1-coverage-aware: if the hardcoded
list had a Tier-1 in the current week that the merge would drop **and** the live set
contributes no Tier-1 for that day/week, retain the hardcoded Tier-1 (union of
Tier-1s), or gate the merge on Tier-1 presence rather than raw event count.

---

## HIGH findings

### H1 — Breaking news never downgrades the stance (AGGRESSIVE beside a DANGER alert)

> **✅ RESOLVED — 2026-07-02 (HIGH-tier fix pass).** A live breaking alert now moves
> the stance, not just the feed. New pure `api.clamp_stance_for_breaking(state,
> breaking_items, now, standdown_minutes)` (applied in `_build_current_state`, brain.py
> untouched) via a shared `_raise_stance_floor` (escalate-only): a **score-5 DANGER →
> STANDDOWN** (+ `standdown_active`/`standdown_reason`), a **score-4 WARNING → at least
> CAUTIOUS**. New `BREAKING_STANDDOWN_MINUTES = 60` decouples the stance cool-off from
> the 180-min display window. Detection (not delivery) drives it, so a hacked-exchange
> headline stands the desk down even if both push channels were down (composes with
> LC3). Test: `tests/test_stance_clamps_high.py` incl. an end-to-end
> `_build_current_state` → STANDDOWN on a live 5/5. Full suite 556 → 571.

`build_atlas_state` receives only `now + two price snapshots`
([brain.py:502-508](src/engine/brain.py#L502-L508)); `decide_stance` has no
breaking-news parameter ([brain.py:293-300](src/engine/brain.py#L293-L300)). In the
orchestrator, `_build_current_state` fixes the stance first
([api.py:415](src/outputs/api.py#L415)), then merely **appends** breaking-news alerts
([api.py:417](src/outputs/api.py#L417)); `merge_breaking_alerts` never touches
`state["stance"]` ([api.py:262-279](src/outputs/api.py#L262-L279)). A score-5 headline
maps to a **DANGER** alert ([api.py:254](src/outputs/api.py#L254)) but the top-line
verdict is unchanged, and `standdown_active` is derived solely from
`stance == "STANDDOWN"` ([brain.py:574](src/engine/brain.py#L574)) so it stays False
too.

**Scenario.** 17:45 London Core GREEN, BTC bias 72, no Tier-1 for hours → AGGRESSIVE,
`standdown_active=false`. RSS fires "Binance hacked, \$2B drained" scored 5 → appended
as DANGER. Output: **top-line AGGRESSIVE + standdown False + DANGER alert in the same
feed.** A consumer keying on `stance`/`standdown_active` is told to size up into a live
exchange hack. This violates conservative-by-default: the loudest alert coexists with
the most permissive verdict.

**Report-only recommendation.** Thread the recent breaking store into the decision —
e.g. pass a `breaking_danger_present` flag into `decide_stance`, or apply a post-merge
clamp in `_build_current_state` that caps stance at CAUTIOUS/STANDDOWN (and sets
`standdown_active`/`standdown_reason`) when a live score-5 DANGER breaking alert
exists. Keep `brain.py` pure by doing the clamp in the orchestrator.

### H2 — Released Tier-1 SHOCK surprise never downgrades the stance

> **✅ RESOLVED — 2026-07-02 (HIGH-tier fix pass).** New pure
> `api.clamp_stance_for_surprise(state, reactions)` (in `_build_current_state`, after
> the reactions are computed): if any recent reaction is `level == "SHOCK"`, cap the
> stance at CAUTIOUS (post-print whipsaw — §8 "never trade the first 1-2 candles").
> Gated on SHOCK only; INLINE is already filtered by the caller (L8), and BEAT/STRONG
> stay advisory. Escalate-only via the shared `_raise_stance_floor`, so it never lowers
> a STANDDOWN. Test: `tests/test_stance_clamps_high.py`. Full suite 556 → 571.

Same structural gap for the surprise layer. `_build_current_state` computes
`event_reaction` reactions *after* the stance is fixed
([api.py:437-443](src/outputs/api.py#L437-L443)); `merge_event_reactions` only appends
([api.py:297-312](src/outputs/api.py#L297-L312)). A `SHOCK`-level surprise becomes a
DANGER alert ([api.py:291](src/outputs/api.py#L291)) but the stance is untouched, and a
*past* release does not keep `next_tier1_minutes` small (that returns the **next**,
future event), so the post-print window is uncovered by the stance.

**Scenario.** CPI prints hot at 18:30; ~30 min later `actual` lands →
`compute_event_surprise` → SHOCK → DANGER "BTC bearish / XAU bullish · divergence".
But the next Tier-1 is tomorrow, session GREEN, bias strong → **stance still
AGGRESSIVE** during a directional post-CPI dump — the exact whipsaw CLAUDE.md §8 warns
against ("never trade the first 1-2 candles post-release").

**Report-only recommendation.** In `_build_current_state`, if the most recent reaction
is SHOCK (or within a post-print cool-off), clamp stance to at least CAUTIOUS and
reflect it in `standdown_active`/`stance_reason` before `holder.set`. Gate on
`hot_cold ∈ {HOT, COLD, SHOCK}` (ignore INLINE — see the note under LOW).

---

## MEDIUM findings

### M1 — Post-release blackout is not enforced on the stance
`get_next_tier1_event` filters strictly-future events
([calendar.py:484](src/collectors/calendar.py#L484)), so a just-released Tier-1 is
invisible to `decide_stance` — there is no post-release cool-off term anywhere in the
stance or session path. `POST_EVENT_BLACKOUT_MINUTES=30`
([settings.py:122](config/settings.py#L122)) exists but is used **only** in
`telegram.py`'s `compute_blackout_window`, never in the stance path. A clean GREEN
window immediately after a release yields AGGRESSIVE. (H2 is the specific SHOCK case;
M1 is the general post-release window even without a computed surprise.) *Not
CRITICAL: inputs are correctly computed from fresh data — this is a missing risk term,
not stale-data-as-live.* Recommendation: add a "released within the last
POST_EVENT_BLACKOUT_MINUTES" seam feeding a CAUTIOUS/STANDDOWN rule mirroring the
pre-event floor.

### M2 — PAXG de-peg / premium from spot gold moves bias/stance undetected
`compute_asset_bias` signals 1-3 (VWAP, 1h momentum, 24h trend) carry 0.85 of the bias
weight ([brain.py:182-191](src/engine/brain.py#L182-L191),
[settings.py:72-74](config/settings.py#L72-L74)) and are pure functions of PAXG's own
price. Only the CVD-flow vote (0.15) and the ATR-percentile volatility channel receive
gold hardening. A grep for `depeg|premium|discount|spot.gold` returns **zero** matches
— there is no spot-gold reference feed. A sustained PAXG premium/discount (thin-tape
imbalance, a level shift while spot gold is flat) is a genuine price move on the
price-based signals → high `xau_bias_strength`, which alone can trigger rule 6
AGGRESSIVE ([brain.py:362](src/engine/brain.py#L362)). The 85-percentile vol gate and
48h window dampen *ATR noise* but not a smooth premium shift. *Not stale data — a real
price move on an imperfect proxy, so MEDIUM not CRITICAL.* Recommendation: a
lightweight PAXG-vs-spot premium check that annotates `xau_bias_reason` and/or blocks
`xau_bias` from being the **sole** AGGRESSIVE trigger (require BTC concurrence); keep
it graceful-degradation (missing reference → behave as today).

### M3 — Thin/partial REST seed can manufacture a strong bias with `is_stale=False`
`_seed_symbol` sets `last_message_time=now` (→ `is_stale=False`) whenever the REST host
returns **any** non-empty klines, even 2-3 candles
([prices.py:471-478](src/collectors/prices.py#L471-L478)). The seed-repair loop only
re-seeds a symbol with `< ATR_PERIOD+1 (15)` candles
([prices.py:403-408](src/collectors/prices.py#L403-L408)), so a 15-287-candle seed is
treated as healthy. In that window `snapshot` falls back to `klines[0]` for
`change_1h`/`change_24h` ([prices.py:606-616](src/collectors/prices.py#L606-L616)) — so
`change_24h` is computed against a candle only ~1-2h old but **labeled 24h** — and
`compute_atr_percentile` runs on a degenerate 1-2-element series
([prices.py:158-160](src/collectors/prices.py#L158-L160)). A thin window spanning a
sharp move can therefore read a large mislabeled trend → full-vote momentum/trend →
`strength > 60` → rule 6 AGGRESSIVE, while `is_stale=False`. *Trigger is uncommon for
BTC/PAXG (Binance returns the full `limit` for established symbols); it needs a
truncated REST response — hence MEDIUM, not HIGH.* Recommendation: treat a snapshot
with fewer than `_BARS_PER_HOUR` (or a chosen minimum) candles as `is_stale=True` or
force bias NEUTRAL/low-confidence, so a warming-but-thin feed cannot reach AGGRESSIVE.

### M4 — No refresh plan for the static hardcoded calendar (root cause of C2)
`EVENTS_2026` is a hand-authored literal list
([events_2026.py:78-123](config/events_2026.py#L78-L123)) with its newest event on
2026-12-23. The only refresh machinery anywhere refreshes the module **cache** from the
network ([calendar.py:368-404](src/collectors/calendar.py#L368-L404),
[calendar.py:539-546](src/collectors/calendar.py#L539-L546)); the hardcoded **source**
is never regenerated. `_HARDCODED_EVENTS` is a one-time import-time snapshot
([calendar.py:358](src/collectors/calendar.py#L358)). This is a design limitation (not
a coding bug) and the direct root cause of C2. Recommendation as in C2 (programmatic
generation and/or a horizon CI assertion).

---

## LOW / INFO findings

- **L1 — Jun-NFP date collides with the observed Independence Day holiday.** ✅ RESOLVED (→ 07-02).
  [events_2026.py:83](config/events_2026.py#L83) places NFP (Jun) at
  `2026-07-03T18:30`. 2026-07-04 is a Saturday, so Friday 2026-07-03 is the *observed*
  federal/market holiday — BLS would move the June jobs report to Thu 2026-07-02. In
  fallback-active weeks this warns of a standdown on a market holiday and misses the
  real release day. Masked when the live feed is up (it owns the current week). One
  concrete instance of the broader "hand-authored dates are unverified" risk; the rest
  of the schedule's weekday placements and DST offsets (EDT 18:30 / EST 19:30 / FOMC
  00:00→01:00) check out.

- **L2 — XAU spread-widening outside London is documented, not implemented.**
  `get_session_state` has no `symbol` parameter and produces one asset-agnostic quality
  ([session.py:137](src/engine/session.py#L137)); its three downgrades (ATR, weekend,
  news) are not spread-aware. Spread is not even *observable* — the collector subscribes
  only to `@aggTrade` + `@kline_5m` ([prices.py:489-495](src/collectors/prices.py#L489-L495)),
  no `@bookTicker`/`@depth`. And the single desk-wide stance takes one `atr_percentile`
  scalar with no per-asset liquidity channel ([brain.py:293-300](src/engine/brain.py#L293-L300)),
  so even a measured XAU spread could not move the stance without a schema change. This
  matches CLAUDE.md invariant #5's own ⚠️ PARTIAL/DRIFTED self-label. The only
  gold-specific desk tuning that IS wired in is *volatility* (ATR_SPIKE_PERCENTILE_XAU
  85, 48h window), not spread.

- **L3 — `news_risk_level` MEDIUM can sit beside AGGRESSIVE.** ✅ RESOLVED (caps at CAUTIOUS). `compute_news_risk_level`
  uses 240/90/30 boundaries ([brain.py:269-290](src/engine/brain.py#L269-L290)) but
  `decide_stance` re-derives from raw minutes with only the 30/90 floors
  ([brain.py:334](src/engine/brain.py#L334)). A Tier-1 at 91-240 min publishes
  `news_risk_level="MEDIUM"` (elevated gauge shown to the trader) while a GREEN
  strong-bias window still returns AGGRESSIVE. Milder analogue of H1. Decide whether a
  MEDIUM (91-240m) Tier-1 should at least cap the stance at CAUTIOUS.

- **L4 — `STALE_SECONDS=45` freshness budget.** `is_stale` flips only when the gap
  *exceeds* 45s ([prices.py:577-579](src/collectors/prices.py#L577-L579),
  [settings.py:137](config/settings.py#L137)), so AGGRESSIVE can technically fire on
  price data up to 45s old. This is an intentional, documented budget (widened from 30
  == `STATE_REBUILD_SECONDS` to avoid boundary flap, T3). The operative honesty line —
  "no AGGRESSIVE on data >45s stale or cold" — holds. Acceptable for a 30s-cadence
  manual advisory; noted for completeness.

- **L5 — Rule 6 ignores directional agreement.** ✅ RESOLVED (divergence noted in reason). AGGRESSIVE fires on
  `max(btc_strength, xau_strength) > 60` with no check that the two biases agree
  ([brain.py:362-376](src/engine/brain.py#L362-L376)). BTC strongly bullish + XAU
  strongly bearish still yields AGGRESSIVE labeled "BTC & XAU biases strong (70/70)".
  Arguably by-design (they are different assets, and §8 exploits divergence), but the
  "both strong" wording can read as false confirmation when the legs oppose. Consider
  noting divergence in the reason string.

- **L6 — Missing RSS timestamp defaults to `now` (fresh).** When a feed entry has no
  parseable `published_parsed`/`updated_parsed`, `_entry_published_dhaka` returns `now`
  ([news.py:124-125](src/collectors/news.py#L124-L125)) → age ≈ 0 → alert-eligible.
  This is the *safe* direction (a genuinely-breaking undated headline still gets
  through), bounded by the silent-seed first pass and the 180-min dedup store. Minor
  over-alert risk only.

- **L7 (INFO) — Live-feed FOMC-day / Tier-3 asymmetry is conservative-only.** On a live
  FOMC day, several `FOMC …` rows each classify Tier 1
  ([calendar.py:216](src/collectors/calendar.py#L216)), widening the standdown vs the
  hardcoded one-row model; and `classify_tier` can emit Tier 3 where the hardcoded list
  has none. Both differences push toward *more* caution and neither can produce a
  falsely-AGGRESSIVE stance (the stance path reads only `tier == 1`). Informational.

- **L8 (INFO) — Surprise `INLINE` keeps the hot legs.** An INLINE (no-surprise)
  reaction still carries directional `btc_dir`/`xau_dir`. Harmless today (advisory
  only), but a latent trap for any future stance-clamp built on `event_reaction` (H2's
  fix) — that clamp must gate on `hot_cold ∈ {HOT, COLD, SHOCK}` and ignore INLINE.

- **L9 (INFO) — DST boundary-week fallback.** Around the Nov-1 EDT→EST change, a
  fallback-active week straddling the boundary could mistime a standdown by 1h. Not
  reproduced; flagged as a spot-check-only residue of the hand-authored schedule.

---

## CONFIRMED SOUND (the properties the task asked to *confirm*)

Each below was verified against source and adversarially re-checked; cites are
representative.

1. **Conservative-by-construction ladder.** Both STANDDOWN rules precede all three
   CAUTIOUS rules; AGGRESSIVE (rule 6) is second-to-last and additionally gated on
   `session_quality == "GREEN"`. Every forward-looking risk signal (RED, ATR>80,
   weekend, news, stale) pre-empts AGGRESSIVE. No ordering shadows a stricter later
   rule; no unreachable/contradictory rule. AGGRESSIVE is reachable **only** from
   GREEN + no-Tier-1-within-90m + calm + both-fresh + strong-bias(>60) + weekday.
   ([brain.py:316-386](src/engine/brain.py#L316-L386))

2. **No gap in the news→standdown boundary.** A Tier-1 at 31-45 min escapes rule 1
   (`>30`) but is forced RED by the session news floor (`<=45`,
   [session.py:193](src/engine/session.py#L193)) → rule 2 STANDDOWN. `[0,30]`→rule 1,
   `[31,45]`→session RED, `[46,90]`→rule 3 CAUTIOUS, `91+`→AGGRESSIVE candidate. The
   two coupled constants (`STANDDOWN_MINUTES=30` / `SESSION_RED_MINUTES=45`) interact
   correctly.

3. **No AGGRESSIVE from stale / partial / cold PRICE inputs — airtight.** Staleness is
   genuinely **per-symbol** (`last_message_time` is per-`AssetState`, written only for
   the routed symbol, [prices.py:318](src/collectors/prices.py#L318),
   [prices.py:531-542](src/collectors/prices.py#L531-L542)) — a live BTC stream cannot
   mask a dead PAXG stream. A cold snapshot hard-returns `is_stale: True`
   ([prices.py:598](src/collectors/prices.py#L598)) and zero fields → NEUTRAL
   (strength 0 < 60). `any_stale` (rule 5) pre-empts AGGRESSIVE (rule 6). Both aggTrade
   and kline frames prove liveness; library ping/pong never touches the data clock, so a
   silently-dead-but-open socket flips `is_stale` after 45s. The startup ready-timeout
   "proceeds anyway" path still builds off real (stale-flagged) snapshots, and the 30s
   heartbeat re-evaluates freshness every cycle. *(The settings.py:140 "not per-asset"
   comment refers only to the shared 45s **threshold value**, not the clock — the clock
   is per-asset.)*

4. **Live vs hardcoded event-impact taxonomy is consistent.** For CPI, Core PCE, NFP,
   FOMC (Federal Funds Rate), GDP Advance, and PPI, `classify_tier` produces the same
   tier the hardcoded list hand-assigns, and `derive_directional_bias` produces the
   same `btc/xau` legs — including the CPI/PCE BTC↓/XAU↑ divergence (inflation checked
   first). The real FF titles are handled: "Federal Funds Rate" hits an explicit Tier-1
   keyword ([settings.py:335](config/settings.py#L335)), "Non-Farm Employment Change"
   matches on the hyphen boundary, "Advance GDP q/q" (reversed) is caught by a dedicated
   guard ([calendar.py:214](src/collectors/calendar.py#L214)), and "FOMC Member …
   Speaks" / "ADP …" are guarded down to Tier 2. Switching source cannot silently change
   an event's stance meaning for the standard calendar.

5. **PAXG is treated as gold, not a BTC clone.** Gold gets tighter bias denominators
   (vwap 0.4 / momentum 0.3 / trend 1.5 vs BTC 1.0/1.0/3.0,
   [settings.py:85-87](config/settings.py#L85-L87)), a higher vol gate (85 vs 80), a
   48h/576-bar window, and a CVD magnitude floor of 1.0. All four per-symbol lookups
   route the correct scalar to PAXG; nothing crypto-tuned leaks by omission, and
   `change_24h` uses a fixed 288-bar offset so gold's 48h deque still reports a true 24h
   change. *(The one residual proxy-integrity gap — de-peg detection — is M2.)*

6. **Morning-brief look-ahead is clean.** The 06:00 brief renders later-today events
   only as prospective "if hot" conditionals — no brief-building function reads
   `actual`. The surprise layer is strictly past-only AND actual-gated:
   `get_recent_released_events` requires `actual not in (None,"")` **and**
   `window_start <= dt <= now` ([calendar.py:513-518](src/collectors/calendar.py#L513-L518)),
   with `compute_event_surprise` a second guard. On the hardcoded fallback it is inert
   (no `actual` key). "Today" is consistently the Dhaka calendar day; status boundaries
   have no premature-"done" off-by-one.

7. **RSS/news timestamps are timezone-correct — no shift.** `_entry_published_dhaka`
   reads feedparser's UTC-normalized `published_parsed`, builds
   `datetime(*struct[:6], tzinfo=utc)`, and `.astimezone(Dhaka)`
   ([news.py:118-125](src/collectors/news.py#L118-L125)) — verified end-to-end (12:00
   -0400 → 22:00 +06:00). The age math subtracts two Dhaka-aware datetimes
   ([news.py:259](src/collectors/news.py#L259)), so no 6h drift reaches the >60-min
   age-guard, the dedup TTL prune, or the dashboard window. Neither under-alerting
   (6h-older) nor over-alerting (6h-newer) is present.

8. **Calendar refresh architecture is sound within its horizon.** Import-seed to
   hardcoded → startup `await refresh_calendar` → 30-min interval → sanity gate →
   week-split merge → `[]`-on-any-failure fetch, with `get_calendar_source()` honestly
   reporting live/fallback. The plumbing is correct; the failures are the *horizon*
   (C2) and the *coverage-blind sanity gate* (C3), not the refresh mechanics.

---

## Cross-cutting theme

The stance **logic** is conservative-by-default and never overconfident *given correct
inputs* — this is well established (confirmations 1-3). The residual risk is entirely
in the **input-supply / orchestration layer** the audit's happy-path treated as
trustworthy: a frozen rebuild loop (C1), a coverage-blind calendar merge (C3) and
horizon exhaustion (C2), and a thin-but-fresh seed (M3) can each present old or
incomplete data as current without tripping any staleness or health signal — precisely
the seams the ATLAS severity rule cares most about. Separately, the single top-line
verdict is structurally blind to real-time breaking news (H1) and post-release
volatility (H2/M1), so the most permissive stance can sit beside the loudest alert. A
dedicated **input-freshness / served-state-age / Tier-1-coverage** pass is recommended
before the stance pipeline is declared audit-clean.

*End of report — findings only; no code was modified.*

---

# Addendum — Stance-Derivation Threshold Inventory

> **Added:** 2026-07-01 · **Mode:** VERIFICATION ONLY — find & report, no code changed.
> Answers four questions: (A) every threshold in stance derivation, with `file:line`
> and centralized-vs-scattered; (B) each marked JUSTIFIED or ARBITRARY; (C) whether
> session boundaries are defined once; (D) whether 06:00 + UTC+6 are defined once.

## A/B — Threshold table

**JUSTIFIED** = traceable to a stated reason (CLAUDE.md §-cite or an in-code rationale
naming *why that value*). **ARBITRARY** = a bare hand-chosen number with no reason for
*that specific value* (the mechanism may be justified, but the magnitude is not).

### Tier 1 — thresholds `decide_stance` reads directly ([brain.py:293-386](src/engine/brain.py#L293-L386))

| Threshold | Value | Location | Central? | Role in stance | Verdict |
|---|---|---|---|---|---|
| `STANDDOWN_MINUTES` | 30 | [settings.py:57](config/settings.py#L57) | ✅ config | Rule 1: Tier-1 ≤30m → STANDDOWN | **JUSTIFIED** — CLAUDE.md §5 ladder ("Tier 1 within 30 min → STANDDOWN") |
| `CAUTION_MINUTES` | 90 | [settings.py:58](config/settings.py#L58) | ✅ config | Rule 3: Tier-1 ≤90m → CAUTIOUS | **JUSTIFIED** — §5 ("within 90 min → CAUTIOUS") |
| `ATR_SPIKE_PERCENTILE` | 80 | [settings.py:93](config/settings.py#L93) | ✅ config | Rule 4: ATR pct >80 → CAUTIOUS | **JUSTIFIED** — §5 ("ATR percentile > 80 → CAUTIOUS") + §7 |
| `ATR_SPIKE_PERCENTILE_XAU` | 85 | [settings.py:94](config/settings.py#L94) | ✅ config | Gold's higher bar into `_desk_volatility` → rules 4 & session | **PARTIAL** — the *rationale* (PAXG thin tape can spike a pct off one bar, T5) is stated & sound; the specific **85** is ARBITRARY (no derivation) |
| `BIAS_STRONG` | 60 | [settings.py:66](config/settings.py#L66) | ✅ config | Rule 6: `max(strength) > 60` gates AGGRESSIVE | **JUSTIFIED** — §5 ("bias_strength > 60 → AGGRESSIVE") |
| `STALE_SECONDS` | 45 | [settings.py:137](config/settings.py#L137) | ✅ config | Sets `is_stale` → rule 5 `any_stale` blocks AGGRESSIVE | **JUSTIFIED** — derived as `STATE_REBUILD_SECONDS(30) + margin` to avoid boundary flap (T3, documented in-line) |

### Tier 2 — thresholds feeding stance *inputs* (session downgrade, bias strength, news risk)

| Threshold | Value | Location | Central? | Role | Verdict |
|---|---|---|---|---|---|
| `SESSION_RED_MINUTES` | 45 | [settings.py:59](config/settings.py#L59) | ✅ config | Session news floor: Tier-1 ≤45m → force RED → rule 2 STANDDOWN ([session.py:193](src/engine/session.py#L193)) | **JUSTIFIED** — §7 ("Tier 1 news within 45 min → force RED") |
| `NEWS_MEDIUM_MINUTES` | 240 | [settings.py:60](config/settings.py#L60) | ✅ config | `compute_news_risk_level` MEDIUM band ([brain.py:288](src/engine/brain.py#L288)) — display gauge only, not a stance rung (see L3) | **ARBITRARY** — 240 has no §-cite; the MEDIUM band figure is unstated |
| `BIAS_NEUTRAL_BAND` | 20 | [settings.py:80](config/settings.py#L80) | ✅ config | strength <20 → NEUTRAL → cannot reach rule 6 | **ARBITRARY** — no stated reason for 20 |
| Bias weights VWAP/MOM/TREND/CVD | 0.35 / 0.25 / 0.25 / 0.15 | [settings.py:72-75](config/settings.py#L72-L75) | ✅ config | Compose `bias_strength` that rule 6 tests | **ARBITRARY** — only stated constraint is *sum = 1.0*; the split itself is unjustified |
| Bias full-vote pcts (BTC) | 1.0 / 1.0 / 3.0 | [settings.py:77-79](config/settings.py#L77-L79) | ✅ config | Normalise each signal to ±1 before weighting | **ARBITRARY** — hand-chosen denominators, no derivation |
| Bias full-vote pcts (XAU override) | 0.4 / 0.3 / 1.5 | [settings.py:85-87](config/settings.py#L85-L87) | ✅ config | Per-symbol PAXG normalisation | **PARTIAL** — *direction* justified (gold's tighter ranges shouldn't compress to NEUTRAL, T1/SYSTEM_ANALYSIS §3); exact values ARBITRARY |
| `CVD_MIN_MAGNITUDE_BY_SYMBOL[XAU]` | 1.0 | [settings.py:90](config/settings.py#L90) | ✅ config | Suppresses thin-PAXG order-flow vote | **ARBITRARY** — in-line comment self-labels it "PROVISIONAL (T2)" |
| Weekend cap → YELLOW | (level) | [session.py:43](src/engine/session.py#L43), [settings.py:38-49](config/settings.py#L38-L49) | ✅ config | Caps GREEN→YELLOW → suppresses rule 6 on weekends | **JUSTIFIED** — §7 ("Weekend → GREEN become YELLOW, thin crypto liquidity") |

### Tier 3 — news-monitor sensitivity that triggers ad-hoc (Type C) alerts

| Threshold | Value | Location | Central? | Role | Verdict |
|---|---|---|---|---|---|
| `ALERT_SCORE_MIN` | 4 | [settings.py:117](config/settings.py#L117) | ✅ config | score ≥4 → immediate Telegram+Discord ([scorer.py:35](src/engine/scorer.py#L35)) | **JUSTIFIED** — §8 ("Score ≥ 4 → immediate alert") |
| Tier base scores | {1:4, 2:3, 3:1} | [scorer.py:54](src/engine/scorer.py#L54) `_TIER_BASE_SCORE` | ⚠️ **SCATTERED** — module const, **not** in settings | Maps tier→base score that `ALERT_SCORE_MIN` then gates | **PARTIAL** — chosen so Tier-1=4 clears the gate and Tier-3=1 stays "log only" (§8 "Score < 2 → log only"); reasoned, but the map itself is a magic literal outside config (violates §11 "no magic numbers outside settings.py") |
| "≥2 distinct Tier-1 → score 5" | `2` and `5` | [scorer.py:261-262](src/engine/scorer.py#L261-L262) | ⚠️ **SCATTERED** — inline literals | Escalates compounding catalysts to max severity | **ARBITRARY** — bare literals, no stated reason, and hardcoded not in config |
| `SOURCE_CREDIBILITY_DOCK` | 0.8 | [settings.py:226](config/settings.py#L226) | ✅ config | source_weight <0.8 docks one notch → can drop a 4 below the alert gate | **PARTIAL** — mechanism justified (T7: Cointelegraph 0.75<0.8 docks); the 0.8 cutoff itself is ARBITRARY |
| `PRE_EVENT_WARNING_MINUTES` | 45 | [settings.py:62](config/settings.py#L62) | ✅ config | Fires §9 Type B pre-event warning | **JUSTIFIED** — §9 Type B ("45 min before any Tier 1 event") |
| `DEDUP_SIMILARITY_THRESHOLD` | 0.6 | [settings.py:225](config/settings.py#L225) | ✅ config | Jaccard ≥0.6 → same story, one alert | **ARBITRARY** — no stated reason for 0.6 |
| `NEWS_MAX_AGE_MINUTES` | 60 | [settings.py:223](config/settings.py#L223) | ✅ config | Headlines >60m are seeded, never alerted | **ARBITRARY** — reasonable but unjustified magnitude |

### Non-stance note
`_SIGNAL_FLAT_EPS = 0.05` ([brain.py:65](src/engine/brain.py#L65)) is a scattered
module literal, but it only shapes the human-readable bias *reason string* — it does
**not** enter the score or the stance — so it is out of scope here (noted for §11 hygiene).

## Summary of A/B

- **Centralization is good but not total.** Every stance-*ladder* threshold (Tier 1
  table) lives in `config/settings.py` — §11 is honored on the load-bearing path.
- **Two scattered exceptions in the alert-sensitivity path**, both in
  [scorer.py](src/engine/scorer.py): `_TIER_BASE_SCORE` ({1:4,2:3,3:1},
  [scorer.py:54](src/engine/scorer.py#L54)) and the inline `≥2 → 5` escalation
  ([scorer.py:261-262](src/engine/scorer.py#L261-L262)). These are magic numbers
  outside config — the only §11 violations among stance/alert thresholds.
- **Justification is thin on the bias-scoring internals.** The stance *rungs* trace to
  CLAUDE.md §5/§7/§8. But everything that *computes bias_strength* — the 4 weights, the
  6 full-vote denominators, the NEUTRAL band, the CVD floor — is hand-tuned with no
  stated derivation; several are self-labeled "PROVISIONAL". Since rule 6 keys on
  `strength > 60`, an unjustified weight/denominator directly moves the AGGRESSIVE gate.
  Not a defect, but the AGGRESSIVE trigger rests on un-backtested constants.

## C — Session boundary times: defined ONCE ✅

Confirmed single source. `SESSION_WINDOWS` ([settings.py:38-49](config/settings.py#L38-L49))
is the sole definition of every open/close time. [session.py](src/engine/session.py)
derives `_ORDERED_WINDOWS` from it at import ([session.py:90-96](src/engine/session.py#L90-L96))
and every function reads that — no times are re-typed in the clock module.

**The dashboard does not duplicate the window times.** `SessionTimeline.jsx` renders
`state.day_schedule` ([SessionTimeline.jsx:3](dashboard/src/components/SessionTimeline.jsx#L3)),
which the backend builds from `SESSION_WINDOWS` — the boundaries flow over the wire, not
copied into JS. A grep for `15:00`/`17:30`/`19:30`/`21:30`/window names in `dashboard/src`
returns zero hits. ✅

⚠️ **One partial duplication (not the boundaries themselves):** the two stance-window
constants `STANDDOWN_MINUTES = 30` and `CAUTION_MINUTES = 90` are **re-declared** in the
frontend ([config.js:36-37](dashboard/src/config.js#L36-L37)) as literals, copies of
[settings.py:57-58](config/settings.py#L57-L58). They drive the dashboard's NewsRiskMeter
rows. Because JS can't import the Python config this is somewhat unavoidable, but the copy
is **unguarded** — if 30/90 change in `settings.py`, the dashboard silently disagrees.
Worth a comment cross-linking the two files (as T10 already did for `STALE_THRESHOLD_S`).

## D — 06:00 brief time & UTC+6 offset: defined ONCE ✅ (with a cosmetic caveat)

**06:00 — single source.** `MORNING_BRIEF_HOUR = 6` / `MORNING_BRIEF_MINUTE = 0`
([settings.py:120-121](config/settings.py#L120-L121)) are the sole definition. The
scheduler cron reads them ([telegram.py:566](src/outputs/telegram.py#L566)) **and** the
brief's own display caption formats from the same constants
(`brief_time = f"{MORNING_BRIEF_HOUR:02d}:{MORNING_BRIEF_MINUTE:02d}"`,
[telegram.py:335](src/outputs/telegram.py#L335)) — scheduler and display agree by
construction. ✅ The only literal "06:00" strings are in **comments / log lines**
([api.py:610](src/outputs/api.py#L610), docstrings) — cosmetic, not logic.

**UTC+6 — single source.** `DHAKA_TZ = "Asia/Dhaka"` ([settings.py:27](config/settings.py#L27))
is the canonical offset; every Python module resolves time via
`pytz.timezone(DHAKA_TZ)` (session, brain, calendar, news, prices, telegram, api,
alert_log — all import the one constant). No module hardcodes a `timedelta(hours=6)` in
production code (only test files build a fixed offset for determinism). ✅

Two acceptable-but-present literal-offset spots, neither a scheduler/display split:
- **Data, not config:** `config/events_2026.py` stores each event time as an ISO string
  carrying a literal `+06:00` (~30 rows). These are Dhaka-local event *timestamps*
  (Asia/Dhaka has no DST, so the offset is constant), not a re-definition of the offset —
  acceptable, though it embeds "6" many times.
- **Cross-language, unavoidable:** the React app re-states the zone string `"Asia/Dhaka"`
  for its live clock ([App.jsx:20](dashboard/src/App.jsx#L20)) and last-update formatting
  ([useAtlasState.js:137](dashboard/src/hooks/useAtlasState.js#L137)). It can't import the
  Python constant; low-risk since it's the same IANA name.

## Bottom line

- Stance-ladder thresholds: **centralized ✅** and **justified ✅** against CLAUDE.md.
- Bias-scoring internals feeding those thresholds: centralized ✅ but **largely ARBITRARY**
  (hand-tuned, some "PROVISIONAL") — the AGGRESSIVE gate rests on un-backtested weights.
- Alert-sensitivity path: mostly centralized, but **two §11-violating magic numbers in
  scorer.py** (`_TIER_BASE_SCORE`, the `≥2 → 5` literals).
- Session boundaries: **defined once ✅**, not duplicated to the dashboard (though
  `STANDDOWN/CAUTION_MINUTES` are re-typed in `config.js`, unguarded).
- 06:00 brief & UTC+6 offset: **each defined once ✅**; remaining literals are comments,
  event data, or the unavoidable cross-language zone string.

*End of addendum — findings only; no code was modified.*

---

# Addendum 2 — Abnormal-Conditions / Long-Running-Service Audit

> **Added:** 2026-07-01 · **Mode:** VERIFICATION ONLY — find & report, no code changed.
> **Scope:** ATLAS is an always-on service, so this pass audits behaviour under
> *abnormal* inputs — data-source failures, timing edge cases, and conflicting/
> overlapping signals — rather than the happy path. For each data-source failure the
> question asked was specifically: **does the stance degrade toward CAUTIOUS/STANDDOWN
> (or at least flag the failure visibly), or does the system silently continue on
> stale/absent data?** Every finding carries `file:line` + a concrete reproduction.
> The ATLAS severity rule applies: any path that presents *stale / missing / failed
> data as if it were live/current* is CRITICAL.

## Summary table

| # | Severity | Finding | Anchor |
|---|---|---|---|
| A1 | **HIGH** ✅ RESOLVED | Total RSS outage is **invisible on the dashboard** — "couldn't check for news" renders identically to "no breaking news". The honest signal exists only in `/api/health` + logs, which the cockpit never reads | [api.py:415-417](src/outputs/api.py#L415-L417), dashboard has no `/api/health` consumer |
| A2 | **MEDIUM** ✅ RESOLVED | Session-quality windows are **fixed Dhaka clock bands** and do NOT track London/NY DST — GREEN windows drift ~1h vs the real sessions for ~half the year | [settings.py:38-49](config/settings.py#L38-L49), [session.py:90-96](src/engine/session.py#L90-L96) |
| A3 | **MEDIUM** ✅ RESOLVED | WS-down-but-REST-up masks tick-stream death: each reconnect re-seed bumps `last_message_time`, so `is_stale` stays False through early backoff and only flickers true after backoff reaches the 60s cap (> 45s `STALE_SECONDS`) | [prices.py:437-478](src/collectors/prices.py#L437-L478), [prices.py:577-579](src/collectors/prices.py#L577-L579) |
| A4 | **MEDIUM** ✅ RESOLVED | 06:00 brief has **no retry/queue** and no proactive failure surface — a transient outage at 06:00 (both channels) loses the brief for the day; only `delivered:false` in the JSONL log + a WARNING record it | [telegram.py:462-469](src/outputs/telegram.py#L462-L469), [telegram.py:572](src/outputs/telegram.py#L572) |
| A5 | LOW ✅ RESOLVED | Brief `misfire_grace_time=3600`: a host asleep/down >1h across 06:00 silently skips that day's brief with no catch-up | [telegram.py:572](src/outputs/telegram.py#L572) |
| A6 | LOW ✅ RESOLVED | Restart clears the in-memory `sent_pre_event_ids` set → a Tier-1 already inside the 45-min pre-event window gets its Type B warning **re-sent** after a restart | [api.py:564](src/outputs/api.py#L564) |
| A7 | LOW | Two simultaneous Tier-1 events: `get_next_tier1_event` returns only the soonest, so the Type B pre-event warning names **one** of them (standdown timing is still correct for both) | [calendar.py:481-491](src/collectors/calendar.py#L481-L491), [telegram.py:526-535](src/outputs/telegram.py#L526-L535) |

## CONFIRMED SOUND under abnormal conditions

- **Live calendar fetch failure → clean fallback (no partial/corrupt view).** ✅
- **RSS feed down/malformed → monitor survives; failure is distinguishable in logs + `/api/health`.** ✅ (the *dashboard*-side blindness is A1)
- **Midnight UTC+6 rollover → 06:00 brief fires on the correct Dhaka day.** ✅
- **System restart mid-day → a fresh stance is recomputed from current data (never a cached stance).** ✅
- **Breaking-news alert vs. calendar-driven rebuild → no race, no torn state.** ✅ (single-writer)

---

## HIGH

### A1 — Total RSS outage is invisible on the dashboard ("no news" vs "couldn't check")

**What.** `fetch_feed` is correctly resilient: any failure logs a WARNING, sets
`_feed_status[name] = "down"` ([news.py:153-163](src/collectors/news.py#L153-L163)),
and returns `[]` — the monitor never crashes and `poll_once` still runs
([news.py:220-229](src/collectors/news.py#L220-L229)). The down/ok distinction is
exposed operationally: `get_feed_status()`
([news.py:403-410](src/collectors/news.py#L403-L410)) → `assemble_health` flips
`degraded` when `any(status == "down")`
([api.py:209-210](src/outputs/api.py#L209-L210)) → `GET /api/health`.

**The gap.** The dashboard consumes **only** the WebSocket `AtlasState`
([api.py:722-742](src/outputs/api.py#L722-L742)), and `AtlasState` carries **no feed-
health field** — `build_atlas_state` never sees `get_feed_status()`, and
`_build_current_state` doesn't attach one
([api.py:402-444](src/outputs/api.py#L402-L444)). A grep of `dashboard/src` for
`api/health`, `feed_status`, or `news_feeds` returns **zero hits** — nothing on the
cockpit ever reads the health endpoint. So when every RSS feed is down, the dashboard
shows the same thing it shows on a genuinely quiet news day: no new breaking alerts.
"We couldn't check for news" is rendered identically to "there is no news."

**Scenario.** All 10 feeds start returning HTTP 503 (or the host loses DNS). `/api/health`
honestly reports `status: "degraded"` with each feed `"down"` and a WARNING is logged
every 120s. But the trader watching the cockpit sees a clean AlertFeed and an unchanged
news gauge (the gauge is calendar-driven, not RSS-driven), concludes "all quiet," and
sizes up — while, unknown to them, an exchange-hack headline is going unmonitored.

**Why HIGH (and CRITICAL-adjacent).** This is exactly the ATLAS failure mode: a *failed*
data source presented on the primary surface as if it were *fine*. It is held back from
full CRITICAL only because an honest signal genuinely exists at `/api/health` + in logs —
but the trader's actual cockpit cannot distinguish the two states. Per the task's explicit
requirement ("these must be distinguishable in logs/dashboard"), the log/health side
passes and the dashboard side fails.

**Report-only recommendation.** Attach `news_feed_status` (and `calendar_source`) to
`AtlasState` in `_build_current_state` (additive, like `day_schedule`), and render a
"news monitor degraded — N/10 feeds down" banner on the cockpit so blindness is visible
where the trader actually looks. *(Do not apply — audit only.)*

---

## MEDIUM

### A2 — Session-quality windows are fixed Dhaka clock bands; they don't track London/NY DST

**What.** `SESSION_WINDOWS` defines every window as a static Dhaka `HH:MM` band —
"London Open 15:00–17:30", "London/NY Overlap 19:30–21:30", etc.
([settings.py:38-49](config/settings.py#L38-L49)) — and `session.py` derives
`_ORDERED_WINDOWS` from those literals once at import
([session.py:90-96](src/engine/session.py#L90-L96)). Asia/Dhaka has no DST (fixed
+06:00), so those bands never move. But the actual sessions they model **do** move in
Dhaka terms across DST: London is UTC+0 (GMT, winter) / UTC+1 (BST, summer) and New York
is UTC−5 (EST) / UTC−4 (EDT), while Dhaka is fixed UTC+6. A London 08:00 open is 14:00
Dhaka in summer but 15:00 Dhaka in winter; the NY 08:00–09:30 open likewise shifts an
hour. The GREEN "London/NY Overlap" band therefore aligns with the true overlap for only
one of the two DST regimes.

CLAUDE.md §7 explicitly flags the DST hazard but scopes the fix to the *calendar* ("US
releases shift 1h earlier in Dhaka Mar 8 – Nov 1 (EDT). **Handle in calendar**") — and
indeed the hardcoded calendar hand-encodes it (EDT 18:30 vs EST 19:30, e.g.
[events_2026.py:112](config/events_2026.py#L112) vs
[events_2026.py:106](config/events_2026.py#L106)) and the live feed carries its own
offset. But the **session clock got no equivalent DST handling** — `get_session_state`
takes no date-dependent offset and the window table is a plain literal.

**Scenario.** During EDT (summer), the real London/NY overlap runs ~18:30–20:30 Dhaka;
the config's GREEN "Overlap" band is 19:30–21:30. So for ~half the year the desk is told
21:00 Dhaka is peak-liquidity GREEN when the NY session is already an hour past its
open-hour peak, and 18:30–19:30 (genuine overlap) is scored one band lower. The
misalignment reverses at the Mar/Nov switch.

**Why MEDIUM (not CRITICAL).** The data isn't stale or frozen — the clock is honest about
*what Dhaka time it is*; it's the *quality label* that is calibrated to one DST regime and
drifts an hour in the other. It can nudge a borderline window between GREEN and YELLOW
(and GREEN is a precondition for AGGRESSIVE, rule 6), but it never presents dead data as
live. Report-only recommendation: make the window bounds DST-aware (shift the London/NY
windows +1h Dhaka outside the US DST span), or define them off a UTC anchor and render in
Dhaka, mirroring how the calendar already handles the same 1h shift.

### A3 — WS-down-but-REST-up masks tick-stream death from the staleness guard

**What.** The staleness guard is driven by `last_message_time`, and a **successful REST
re-seed sets it to now** ([prices.py:477-478](src/collectors/prices.py#L477-L478)). The
`run()` loop re-seeds at the top of every reconnect iteration
([prices.py:367-383](src/collectors/prices.py#L367-L383)), and the background
`_seed_repair_loop` re-seeds cold symbols every 60s
([prices.py:388-424](src/collectors/prices.py#L388-L424)). So if the WebSocket is down
but the REST hosts still answer, each re-seed refreshes the klines **and** stamps
`last_message_time = now`, keeping `is_stale = False`
([prices.py:577-579](src/collectors/prices.py#L577-L579)) even though **no live tick is
arriving** — `_on_trade` never fires, so `last_price` only advances to the latest 5-minute
REST close on each re-seed ([prices.py:546-553](src/collectors/prices.py#L546-L553)).

Backoff math: `retry_delay = min(60, 1·2^attempt)`
([prices.py:205-211](src/collectors/prices.py#L205-L211), `WS_BACKOFF_BASE=1`,
`WS_BACKOFF_MAX=60`). The first ~6 attempts (1+2+4+8+16+32 ≈ 63s) re-seed **faster** than
the 45s `STALE_SECONDS`, so through the early outage `is_stale` never trips. Only once
backoff saturates at the 60s cap does `is_stale` flip true — and only for the ~15s window
between the 45s mark and the next 60s re-seed, i.e. **intermittently**, not steadily.

**Scenario.** Binance WS endpoint starts refusing upgrades (proxy/firewall change) but
`data-api.binance.vision` REST still serves. For the first minute the collector re-seeds
every few seconds; snapshots read `is_stale=False` with `last_price` frozen at each
5-minute REST close. The stance path sees fresh-looking, non-stale prices and can reach
AGGRESSIVE on data that is only refreshed once per backoff cycle, with the live tape dark.

**Why MEDIUM (not CRITICAL).** The data is *coarse-but-genuinely-refreshed* (each re-seed
pulls current 5m klines), not frozen — so this is a partial liveness-signal conflation
rather than pure stale-as-live. But the guard's meaning ("we are receiving live data")
is weaker than it appears: it certifies REST-seed recency, not tick-stream health.
Report-only recommendation: track a separate WS-liveness clock (bumped only by streamed
frames, not by REST seeds) so a dead socket surfaces even while re-seeding succeeds; or
flag the snapshot when `last_price` hasn't advanced across N re-seeds.

### A4 — 06:00 morning brief: no retry, no queue, failure surfaced only in the log

**What.** `generate_and_send_brief` sends once to each channel and records the outcome;
a failed send is caught inside `send_telegram_message` (never raises,
[telegram.py:430-432](src/outputs/telegram.py#L430-L432)) and returns False. There is
**no retry and no queue** — the job simply returns. The only trace of a failed brief is
`record_alert({... "delivered": tg_ok or dc_ok ...})` writing `delivered:false` to
`data/alerts_log.jsonl` ([telegram.py:464-468](src/outputs/telegram.py#L464-L468)) plus a
WARNING log line. Nothing proactively tells the trader "your 06:00 brief did not go out."

Discord is a genuine second channel (`dc_ok`), so a Telegram-only outage is covered — the
brief is lost **only if both channels fail at 06:00**. But note this compounds the KNOWN
OPEN BUG (invariant #8): with the invalid `TELEGRAM_CHAT_ID`, Telegram already silently
no-ops **every** day, so the brief rides entirely on Discord — and if Discord also blips
at 06:00, the day's brief is gone with no second attempt.

**Scenario.** At 06:00 Dhaka the network is briefly flaky; both the Telegram POST and the
Discord webhook time out. The cron job fires exactly once, both sends fail, `delivered:false`
is appended to the JSONL, a WARNING is logged — and no brief arrives. Unless someone reads
the log/JSONL, the missing brief is indistinguishable from "I just haven't looked yet."

**Why MEDIUM.** This is a delivery-durability gap on a once-daily, safety-relevant output,
not a stale-state-shown-as-live bug — and it is honestly recorded (`delivered:false`),
just not anywhere the trader is looking. Report-only recommendation: add a bounded retry
(e.g. 3× with backoff within the misfire grace) and/or a "brief failed to deliver" health
flag; at minimum surface the last brief's `delivered` status on the dashboard/health.

---

## LOW

### A5 — Brief misfire beyond the 1h grace silently skips the day
`schedule_morning_brief` sets `misfire_grace_time=3600`
([telegram.py:572](src/outputs/telegram.py#L572)). If the host is asleep/down through
06:00 and wakes **within** an hour, APScheduler still fires the (coalesced) job — good.
But if it wakes **after** 07:00, the 06:00 fire is a *misfire* and is dropped; the next
run is tomorrow 06:00. No catch-up brief is generated for the missed day, and (like A4)
the only trace is the absence. Consistent with the restart behaviour in A6. Acceptable
for a laptop-hosted advisory, but worth an explicit "brief skipped (host asleep)" log or a
one-shot catch-up on startup if the day's brief hasn't been sent.

### A6 — Restart re-sends a pending pre-event warning (in-memory dedup set is cleared)
The Type B pre-event dedup set is created fresh on every startup:
`app.state.sent_pre_event_ids = set()` ([api.py:564](src/outputs/api.py#L564)). The
warning fires once per event *within a process lifetime* — but a restart wipes the set.
So if ATLAS restarts while a Tier-1 event is still inside its `[0, 45min]` warning window
([telegram.py:475-483](src/outputs/telegram.py#L475-L483)), the next rebuild cycle sees
the event un-warned and **re-sends** the Type B warning (Telegram + Discord). A duplicate
warning is a minor annoyance, not a wrong signal, hence LOW. (The morning-brief cron does
*not* double-fire on restart — its next run time is computed forward, so a restart after
06:00 correctly waits for tomorrow.) Report-only: persist warned event_ids (a small file,
like the alert log) if duplicate suppression across restarts is wanted.

### A7 — Two simultaneous Tier-1 events: only the soonest is named in the warning
`get_next_tier1_event` returns the single `min`-by-datetime future Tier-1
([calendar.py:481-491](src/collectors/calendar.py#L481-L491)); ties resolve to whichever
`min` encounters first. The **stance is unaffected** — both events share the same
`minutes_until`, so the standdown/CAUTIOUS timing is correct regardless of which is
returned. But the Type B pre-event warning
([telegram.py:526-535](src/outputs/telegram.py#L526-L535)) and `event_reaction` name only
the returned event, so a genuinely simultaneous second Tier-1 (e.g. a same-slot GDP +
FOMC minute collision) is not called out by name. The morning brief still lists both (it
iterates the full day). Sequential (non-simultaneous) Tier-1s are handled correctly: once
the first passes, the second becomes the soonest on the next cycle — no race. LOW.

---

## Notes on the "conflicting/overlapping signals" dimension

- **No torn/inconsistent stance under concurrency.** The rebuild loop is the sole writer
  of `AtlasState`: it builds a *complete* new dict, then swaps the reference in one
  assignment ([api.py:461-463](src/outputs/api.py#L461-L463)), and every reader only reads
  the holder. The breaking-news monitor writes only its own `_recent_store`; the rebuild
  loop *reads* that store at build time via `get_recent_alerts`
  ([api.py:416](src/outputs/api.py#L416)). So a breaking alert arriving during a
  calendar-driven stance change cannot produce a half-updated state — the reader always
  sees a whole, self-consistent dict. **Confirmed sound.**
- **But breaking news / surprise reactions still don't *move* the stance** — they are
  appended to `active_alerts` only ([api.py:417](src/outputs/api.py#L417),
  [api.py:442-443](src/outputs/api.py#L442-L443)). That is the *separate* structural gap
  already filed as **H1/H2** in the first report (AGGRESSIVE can sit beside a live DANGER
  alert). It is a design gap, not a race — reconfirmed here from the concurrency angle.

*End of Addendum 2 — findings only; no code was modified.*

---

# Addendum 3 — Test-Suite Extension & TELEGRAM_CHAT_ID Regression Guard

> **Date:** 2026-07-01 · **Mode:** AUTHORIZED CODE + TESTS (not verification-only).
> This phase was explicitly requested: extend the suite, and add a startup check for
> the chat-id bug. Distinct from Addenda 1–2 (which changed no code). One focused
> production change was made (a Telegram-cred validator + a loud startup check);
> everything else is new tests + this report + `HISTORICAL_REPLAY_REPORT.md`.

## Result at a glance

| Metric | Before | After |
|---|---|---|
| Tests passing | **438** | **526** (+88) |
| xfail (documented gaps) | 0 | **3** |
| Failures | 0 | **0** |
| Coverage (TOTAL) | 82% (327 miss / 1773) | 82% (323 miss / 1808) |
| `src/outputs/telegram.py` | 91% | **95%** |
| `src/engine/brain.py` | 100% | 100% |

Overall % held at 82% while adding 35 statements of new validator code **and** 91
tests. The percentage did not climb because the residual uncovered lines are live
async/network paths (`prices.py` WS, `discord.py` webhook, `main.py` uvicorn, the
`api.py` live-startup branch) that require a real event loop / network and are
intentionally not unit-tested. The new logic itself is covered ≥95%.

## What was added

1. **`tests/test_stance_matrix.py` (34)** — every rule of the §5 `decide_stance`
   ladder fired in isolation; every ORDER boundary (which rule wins when two apply);
   every NUMERIC threshold (30/90-min, ATR 80 strict-`>`, bias 60 strict-`>`); and the
   audit's core concern — the CONSERVATIVE-DEFAULT paths (stale never escalates to
   AGGRESSIVE nor to STANDDOWN-alone; strong bias without GREEN never unlocks
   AGGRESSIVE; None event/ATR are safe). Plus wired `build_atlas_state` combinations
   proving calendar × session × price × news resolve end-to-end.
2. **`tests/test_integration_pipeline.py` (12)** — the four sources → brain → BOTH
   the Telegram brief and the dashboard state, for a NORMAL day and each FAILURE mode:
   stale prices (flagged in stance + health + brief), no-calendar/fallback, missing
   Telegram creds (graceful no-op), Telegram HTTP-403 + network exception (return
   False, never raise), news-feed-down (health degraded + breaking-alert merge),
   partial/None price fields (no crash, JSON-serialisable).
3. **`tests/test_telegram_chatid_regression.py` (25)** — see the dedicated section.
4. **`tests/test_historical_replay.py` (17 pass + 3 xfail)** + **`HISTORICAL_REPLAY_REPORT.md`**
   — quiet / FOMC / NFP / breaking-shock day archetypes; verdict: the decision core
   matches reasonable trader judgment. See that report for the full write-up.

## Finding A — TELEGRAM_CHAT_ID is **NOT** actually 75 chars (invariant #8 is a measurement artifact)

**Severity: informational — corrects a load-bearing invariant.**

CLAUDE.md domain-invariant #8 states the `.env` chat id is "75 characters" and the
bug is OPEN. **On re-measurement this is a measurement artifact, not a live defect:**

- The raw `.env` line is `TELEGRAM_CHAT_ID=<10 digits><spaces># numeric chat / channel id`
  — a valid 10-digit id **followed by an inline comment**.
- `python-dotenv` strips the inline comment, so `settings.get_secret("TELEGRAM_CHAT_ID")`
  — the value the app actually POSTs to the Bot API — returns a valid **10-digit
  integer** (`is_valid_telegram_chat_id` → True; length 10, all digits).
- The "75 chars" figure came from a naïve `split('=')[1]` that kept the trailing
  comment. The value **ATLAS uses** is well-formed.

This reconciles with the `atlas-alert-creds-live` auto-memory (creds work) — that
memory was correct; invariant #8's raw-line measurement was not. **Recommend updating
CLAUDE.md invariant #8** to note the chat id is valid once dotenv-parsed (the raw line
carries a comment). `test_live_env_chat_id_is_deliverable` now standing-guards this:
if `.env` ever regresses to a non-deliverable value, CI fails loudly.

## Finding B — the requested startup check (the code change)

Added to `src/outputs/telegram.py` (pure, tested):

- `is_valid_telegram_chat_id(chat_id)` — a chat id is an optional `-` then 1..20
  digits; rejects None/empty/token-like/URL/over-long (the bug fingerprint).
- `assert_valid_telegram_chat_id(chat_id)` — **fails fast + loud** (raises `ValueError`).
- `validate_telegram_config()` / `check_telegram_config_loud()` — the latter logs an
  unmissable multi-line **ERROR banner** at startup when creds can't deliver.

Wired into the `api.py` lifespan as **step 0** of live startup (result cached on
`app.state.telegram_ok`). **Design decision (flagged for your call):** the startup
check is **loud but non-fatal** — it logs the ERROR banner and continues, rather than
crashing the process. Rationale: CLAUDE.md §2/§11 make graceful degradation
load-bearing — a misconfigured *output* channel (Telegram) must not take down the
price collector + dashboard, which are the primary service. The raising primitive
(`assert_valid_telegram_chat_id`) exists if you'd prefer a hard fail; say the word and
I'll switch step 0 to raise. The invisible silent-no-op (invariant #8's real danger)
is now impossible — it is either valid, or it screams in the log.

**E2E "after the fix" test:** `test_e2e_message_reaches_telegram_after_fix` drives the
full `send_telegram_message` path with a valid chat id and a stubbed transport, and
asserts the POST reached `…/bot<token>/sendMessage` carrying the correct `chat_id` and
`parse_mode=HTML`. (A *real* live send was deliberately not wired into the test — it is
outward-facing and would spam the chat on every CI run; offer stands to do one manual
live send to confirm delivery if you want it.)

## Finding C — 3 breaking-news coverage gaps surfaced by the replay — ✅ RESOLVED (2026-07-02)

> **✅ RESOLVED — 2026-07-02.** All three gaps closed; the `xfail` tripwires are now
> real passing tests (suite 653+3xfail → **657 passed, 0 xfailed**). **GAP-1**:
> `"airstrikes"` added to `TIER_1_KEYWORDS` + the geopolitical direction theme +
> `_TIER1_EVENT_GROUP`. **GAP-2**: `"spot bitcoin etf"`/`"spot etf"` added to
> `TIER_1_KEYWORDS`, and a verb-proximity rule in `infer_news_direction` reads the ETF
> decision's direction from the verb (`approves`/`rejects`) even when it isn't adjacent
> to "etf" — denial checked first so a rejection never reads as an approval. **GAP-3**:
> the hack direction theme gained `hacked`/`hacks`/`stolen`/`theft`/`heist`, so a real
> exchange hack now infers BTC↓/XAU↑ (§8 flight-to-safety), not Mixed/Mixed. Tests in
> `tests/test_historical_replay.py` (+ an ETF-denial mirror). No false positives
> introduced (all `test_scorer.py` exclusion/precedence tests still pass).

`HISTORICAL_REPLAY_REPORT.md` §4 details these (each pinned as a strict `xfail` so a
future fix is noticed): **GAP-1** `"airstrikes"` (plural) missing from
`TIER_1_KEYWORDS` → a real geopolitical shock scores 1; **GAP-2** `"SEC approves spot
Bitcoin ETF"` misses (non-adjacent `approves`/`etf`); **GAP-3** an exchange hack scores
4 but infers Mixed/Mixed (no §8 hack→BTC↓/XAU↑ theme) — and may be suppressed by the
directional-edge gate. Severity LOW–MEDIUM (coverage misses, no false positives). Not
fixed here — reporting only.

## Failures summary

**Zero test failures.** All 438 pre-existing tests still pass (no assertion was
weakened to accommodate a new test). The only non-passing outcomes are the **3
intentional `xfail`s** documenting Findings C's gaps; they will convert to `xpass` when
the gaps are closed.

*End of Addendum 3.*

---

# Addendum 4 — Data-Honesty Audit (stale-as-live · per-source freshness · displayed==computed · reconnect · secrets)

> **Date:** 2026-07-01 · **Mode:** VERIFICATION ONLY — find & report, **no production
> code changed**. One NEW TEST FILE was added because the audit brief explicitly
> requested it (`tests/test_stance_display_equals_computed.py`); it asserts an
> invariant and changes no behaviour. Suite after: **531 passed, 3 xfailed** (was 526;
> +5 from the new file, 0 regressions).
> **Scope:** ATLAS's core promise — never present placeholder / mocked / stale / failed
> data as if it were live. Five checks, each verified against the ACTUAL source
> (backend rendering path + every dashboard component + the built bundle) with `file:line`
> cites. The ATLAS severity rule applies, with a **mitigation test**: an honest signal
> only counts if it lives on the surface the trader actually watches (the DASHBOARD) —
> a correct-but-unread `/api/health` does NOT mitigate a cockpit blind-spot. Confirmed
> here by direct read: the dashboard consumes **only** the WebSocket `AtlasState`; a grep
> of `dashboard/src` for `fetch(`/`api/health`/`feed_status`/`calendar_source`/`telegram`
> returns **zero** hits — nothing on the cockpit ever reads the health endpoint.

## Summary table

| # | Severity | Finding | Anchor |
|---|---|---|---|
| D4.1 | **HIGH** ✅ RESOLVED | The dashboard has a per-source freshness indicator for the **price feed only**. Calendar source (live/fallback), news-feed health, and **Telegram deliverability** are absent from `AtlasState` and never rendered — a green "LIVE" pill masks a fallback calendar / all-feeds-down / undeliverable Telegram | [api.py:585-619](src/outputs/api.py#L585-L619), [App.jsx:102-182](dashboard/src/App.jsx#L102-L182) |
| D4.2 | **MEDIUM** ✅ RESOLVED | The headline **stance banner** — plus news meter, both timelines, alert feed — never receives the `dimmed` staleness treatment the price panels do; on a stale/reconnecting socket the last stance renders full-colour with an animated pulse, indistinguishable from live | [App.jsx:44](dashboard/src/App.jsx#L44), [StanceBar.jsx:23-50](dashboard/src/components/StanceBar.jsx#L23-L50) |
| D4.3 | LOW ✅ RESOLVED | An **open-but-never-a-first-frame** socket reads `LIVE · updated —s ago` on the pill (the staleness ticker never starts); the main body stays honest via the `state===null` gate, so the two disagree | [useAtlasState.js:112-114](dashboard/src/hooks/useAtlasState.js#L112-L114), [ConnectionStatus.jsx:29-31](dashboard/src/components/ConnectionStatus.jsx#L29-L31) |
| D4.4 | INFO | The localhost dev-fallback WS URL `ws://127.0.0.1:8000/ws` is baked into the built bundle — a loopback address, benign; it is the ONLY endpoint-like string present | [config.js:4](dashboard/src/config.js#L4) |
| D4.5 | INFO | `STANCE_CFG[stance] || STANCE_CFG.CAUTIOUS` would silently render an unmapped stance as CAUTIOUS (displayed≠computed) — **not reachable today** and now standing-guarded by the new test | [StanceBar.jsx:15](dashboard/src/components/StanceBar.jsx#L15) |

**Check-by-check verdict:** ① stale-as-live — **PASS for prices, gap on the stance/derived panels (D4.2)**; ② per-source freshness — **FAIL on the cockpit (D4.1)**, PASS on `/api/health`; ③ displayed==computed — **PASS, no drift** (test added); ④ reconnect honesty — **PASS** (one LOW edge, D4.3); ⑤ secrets in bundle — **PASS, clean** (one INFO, D4.4).

---

## HIGH

### D4.1 — Only the price feed has a per-source freshness indicator on the cockpit

**What.** The audit asks that *each* data source (calendar, price feed, news feed,
Telegram delivery) carry its **own** explicit freshness/connection indicator, each
independently accurate. On the backend's operational endpoint this holds: `assemble_health`
ORs four **independent** truths — `btc_stale OR xau_stale OR calendar_fallback OR
any_feed_down` ([api.py:210-214](src/outputs/api.py#L210-L214)) — and exposes
`calendar_source` + per-feed `news_feeds` + per-symbol price staleness
([api.py:230-243](src/outputs/api.py#L230-L243)). **But the dashboard never reads it.**

The trader's surface is the WebSocket `AtlasState`. That dict
([brain.py:585-619](src/engine/brain.py#L585-L619), enriched at
[api.py:423-447](src/outputs/api.py#L423-L447)) carries **no** source-health field:
- **Calendar** — `get_calendar_source()` ("live"/"fallback") is called **only** inside
  `assemble_health` ([api.py:724](src/outputs/api.py#L724)); it is never attached to
  `AtlasState`. The cockpit renders events (SessionTimeline/EventTimeline) with no hint
  whether they came from the live feed or a stale fallback.
- **News feed** — `get_feed_status()` is likewise `/api/health`-only
  ([api.py:725](src/outputs/api.py#L725)). (This is Addendum-2 **A1**, re-confirmed and
  here generalised.)
- **Telegram delivery** — `check_telegram_config_loud()` result is cached on
  `app.state.telegram_ok` ([api.py:592](src/outputs/api.py#L592)) and surfaced **nowhere** —
  not in `AtlasState`, not even in `assemble_health`. Given invariant #8 (a malformed
  chat id makes every send a silent no-op), the trader has **zero** deliverability
  indicator for the primary alert channel.

The only source with a cockpit indicator is the **price feed** (per-asset `is_stale`
badge + desaturation, [AssetPanel.jsx:48-102](dashboard/src/components/AssetPanel.jsx#L48-L102)).
Everything else is represented by the single `ConnectionStatus` pill / MacroStrip
`CONNECTION` cell, which reflect **only** the dashboard↔backend WebSocket
([useAtlasState.js:73-105](dashboard/src/hooks/useAtlasState.js#L73-L105)). So the
WS-up state is **conflated with all-sources-healthy**: a green "LIVE" pill sits happily
above a fallback calendar, a fully-down news monitor, or an undeliverable Telegram.

**Independence still holds where it exists.** Price staleness *is* genuinely per-symbol
(a live BTC cannot mask a dead PAXG — prior-report confirmation 3), and a Binance WS
outage is *not* masked by the calendar (dead prices → asset panels desaturate + STALE
badge regardless of calendar). The failure is the **inverse**: calendar/news/Telegram
failures are masked by the WS still looking connected, because those three have no
cockpit channel at all.

**Scenario.** The faireconomy feed 500s for an hour → cache reverts to the (possibly
past) hardcoded fallback; `get_calendar_source()` returns "fallback"; `/api/health` says
`degraded`. The trader's cockpit shows the same event list, a green LIVE pill, no
fallback marker. Simultaneously the invalid chat id means the 06:00 brief + every Type B
warning silently no-op. The trader believes calendar + alerts are live and current.

**Why HIGH (CRITICAL-adjacent).** Exactly the ATLAS failure mode — a failed/stale source
presented on the primary surface as fine. Held below CRITICAL only because an honest
signal genuinely exists at `/api/health` + logs + the startup ERROR banner; but by the
mitigation test that signal is **not on the surface the trader watches**. Mirrors A1's
calibration and extends it to calendar + Telegram.

**Report-only recommendation.** Attach `calendar_source`, `news_feed_status`
(N-of-M down), and `telegram_deliverable` to `AtlasState` in `_build_current_state`
(additive, exactly like `day_schedule`), and render a compact per-source health row on
the cockpit (e.g. "CALENDAR: fallback · NEWS: 3/10 down · TELEGRAM: undeliverable") so
each source's freshness is visible where the trader looks. *(Do not apply — audit only.)*

---

## MEDIUM

### D4.2 — The stance banner (and the derived panels) don't desaturate when the feed is stale

**What.** `App.jsx` computes the staleness flag correctly —
`const dimmed = status !== "live" || isStale` ([App.jsx:44](dashboard/src/App.jsx#L44))
— but passes it **only** to the two `AssetPanel`s
([App.jsx:153,162](dashboard/src/App.jsx#L153-L162)). The components that get **no**
`dimmed`/stale input are: `StanceBar` ([App.jsx:135-142](dashboard/src/App.jsx#L135-L142)),
`NewsRiskMeter` ([App.jsx:165-169](dashboard/src/App.jsx#L165-L169)), `SessionTimeline`
([App.jsx:176](dashboard/src/App.jsx#L176)), `EventTimeline`
([App.jsx:179](dashboard/src/App.jsx#L179)), and `AlertFeed`
([App.jsx:182](dashboard/src/App.jsx#L182)). `StanceBar.jsx` takes no staleness prop at
all and always renders the stance at full saturation with a live-looking animated pulse
dot ([StanceBar.jsx:37-50](dashboard/src/components/StanceBar.jsx#L37-L50)).

So when the socket is `reconnecting`/`disconnected`, or connected-but-`isStale` (>65s no
data), the last `AtlasState` keeps rendering (App shows the full dashboard while
`state !== null`) and the **single most important readout — its own comment calls it
"the single most important readout" ([StanceBar.jsx:4](dashboard/src/components/StanceBar.jsx#L4))**
— looks exactly as it does when live. The honest signals that *do* fire are peripheral:
the `ConnectionStatus` pill (top header), the MacroStrip `CONNECTION` cell, and the two
desaturated price panels.

**Scenario.** London Core GREEN, last state AGGRESSIVE. The backend hangs (frozen rebuild
loop, C1) or the socket silently dies. After 65s the pill flips amber "STALE" and the
price panels desaturate — but the big green **AGGRESSIVE** banner with its pulsing dot is
unchanged. A trader glancing at the headline verdict reads it as current.

**Why MEDIUM (not CRITICAL).** A same-surface honest signal exists — the always-visible
pill is prominent (bold, coloured, pulsing) and the price numbers *do* desaturate, so the
state is not *unambiguously* presented as live. But the specific headline element and all
the derived panels don't carry the treatment, and CLAUDE.md invariant #4's "frozen price
never rendered as current" is honoured for *prices* yet not extended to the *stance
derived from them*. Not CRITICAL because it isn't a silent freeze (the pill flags it);
above LOW because it's the element the eye goes to first.

**Report-only recommendation.** Thread `dimmed` into `StanceBar` (and the news/timeline/
alert panels) — desaturate + optionally freeze the pulse animation — so the derived
verdict visibly matches the price panels' staleness treatment. *(Do not apply.)*

---

## LOW / INFO

- **D4.3 (LOW) — an open socket that never delivers a first frame reads "LIVE".** The
  staleness ticker early-returns while no message has ever landed:
  `if (lastMessageTimeRef.current == null) return;`
  ([useAtlasState.js:112-114](dashboard/src/hooks/useAtlasState.js#L112-L114)), so
  `secondsSinceUpdate` stays `null` → `isStale` stays `false`, while `onopen` has already
  set status `"live"` ([useAtlasState.js:73-77](dashboard/src/hooks/useAtlasState.js#L73-L77)).
  `ConnectionStatus` then shows `LIVE · updated —s ago`
  ([ConnectionStatus.jsx:29-31](dashboard/src/components/ConnectionStatus.jsx#L29-L31)).
  The main body is saved by the `state===null` gate — it shows "Connecting… waiting for
  the first state" ([App.jsx:114-131](dashboard/src/App.jsx#L114-L131)) — so the two
  **disagree** (pill LIVE, body Connecting). Near-unreachable in practice: the WS route
  sends the current state on connect *before* registering the client
  ([api.py:751-754](src/outputs/api.py#L751-L754)) and the server only serves after the
  first build, so a frame normally arrives immediately after open. Honest where it counts
  (the body), inconsistent on the pill. Report-only: treat `status==="live" &&
  secondsSinceUpdate==null` as "connecting", not "live".

- **D4.4 (INFO) — localhost dev-fallback WS URL in the bundle.** The built bundle
  (`dashboard/dist/assets/index-BYyZ9rUM.js`) contains `ws://127.0.0.1:8000/ws` — the
  `DEV_BACKEND_WS` fallback from [config.js:4](dashboard/src/config.js#L4). It is a
  **loopback** address (resolves only on the same machine) and the runtime `WS_URL`
  derives from `window.location` for real serving
  ([config.js:10-19](dashboard/src/config.js#L10-L19)), so this is not a meaningful
  internal-endpoint leak. Noted for completeness only. The only other sensitive-looking
  bundle strings are React's internal `__SECRET_INTERNALS_…` symbol (framework) and the
  UI label "BINANCE" — neither is a secret.

- **D4.5 (INFO) — the StanceBar fallback is a latent (now-guarded) display-drift vector.**
  `const cfg = STANCE_CFG[stance] || STANCE_CFG.CAUTIOUS`
  ([StanceBar.jsx:15](dashboard/src/components/StanceBar.jsx#L15)) means that if the brain
  ever emitted a stance string absent from `STANCE_CFG`, the UI would **silently** show
  CAUTIOUS — a displayed≠computed drift. Not reachable today: `decide_stance` returns
  exactly `{AGGRESSIVE, CAUTIOUS, STANDDOWN}` across all 7 rungs
  ([brain.py:316-386](src/engine/brain.py#L316-L386)), and `STANCE_CFG` has precisely
  those three keys ([theme.js:32-36](dashboard/src/theme.js#L32-L36)). The new test
  (below) fails loudly if a future brain stance loses its UI config.

---

## CONFIRMED SOUND (the properties the checks asked to confirm)

Each verified against source; cites representative.

1. **Stance DISPLAYED == stance COMPUTED — no drift (Check 3).** `state["stance"]` is set
   verbatim from `decide_stance` ([brain.py:614](src/engine/brain.py#L614)); the
   orchestrator's post-processing (`merge_breaking_alerts`, `merge_event_reactions`,
   `build_today_events`, `event_reaction`) writes **only** `active_alerts` /
   `day_schedule` / `today_events` / `event_reaction` and **never** touches `stance` or
   `standdown_active` ([api.py:421-447](src/outputs/api.py#L421-L447)). `holder.set`
   broadcasts the dict verbatim; `App.jsx` passes `state.stance` straight to `StanceBar`.
   `standdown_active` is derived solely from `stance == "STANDDOWN"`
   ([brain.py:574](src/engine/brain.py#L574)). **The new
   `tests/test_stance_display_equals_computed.py` proves this end-to-end:** for all three
   rungs, `_build_current_state["stance"]` equals `build_atlas_state["stance"]` on
   identical input, survives a JSON round-trip (the WS wire) unchanged, and the frontend
   `STANCE_CFG` covers every value `decide_stance` can return. **5/5 pass.**

2. **Prices are never rendered stale-as-live (Check 1, price half).** `AssetPanel`
   desaturates on `dimmed || is_stale` and badges the panel "STALE" from the snapshot's
   own per-symbol `is_stale` even when the connection is live
   ([AssetPanel.jsx:46-102](dashboard/src/components/AssetPanel.jsx#L46-L102)); the
   hand-rolled sparkline draws **nothing** when the series is absent/short ("keep the
   slot, draw nothing fabricated", [AssetPanel.jsx:4-8](dashboard/src/components/AssetPanel.jsx#L4-L8)).
   This honours CLAUDE.md invariant #4 for prices.

3. **No fabricated values in the macro strip (Check 1).** `MacroStrip` renders a real
   value or "—" for every cell; the mock's invented BTC-dominance / Fear&Greed / funding
   were replaced with real fields (CVD, session quality, news risk, connection)
   ([MacroStrip.jsx:6-40](dashboard/src/components/MacroStrip.jsx#L6-L40)). The shared
   formatters (`fmt`/`fmtMin`/`fmtSigned`) return "—" for any non-finite/absent number
   ([theme.js:52-83](dashboard/src/theme.js#L52-L83)), so DXY/US10Y (None this session)
   render "—", never a placeholder number. The news gauge is a **display mapping** of
   `news_risk_level`, not a fabricated score ([NewsRiskMeter.jsx:4-27](dashboard/src/components/NewsRiskMeter.jsx#L4-L27)).

4. **Reconnect + disconnected honesty (Check 4).** On close/error the hook schedules a
   capped-exponential-backoff reconnect and flips status to `disconnected` after
   `RECONNECT_MAX_ATTEMPTS` while continuing to retry at the cap
   ([useAtlasState.js:51-105](dashboard/src/hooks/useAtlasState.js#L51-L105)). The
   independent 1s ticker ages `secondsSinceUpdate` from `lastMessageTimeRef` (not socket
   events), so a **silently dead but still-"open"** socket flips `isStale` at >65s
   ([useAtlasState.js:110-132](dashboard/src/hooks/useAtlasState.js#L110-L132)).
   `ConnectionStatus` is always rendered and states connecting/LIVE/STALE/RECONNECTING/
   DISCONNECTED with directive copy ([ConnectionStatus.jsx:18-37](dashboard/src/components/ConnectionStatus.jsx#L18-L37)),
   and the null-state screen tells the user to start the backend
   ([App.jsx:114-131](dashboard/src/App.jsx#L114-L131)). Cleanup nulls `onclose` before
   the intentional close (StrictMode-safe, no zombie sockets / reconnect storm)
   ([useAtlasState.js:117-129](dashboard/src/hooks/useAtlasState.js#L117-L129)). The UI
   does **not** freeze on the last good frame without indicating it — the pill always
   signals the drop. (Residual: D4.2 — the frozen *numbers* outside the price panels
   aren't individually marked; D4.3 — the open-but-no-frame pill edge.)

5. **No secrets / API keys / meaningful endpoints in the frontend bundle (Check 5).** A
   grep of the built bundle + all of `dashboard/src` for `TELEGRAM`/`DISCORD`/`webhook`/
   `FRED`/bot-token patterns/`api_key`/`secret` finds **no** real credential — only React
   internals, the "BINANCE" UI label, and the loopback dev WS (D4.4). The frontend uses
   **no** `import.meta.env` / `process.env` / `VITE_*` var (zero hits), so there is no
   build-time secret-injection path; there is **no** `dashboard/.env`; `.env` is
   git-ignored ([.gitignore:2](.gitignore#L2)) and **not tracked** by git. The backend
   never puts a token/URL on the wire — `AtlasState` and `assemble_health` carry only
   prices, a calendar source label, feed up/down status, and counts
   ([api.py:230-243](src/outputs/api.py#L230-L243)). Clean.

6. **`/api/health` sources are independently accurate (Check 2, backend half).**
   `assemble_health` combines the four source truths with independent ORs and reports each
   separately ([api.py:210-243](src/outputs/api.py#L210-L243)); the route reads a **live**
   collector snapshot rather than the up-to-30s-old held state (the D3 fix,
   [api.py:707-720](src/outputs/api.py#L707-L720)). The independence the check demands
   exists here — the gap (D4.1) is that this endpoint is never surfaced to the cockpit.

---

## Test added (explicitly requested by the brief)

`tests/test_stance_display_equals_computed.py` (5 tests, all passing):
- **(A) pipeline fidelity** — parametrised over STANDDOWN / CAUTIOUS / AGGRESSIVE, asserts
  `_build_current_state["stance"] == build_atlas_state["stance"]` on identical
  (`now`, snapshots), that a JSON round-trip (the WS payload) preserves stance +
  `stance_reason`, and that `standdown_active` stays consistent.
- **(B) render coverage** — pins `decide_stance`'s complete return set to
  `{AGGRESSIVE, CAUTIOUS, STANDDOWN}` and asserts the frontend `STANCE_CFG` (parsed
  straight from `theme.js`) covers every one — so a future brain stance the UI can't
  render (silent CAUTIOUS fallback, D4.5) fails CI loudly.

Offline + deterministic (FakeCollector, pinned `_now_dhaka`, monkeypatched
`get_next_tier1_event`). Suite: **526 → 531 passed, 3 xfailed, 0 regressions.**

## Bottom line

- **Stale-as-live:** airtight for **prices** (per-asset badge + desaturation + no
  fabricated spark); the gap is the **stance banner and derived panels** not carrying the
  same treatment (D4.2, MEDIUM) — flagged by the peripheral pill, so not a silent freeze.
- **Per-source freshness:** **independent and correct on `/api/health`**, but on the
  **cockpit only the price feed has an indicator** — calendar/news/Telegram health are
  invisible where the trader looks, and the one pill conflates WS-up with all-healthy
  (D4.1, HIGH). This is the sharpest residual.
- **Displayed == computed:** **no drift**, proven by construction and the new test; the
  one latent vector (STANCE_CFG fallback) is now guarded.
- **Reconnect:** **honest** — backoff, visible disconnected/stale states, silent-dead
  socket caught by the independent ticker; one benign edge (D4.3).
- **Secrets:** **clean** — nothing sensitive in the bundle, no env-injection path, `.env`
  ignored/untracked.

*End of Addendum 4 — findings only; one test file added as explicitly requested, no
production code modified.*

---

# Addendum 5 — Full-Day Lifecycle Trace (06:00 → intraday → ad hoc → rollover)

> **Added:** 2026-07-01 · **Mode:** VERIFICATION ONLY — find & report, no code changed.
> **Scope:** Trace, end-to-end, what happens across ONE full trading day: the 06:00
> brief, continuous intraday updates, an ad-hoc breaking-news event, and the midnight
> rollover into the next 06:00 cycle. For each step: the exact function/file
> responsible, what can go wrong, and whether a failure there is **visible**
> (logged/alerted/shown) or **silent**. The ATLAS severity rule applies — a step that
> can present *stale / missing / failed data as if it were live* is CRITICAL. Every
> claim carries a `file:line` cite; several confirm or re-frame findings already in the
> main report (C1, H1, H2, A1, A4–A7) rather than re-number them — new lifecycle-specific
> findings are tagged **LC1–LC5**.

## Mental-model corrections up front (they change how the four steps read)

Three facts about the architecture must be stated first, because the task's framing
("event firing triggers a recheck", "dashboard reflects the new brief", "if the stance
changes, is there a notification") assumes couplings the code does **not** implement:

1. **There is exactly ONE writer of the stance, and it is time-driven, not
   event-driven.** `_rebuild_loop` ([api.py:451-474](src/outputs/api.py#L451-L474))
   rebuilds the entire AtlasState every `STATE_REBUILD_SECONDS` (30s) and is the only
   code that calls `holder.set` + `broadcast`. **Nothing** — not a calendar event
   crossing a threshold, not a breaking headline, not a session-window change — triggers
   an out-of-cycle recompute. Every "recheck" in the task is really "the next 30s tick
   re-reads `get_next_tier1_event(now)` / the clock and re-derives." (LC2.)

2. **Push notifications and the stance are decoupled.** Exactly three things are ever
   pushed to Telegram/Discord: Type A morning brief (06:00 cron), Type B pre-event
   warning (Tier-1 ≤45 min), Type C breaking news (score ≥4). **A change in `stance`
   itself is never pushed** ([api.py:451-474](src/outputs/api.py#L451-L474) has no
   stance-diff/notify path). (LC1 — this is the direct answer to the task's step-3
   question.)

3. **The 06:00 brief is built on a SEPARATE path from the dashboard** and never touches
   the shared `holder`. `generate_and_send_brief` calls `build_atlas_state` directly
   ([telegram.py:546](src/outputs/telegram.py#L546)); it does not go through
   `_build_current_state`. So "the dashboard reflects the new brief" is not literally
   implemented — the two agree only because they read the same collectors seconds apart.
   (LC4.)

---

## STEP 1 — 06:00 Dhaka: scheduler → brain → Telegram brief → (dashboard)

**Trace (in order):**

| # | What | Function / file | Notes |
|---|---|---|---|
| 1 | Cron fires at 06:00 Dhaka | APScheduler `CronTrigger(hour=6, minute=0, tz=Asia/Dhaka)` in `schedule_morning_brief` ([telegram.py:652-662](src/outputs/telegram.py#L652-L662)) | `MORNING_BRIEF_HOUR/MINUTE` are the sole source ([settings.py:120-121](config/settings.py#L120-L121)); fire time is tz-correct regardless of host clock. |
| 2 | Gather current state | `generate_and_send_brief(collector)` ([telegram.py:534-558](src/outputs/telegram.py#L534-L558)) → `collector.snapshot(BTC/XAU)` + `build_atlas_state(now, …)` ([telegram.py:543-546](src/outputs/telegram.py#L543-L546)) + `get_day_schedule(now)` + `get_events_for_day(now)` | Reads the **live** collectors + the calendar cache. Snapshots may be stale-flagged; the build proceeds anyway (graceful degradation). |
| 3 | Synthesize stance | `build_atlas_state` → `decide_stance` ([brain.py:293-386](src/engine/brain.py#L293-L386)) | Same 7-rule ladder audited SOUND in the main report. |
| 4 | Format brief | `format_morning_brief` ([telegram.py:410-471](src/outputs/telegram.py#L410-L471)) | Stale snapshots get a "· data stale" bias line ([telegram.py:383-384](src/outputs/telegram.py#L383-L384)); opening bias captioned "06:00 — will evolve". |
| 5 | Send | `send_telegram_message` ([telegram.py:482-521](src/outputs/telegram.py#L482-L521)) + `send_discord_message` mirror ([telegram.py:552](src/outputs/telegram.py#L552)) | Both **never raise**; missing creds → no-op False. |
| 6 | Record | `record_alert({type:MORNING_BRIEF, delivered, channels})` ([telegram.py:553-557](src/outputs/telegram.py#L553-L557)) | JSONL, Dhaka-stamped, never raises. |

**"Dashboard reflects the new brief"** — **it does not, directly (LC4).** The brief is a
Telegram/Discord message. The dashboard shows the rebuild-loop's held state, which at
~06:00 is re-derived within 30s from the same inputs, so the *stance* the trader sees on
the cockpit will match the brief's stance by construction — but there is no coupling and
no "brief posted" marker on the dashboard.

**What can go wrong / visibility:**

- **Both channels fail at 06:00** (network blip, invalid `TELEGRAM_CHAT_ID` per invariant
  #8 + Discord down). → brief lost for the day; **no retry/queue**. Visibility: WARNING
  per failed send + `delivered:false` in the JSONL only. **Silent to the trader** — the
  failure surface IS the down channel. *(Already A4 — HIGH. Re-confirmed on the 06:00
  path.)*
- **Job body raises before the never-raising senders** — e.g. `collector.snapshot`
  KeyError, or `build_atlas_state` throwing on a malformed live-calendar row. APScheduler
  logs the job exception at ERROR but there is **no user-facing surface** and no catch-up;
  the brief is silently skipped. *(New sub-note, folds under A4; LOW-MEDIUM — requires a
  build-time throw, uncommon.)*
- **Host asleep / down across 06:00 > 1h** → `misfire_grace_time=3600`
  ([telegram.py:661](src/outputs/telegram.py#L661)) is exceeded → the day's brief is
  silently skipped, no catch-up. *(Already A5 — LOW.)*
- **Invalid Telegram chat id** (invariant #8) → the Telegram leg silently no-ops forever;
  only the Discord mirror lands. **Partly mitigated:** `check_telegram_config_loud` prints
  a LOUD startup ERROR banner ([telegram.py:147-164](src/outputs/telegram.py#L147-L164))
  and `record_alert` logs `telegram:false` — so this one is *visible at startup + in the
  log*, invisible in the moment. (Whether the id is actually invalid is undeterminable
  from source — `.env` is git-ignored; CLAUDE.md #8 says open, auto-memory says resolved.)

**Verdict for Step 1:** logic sound; the residual risk is **delivery**, which is
silent-in-the-moment but has honest log/JSONL/startup-banner trails (A4/A5).

---

## STEP 2 — Intraday: WS stream → collector → session transitions → 30s recompute → dashboard

**Trace (continuous):**

| # | What | Function / file | Notes |
|---|---|---|---|
| 1 | Prices stream | `PriceCollector._consume` combined WS aggTrade+kline ([prices.py:497-517](src/collectors/prices.py#L497-L517)); `_on_trade`/`_on_kline` ([prices.py:546-561](src/collectors/prices.py#L546-L561)) | Any handled frame stamps `last_message_time` ([prices.py:542](src/collectors/prices.py#L542)) → liveness clock. |
| 2 | Freshness | `snapshot` sets `is_stale` when gap > `STALE_SECONDS (45)` ([prices.py:577-579](src/collectors/prices.py#L577-L579)) | Per-asset (a live BTC can't mask a dead PAXG) — audited SOUND (main report confirmation #3). |
| 3 | Session clock transition | `get_session_state` → `_find_window(minute_of_day)` ([session.py:155-236](src/engine/session.py#L155-L236)) | **Not** an event — recomputed each 30s tick from wall-clock. Asia→London→NY→off-hours is just which band `now` lands in. |
| 4 | Calendar event "firing" | `get_next_tier1_event(now)` ([calendar.py:467-491](src/collectors/calendar.py#L467-L491)) re-read each tick | As a Tier-1's `minutes` decays past 90 / 45 / 30, the next 30s rebuild moves the stance CAUTIOUS→(session RED)STANDDOWN→STANDDOWN. Up to 30s lag by design (LC2). |
| 5 | Calendar refresh | `refresh_calendar` on a 30-min interval job ([calendar.py:407-442](src/collectors/calendar.py#L407-L442)) | Sanity-gated live/fallback; `get_calendar_source()` reports honestly. |
| 6 | Recompute + push to dashboard | `_rebuild_loop` → `_build_current_state` → `holder.set` → `manager.broadcast` ([api.py:462-467](src/outputs/api.py#L462-L467)) | Single-writer; one bad cycle is logged and skipped ([api.py:473-474](src/outputs/api.py#L473-L474)). |
| 7 | Dashboard render | `useAtlasState` WS message → setState + 1s staleness ticker (`isStale` at >65s) ([useAtlasState.js:79-132](dashboard/src/hooks/useAtlasState.js#L79-L132)) | A silently-dead-but-open socket flips `isStale` independently — the load-bearing UI honesty invariant. |

**What can go wrong / visibility:**

- **Rebuild loop wedges** (every cycle throws in `_build_current_state`) → the last good
  AtlasState is served **indefinitely** by `/api/state` (gates on `None` only) and
  `/api/health` still reads "ok" off live snapshots. A session/news transition that
  *should* have moved the stance is never reflected to HTTP consumers. **The dashboard WS
  path is partly protected** (broadcasts stop → the 1s ticker flips `isStale` at >65s),
  but `/api/state` + `/api/health` are not. **CRITICAL** — stale stance as live. *(Already
  C1; this is precisely the intraday failure mode.)*
- **WS-down-but-REST-up** — each reconnect re-seed bumps `last_message_time`, so `is_stale`
  can stay False through early backoff and only flips true after backoff exceeds 45s.
  Visible on the dashboard eventually; MEDIUM. *(Already A3.)*
- **Session-quality bands don't track London/NY DST** — GREEN windows drift ~1h vs the
  real sessions for ~half the year ([settings.py:38-49](config/settings.py#L38-L49)).
  MEDIUM, calibration not freshness. *(Already A2.)*
- **Stance changes intraday with no push (LC1).** When step-4/step-3 above move the stance
  — e.g. entering NY Close 23:00 → session RED → rule 2 **STANDDOWN**, or an ATR spike →
  rule 4 CAUTIOUS, or a feed going stale → rule 5 CAUTIOUS — **no Telegram/Discord message
  is sent.** The transition is logged server-side WARNING
  (`build_atlas_state` ([brain.py:578-580](src/engine/brain.py#L578-L580))) and shown on
  the dashboard, but a trader not watching the cockpit is never told. Only the *news-driven*
  standdown is independently pushed (Type B, and only for Tier-1 ≤45 min). **HIGH** (see
  LC1 below).

**Verdict for Step 2:** near-real-time update works via the 30s heartbeat and the
dashboard's own staleness ticker is honest; the two sharp risks are the **wedged-loop
stale-serve (C1, CRITICAL)** and **silent intraday stance transitions (LC1, HIGH)**.

---

## STEP 3 — Ad hoc: RSS breaking news → (recheck?) → notification vs dashboard-only

**Trace:**

| # | What | Function / file | Notes |
|---|---|---|---|
| 1 | Poll feeds every 120s | `_news_monitor_loop` → `poll_once(first_pass=False)` ([api.py:485-488](src/outputs/api.py#L485-L488), [news.py:202-274](src/collectors/news.py#L202-L274)) | Silent-seeded once at startup; dedup + age-guard + score gate. |
| 2 | Score + gate | `score_headline` / `infer_news_direction`; gate `score ≥ 4 AND has_edge` ([news.py:267-268](src/collectors/news.py#L267-L268)) | Sub-4 or all-Mixed → seeded, not alerted. |
| 3 | Dispatch | `dispatch_breaking_alert` → Telegram + Discord ([news.py:280-315](src/collectors/news.py#L280-L315)); `item["dispatched"] = (tg OR dc)` ([news.py:271](src/collectors/news.py#L271)) | Both senders never raise. |
| 4 | Surface on dashboard | `get_recent_alerts` (only `dispatched=True`) ([news.py:387-400](src/collectors/news.py#L387-L400)) → `merge_breaking_alerts` in the next 30s rebuild ([api.py:420-421](src/outputs/api.py#L420-L421)) | Appended to `active_alerts` (5→DANGER else WARNING). |
| 5 | Stance recheck? | `decide_stance` has **no** breaking-news parameter | **The breaking event never changes `stance` or `standdown_active`.** |

**Direct answer to the task's question ("does an out-of-cycle stance recheck happen; if
the stance changes, is there a notification, or does the user only find out via the
dashboard? Confirm this matches expectations"):**

- **There is no out-of-cycle stance recheck.** The breaking item is *appended* to the
  alert feed on the next 30s tick; `decide_stance` never sees it
  ([brain.py:293-386](src/engine/brain.py#L293-L386); the merge is append-only at
  [api.py:420-421](src/outputs/api.py#L420-L421)). So **the stance does not change in
  response to breaking news at all** — a score-5 "exchange hacked" DANGER can sit beside a
  top-line **AGGRESSIVE** with `standdown_active:false`. *(Already H1 — HIGH.)*
- **The notification that DOES fire is for the news item itself** (Type C to Telegram +
  Discord), not for any stance change. Since the stance doesn't move, there is no
  "stance changed" notification to fire — and even for stance changes from *other* causes,
  none exists (LC1).
- **Does this match expectations? Partially — and the mismatch is a real finding.** The
  Type C push means the trader *is* actively told about the breaking event (good). But the
  system's single top-line verdict — the thing the whole product exists to produce — does
  **not** react, and no stance-level notification exists. A trader keying on
  `stance`/`standdown_active` (or glancing only at the stance banner) is not warned to
  stand down. This is the H1 gap, and it is the opposite of "conservative by default."

**What can go wrong / visibility (new — LC3):**

- **Detected-but-undelivered breaking news is invisible on the dashboard too.** Because
  `item["dispatched"]` is set from the **actual** send result ([news.py:271](src/collectors/news.py#L271))
  and `get_recent_alerts` returns **only** `dispatched=True` items
  ([news.py:396-399](src/collectors/news.py#L396-L399)), a score-≥4 event that was
  correctly detected but failed to deliver on **both** channels is pushed nowhere AND
  never appears in the dashboard's alert feed — only a WARNING log
  ([news.py:310-314](src/collectors/news.py#L310-L314)) + a `delivered:false` JSONL row
  record it. **Given invariant #8** (if `TELEGRAM_CHAT_ID` is invalid, Telegram is a
  *permanent* no-op), the breaking-news cockpit feed rides **entirely on Discord being
  up**: if Discord is also missing/down, every breaking alert is detected and then
  vanishes from every trader-facing surface. This is the ATLAS failure mode (a detected
  critical event presented as "nothing to see"); held to **HIGH** only because an honest
  signal genuinely exists in logs + JSONL — same bar as A1.
- **All feeds down → "couldn't check" renders as "all quiet"** on the cockpit — the
  AtlasState carries no feed-health field. *(Already A1 — HIGH.)*

**Verdict for Step 3:** breaking news is pushed (Type C) but **never re-derives the
stance (H1)**, there is **no stance-change notification of any kind (LC1)**, and a
**delivery failure erases the event from the dashboard as well (LC3)**.

---

## STEP 4 — End of day / rollover into the next 06:00

**Trace / what resets vs carries:**

| State | Mechanism | Rollover behaviour |
|---|---|---|
| **Stance** | Recomputed from scratch every 30s ([api.py:465](src/outputs/api.py#L465)) | **No carry-over** — stateless. Confirmed SOUND (Addendum 2). |
| **Today's events / next Tier-1** | `get_events_for_day(now)` filters by Dhaka date ([calendar.py:455-464](src/collectors/calendar.py#L455-L464)); `get_next_tier1_event` filters `> now` ([calendar.py:481-485](src/collectors/calendar.py#L481-L485)) | Auto-rolls at 00:00 Dhaka — the new day's events surface with no explicit reset. |
| **CVD session anchor** | `current_window_open` ([session.py:254-268](src/engine/session.py#L254-L268)) re-anchors at each §7 window incl. the 00:00 Dead Zone | Re-anchors cleanly at midnight; kline-derived so gap-proof. |
| **News recent-store** | TTL-pruned each poll (`NEWS_DEDUP_TTL_MINUTES`) ([news.py:188-191](src/collectors/news.py#L188-L191)) | Ages out on time, not on date — fine. In-memory: a restart can re-alert the last few items once (documented caveat). |
| **06:00 cron** | `CronTrigger` fires per Dhaka day ([telegram.py:654-655](src/outputs/telegram.py#L654-L655)) | Fires on the correct Dhaka day across the UTC+6 midnight — confirmed SOUND (Addendum 2). |
| **`sent_pre_event_ids`** | Set on `app.state`, add-only ([api.py:568](src/outputs/api.py#L568), [telegram.py:624](src/outputs/telegram.py#L624)) | **Never pruned or rolled** (LC5). |

**What can go wrong / visibility:**

- **`sent_pre_event_ids` grows unbounded over the process lifetime (LC5).** It is only
  ever added to and is never cleared at the day boundary. Correctness for the *next* day is
  fine — event_ids are date-unique (`CPI_2026_07_15`), so tomorrow's Tier-1 gets a fresh id
  and does warn — but over a multi-week run the set accumulates every warned id (a slow,
  tiny, bounded memory growth). **LOW / housekeeping.** Its sibling failure — a **restart**
  clearing the set → an in-window Tier-1 re-warned — is already **A6 (LOW).**
- **Calendar horizon exhaustion at rollover.** If the run continues past the hardcoded
  list's last event (2026-12-23) and the live feed is also thin/down, `get_next_tier1_event
  → (None, None)` → news LOW → the next day can go AGGRESSIVE into an unlisted Tier-1 with
  no health signal. **CRITICAL.** *(Already C2/C3 — surfaces specifically at the
  day-to-day rollover as the calendar is consumed.)*

**Verdict for Step 4:** rollover is **stateless-by-construction and sound** for the
stance, events, CVD, and the 06:00 cron; the only carried state is `sent_pre_event_ids`
(LC5, LOW) and the in-memory news store (A6, LOW). The real rollover risk is not a reset
bug but the **calendar horizon running out (C2/C3, CRITICAL)** as the days advance.

---

## New lifecycle findings (LC-series)

| # | Severity | Finding | Anchor |
|---|---|---|---|
| LC1 | **HIGH** ✅ RESOLVED | A **stance change is never pushed** to any channel — only Type A/B/C events are. A CAUTIOUS→STANDDOWN transition from session-RED (rule 2), ATR spike (rule 4), or stale data (rule 5) fires no Telegram/Discord alert; the trader learns of it only by watching the dashboard (or in the server WARNING log). Only the *news-driven* standdown is independently pushed (Type B, Tier-1 ≤45 min). | [api.py:451-474](src/outputs/api.py#L451-L474), [brain.py:578-580](src/engine/brain.py#L578-L580) |
| LC2 | MEDIUM | **No event-driven recheck exists** — the stance is recomputed *only* on the fixed 30s heartbeat. A Tier-1 crossing 30/45/90 min, or a session-window flip, is reflected up to `STATE_REBUILD_SECONDS` late; if the heartbeat is wedged (C1) it is never reflected. Mostly a mental-model correction; the wedge case is C1. | [api.py:462-464](src/outputs/api.py#L462-L464) |
| LC3 | **HIGH** ✅ RESOLVED | **Detected-but-undelivered breaking news is invisible on the dashboard too.** `dispatched` is set from the real send result and `get_recent_alerts` shows only `dispatched=True`, so a score-≥4 event that fails both channels is neither pushed nor shown — only logged/JSONL'd. With Telegram a permanent no-op under invariant #8, the cockpit breaking feed depends entirely on Discord. | [news.py:271](src/collectors/news.py#L271), [news.py:396-399](src/collectors/news.py#L396-L399), [api.py:420-421](src/outputs/api.py#L420-L421) |
| LC4 | LOW | **The 06:00 brief is a separate build from the dashboard** — `generate_and_send_brief` calls `build_atlas_state` directly and never touches `holder`, so it omits the api-side merges (breaking/surprise/enrichment) and "the dashboard reflects the brief" is coupling that doesn't exist. They agree only by reading the same collectors seconds apart. | [telegram.py:534-558](src/outputs/telegram.py#L534-L558) |
| LC5 | LOW ✅ RESOLVED | **`sent_pre_event_ids` is never pruned or rolled** — add-only for the process lifetime. Correct for next-day warnings (date-unique ids) but a slow unbounded set; sibling to A6 (restart re-warns). | [api.py:568](src/outputs/api.py#L568), [telegram.py:624](src/outputs/telegram.py#L624) |

## Silent-failure summary (the task's core question, per step)

| Step | Failure | Visible or silent? | Severity |
|---|---|---|---|
| 1 · 06:00 brief | both channels fail / job body throws | **silent to trader** (WARNING + JSONL + startup banner only) | HIGH (A4) |
| 2 · intraday | rebuild loop wedges → stale stance served as live on `/api/state` + `/api/health` | **silent** on HTTP; dashboard WS partly protected by the 1s ticker | **CRITICAL** (C1) |
| 2 · intraday | stance transition (session-RED / ATR / stale) | **no push**; dashboard + server log only | HIGH (LC1) |
| 3 · breaking news | event never re-derives the stance | **silent** (AGGRESSIVE beside a DANGER alert) | HIGH (H1) |
| 3 · breaking news | detected event fails both channels → gone from dashboard too | **silent** on cockpit (log + JSONL only) | HIGH (LC3) |
| 3 · breaking news | all feeds down → "couldn't check" == "all quiet" | **silent** on cockpit (health/log only) | HIGH (A1) |
| 4 · rollover | stance / events / CVD / cron | **sound — stateless recompute**, no silent reset bug | — |
| 4 · rollover | calendar horizon exhausted → AGGRESSIVE into an unlisted Tier-1 | **silent** (source reads "fallback"/"ok") | **CRITICAL** (C2/C3) |

## Bottom line for the day-cycle

The happy path runs correctly end-to-end: the 06:00 brief assembles and sends, the 30s
heartbeat keeps the dashboard near-real-time with an honest client-side staleness ticker,
breaking news is actively pushed (Type C), and the midnight rollover needs no reset
because the stance is recomputed statelessly every cycle. The **exposures are the seams
between these steps**, and they line up with the main report:

- **The single top-line stance is inert to real-time events (H1) and never itself
  notified (LC1)** — so between the scheduled 06:00 brief and the ≤45-min Type B warning,
  a trader not watching the cockpit is told nothing when the desk should stand down.
- **Two CRITICAL stale-as-live seams frame the day:** a wedged rebuild loop mid-session
  (C1) and calendar-horizon exhaustion at the day boundary (C2/C3) — both present old /
  absent data as current while `/api/health` reads "ok".
- **Delivery is the quiet single point of failure:** the 06:00 brief (A4) and every
  breaking alert (LC3) fail silently-in-the-moment, and under invariant #8 the whole
  Telegram channel is a permanent no-op — leaving Discord as the sole trader-facing push,
  and the dashboard as the sole place a stance change ever appears.

*End of Addendum 5 — findings only; no code was modified.*

---

# Addendum 6 — Dependency Resilience, Telegram Delivery Blocker, News-State Honesty, Kill-Switch & Shutdown-Stance

> **Added:** 2026-07-01 · **Mode:** VERIFICATION ONLY — find & report, no code changed
> (per the AUDIT PROTOCOL in CLAUDE.md). Every claim carries `file:line` cites,
> re-confirmed by direct code reads; the Telegram-cred status was additionally proven
> by running the *pure* validator (no message was sent). The ATLAS severity rule
> applies: any path presenting *stale / missing / failed data as if it were live* is
> CRITICAL.
>
> **Scope — the five questions posed:** (1) enumerate every external dependency and
> confirm each has a timeout, a retry policy, and a defined retries-exhausted behavior,
> incl. what the STANCE does (must degrade toward caution, never stay silently
> optimistic); (2) the `TELEGRAM_CHAT_ID` blocker — status end-to-end; (3) is
> "no news right now" distinguishable from "news monitor failed to check" everywhere;
> (4) does a kill-switch / manual STANDDOWN override exist; (5) does graceful
> shutdown/restart leave a frozen "last known" stance with no indication the service
> is down.

## Summary table

| # | Severity | Finding | Anchor |
|---|---|---|---|
| AD6-1 | **RESOLVED** | `TELEGRAM_CHAT_ID` is now a valid 10-digit id on disk; validator passes; startup check already wired. **Invariant #8 is STALE** (still documents the 75-char broken id) | [.env:7](.env#L7), [api.py:592](src/outputs/api.py#L592) |
| AD6-2 | **HIGH** ✅ RESOLVED *(task-framed CRITICAL)* | "News monitor failed to check" vs "no news" is **indistinguishable on the dashboard** — same as A1; distinguishable only in logs + `/api/health` | [api.py:421-446](src/outputs/api.py#L421-L446), [AlertFeed.jsx:24](dashboard/src/components/AlertFeed.jsx#L24) |
| AD6-3 | **HIGH** | Calendar is the ONE dependency whose exhausted state can make the stance MORE optimistic (LOW news → AGGRESSIVE), not more cautious — restates C2/C3 as a resilience defect | [calendar.py:427-434](src/collectors/calendar.py#L427-L434), [brain.py:317](src/engine/brain.py#L317) |
| AD6-4 | **MEDIUM** ✅ RESOLVED | **No kill-switch / manual STANDDOWN override exists** anywhere — the trader cannot force STANDDOWN independent of the brain | [brain.py:574](src/engine/brain.py#L574), no control route in [api.py:664-763](src/outputs/api.py#L664-L763) |
| AD6-5 | **MEDIUM** ✅ RESOLVED | On shutdown/stall the **StanceBar banner is NOT desaturated/badged** — only the price + bias panels dim; the headline verdict renders full-saturation at its last value | [App.jsx:44](dashboard/src/App.jsx#L44), [App.jsx:135-142](dashboard/src/App.jsx#L135-L142) |
| AD6-6 | LOW | Telegram/Discord/calendar/RSS have **no per-call retry** (single attempt); brief loss (A4) and breaking-send loss are silent-in-the-moment | [telegram.py:507-521](src/outputs/telegram.py#L507-L521) |
| AD6-7 | LOW ✅ RESOLVED | `app.state.telegram_ok` is computed at startup but **never surfaced on `/api/health`** — a future cred regression would show only in a startup log line | [api.py:592](src/outputs/api.py#L592), [api.py:230-243](src/outputs/api.py#L230-L243) |
| AD6-8 | INFO | `.env` on disk still carries `.env.example`'s template header ("Copy this file to .env / commit this template only") — cosmetic, mildly misleading | [.env:1-3](.env#L1-L3) |

---

## Item 1 — External-dependency resilience matrix

Every runtime external dependency, its timeout, its retry policy, its behavior when
retries are exhausted, and **what the stance does** in that exhausted state. All
timeout constants are centralized in `config/settings.py` (§11 honored).

| Dependency | Timeout | Retry policy | Retries-exhausted behavior | Stance on exhaustion |
|---|---|---|---|---|
| **Binance WS** (`aggTrade` + `kline_5m`) | `ping_interval=20 / ping_timeout=20` ([prices.py:507](src/collectors/prices.py#L507)); websockets default ~10s open-timeout | **Infinite** reconnect, exp backoff `retry_delay(base=1.0, cap=60.0)` ([prices.py:380](src/collectors/prices.py#L380)), **re-seed before each resume** ([prices.py:369](src/collectors/prices.py#L369)) | Never gives up; while down, `is_stale` flips True after `STALE_SECONDS=45` ([prices.py:577-579](src/collectors/prices.py#L577-L579)) | ✅ **Caution.** `any_stale` (rule 5) blocks AGGRESSIVE ([brain.py:293-386](src/engine/brain.py#L293-L386)). Caveat A3 (re-seed briefly resets the clock) / M3 (thin-but-fresh seed). |
| **Binance REST** (kline seed) | `BINANCE_REST_TIMEOUT=10` per host ([prices.py:413](src/collectors/prices.py#L413), [prices.py:436](src/collectors/prices.py#L436)) | Two hosts in order ([settings.py:151-157](config/settings.py#L151-L157)); reconnect re-seed each cycle **plus** `_seed_repair_loop` every `SEED_REPAIR_INTERVAL=60s` ([prices.py:388-424](src/collectors/prices.py#L388-L424)) — effectively infinite | Symbol stays cold → snapshot `is_stale=True`, zeroed fields ([prices.py:587-600](src/collectors/prices.py#L587-L600)) | ✅ **Caution.** Cold → NEUTRAL (strength 0 < 60) + stale blocks AGGRESSIVE. Caveat M3. |
| **Forex Factory** (faireconomy weekly JSON) | `CALENDAR_FETCH_TIMEOUT=10` ([calendar.py:380](src/collectors/calendar.py#L380)) | **No per-call retry** (single GET); refreshed every `CALENDAR_REFRESH_MINUTES=30` ([settings.py:178](config/settings.py#L178)); `[]`-on-any-failure ([calendar.py:386-390](src/collectors/calendar.py#L386-L390)) | Sanity gate `< 3` live events → cache reverts to hardcoded fallback, `source="fallback"` ([calendar.py:427-434](src/collectors/calendar.py#L427-L434)); `/api/health` → degraded | ⚠️ **Caution ONLY within the hardcoded horizon.** After 2026-12-23 exhaustion (C2) or a coverage-blind merge drop (C3), `get_next_tier1_event → (None,None)` → news LOW → **AGGRESSIVE** into an unlisted Tier-1. **This is the one dependency that can go MORE optimistic on failure — see AD6-3.** |
| **RSS ×10** (CNBC, ForexLive/investinglive, CoinDesk, +7) | `NEWS_FETCH_TIMEOUT=10` per feed ([news.py:148](src/collectors/news.py#L148)) | **No per-call retry** (single GET/feed/poll); polled every `NEWS_POLL_SECONDS=120`; `[]`-on-failure + `_feed_status[name]="down"` ([news.py:153-163](src/collectors/news.py#L153-L163)); `gather(..., return_exceptions=True)` isolates one dead feed | Monitor polls forever; no alerts dispatched; each down feed logged WARNING + `get_feed_status()` → "down" ([news.py:403-410](src/collectors/news.py#L403-L410)) | ➖ **No stance effect at all** — RSS never feeds `decide_stance` (H1). So a total RSS outage neither cautions nor over-optimizes the stance; the risk is **unmonitored breaking news + dashboard blindness** (AD6-2 / A1). |
| **Telegram Bot API** | `TELEGRAM_TIMEOUT=15` ([telegram.py:510](src/outputs/telegram.py#L510)) | **None** — single POST, never raises → False on any error/missing cred ([telegram.py:507-521](src/outputs/telegram.py#L507-L521)) | Logged WARNING + `delivered:false` in `data/alerts_log.jsonl`; **no retry/queue** (A4) | ➖ Output channel — no stance effect. Silent-no-op risk is invariant #8 (now AD6-1, resolved). |
| **Discord webhook** | `DISCORD_TIMEOUT=10` ([discord.py:109](src/outputs/discord.py#L109)) | **None** — single POST, never raises → False ([discord.py:106-120](src/outputs/discord.py#L106-L120)) | Logged WARNING; no retry | ➖ Mirror channel — no stance effect. |
| **DXY (Yahoo) / US10Y (FRED)** — optional | n/a | **Not wired** — `_build_current_state` passes `dxy=None, us10y=None` ([api.py:419](src/outputs/api.py#L419)) | Rendered honestly as "—" on the dashboard (MacroStrip) | ➖ Optional enrichment; absence is correct, not a failure. |

**Verdict for Item 1.** Every wired dependency **has a timeout** (all centralized) and a
**defined `[]`/degrade-on-failure behavior** — no dependency can crash the process, and
the price path degrades correctly toward caution (stale → no AGGRESSIVE). **Two
qualifications the task's phrasing demands be stated plainly:**
1. **"Retry policy"** is *reconnect-loop* resilience for the price streams (genuine
   infinite retry) but only *scheduled re-fetch* for calendar (30 min) and RSS (120 s)
   with **no in-call retry** — a single transient blip is tolerated only by the next
   scheduled cycle, and one-shot sends (Telegram/Discord) get **no retry at all**
   (AD6-6).
2. **"Never stay silently optimistic"** holds for prices but **fails for the calendar**
   (AD6-3): calendar exhaustion is the sole path where a dead/thin dependency flips the
   stance toward *more* aggression while `/api/health` can still read "ok" (C3) — the
   exact anti-property the task warns against.

---

## Item 2 — `TELEGRAM_CHAT_ID` blocker — STATUS: RESOLVED ON DISK (invariant #8 is now STALE)

**CLAUDE.md invariant #8 asserts the chat id is a 75-char blob and the bug is
"CONFIRMED STILL UNRESOLVED — MUST-FIX BLOCKING." The `.env` on disk contradicts that,
and per the audit rule the file is authoritative.** Verified three ways:

1. **The value.** `.env` line 7 is `TELEGRAM_CHAT_ID=1258271797` — a 10-digit id
   ([.env:7](.env#L7)). File is a real 874-byte `.env` (last modified 2026-06-26),
   distinct from `.env.example` (which still holds the `000000000` placeholder). Byte
   length of the parsed value = **10**, not 75.
2. **The validator (run, pure, no send).** `validate_telegram_config()` →
   `(True, 'Telegram credentials look valid')`; `is_valid_telegram_chat_id('1258271797')`
   → `True`; token present (46 chars); `DISCORD_WEBHOOK_URL` set. python-dotenv strips
   the inline ` # comment`, so `get_secret("TELEGRAM_CHAT_ID")` returns the bare digits.
3. **The startup sanity check the task asked to "add" already exists AND is wired.**
   `check_telegram_config_loud()` ([telegram.py:147-164](src/outputs/telegram.py#L147-L164))
   — backed by pure `is_valid_telegram_chat_id` / `validate_telegram_config` /
   `assert_valid_telegram_chat_id` ([telegram.py:91-144](src/outputs/telegram.py#L91-L144))
   — is called as **step 0 of the lifespan** and cached on `app.state.telegram_ok`
   ([api.py:587-592](src/outputs/api.py#L587-L592)). It logs a multi-line ERROR banner
   on a bad id (non-fatal by design, §2/§11) so the silent-no-op can never hide again.

**What this means.** The historical blocker (75-char id → every Telegram send a silent
no-op) is **fixed on disk**, and the guard that makes any *future* misconfig loud is
already in place. The MEMORY note `atlas-alert-creds-live` (creds work) is consistent
with the disk; **CLAUDE.md invariant #8 is the stale artifact** and should be
re-marked ⚠️ DRIFTED / RESOLVED when the doc is next touched (not changed here — audit
only).

**What this audit did NOT do (and the one manual step that remains).** Per the top-line
"Do NOT fix" + audit-only protocol, **no live Telegram/Discord message was sent** — an
outward-facing publish is out of audit scope, and this session is non-interactive.
Shape-validity ≠ delivery: a valid id still requires the bot to be **un-blocked and
`/start`-ed by the recipient** (the old failure was a `403 "bot was blocked by the
user"`, per the Session-6 log). **Operator confirmation step:** run
`python -m src.outputs.telegram` (sends one real brief to Telegram + mirrors to Discord)
and confirm it lands; a `403` means `/start` the bot, a `200` closes item 2 end-to-end.
Until that live send is eyeballed, delivery is *probable but unproven*.

**Residual gaps (both minor):** the health endpoint doesn't surface `telegram_ok`
(AD6-7), and `.env` still wears the template header (AD6-8).

---

## Item 3 — "no news right now" vs "news monitor failed to check"

**Distinguishable in logs + `/api/health`; NOT distinguishable on the dashboard cockpit
(= A1, re-confirmed).**

- **Logs:** a down feed logs `news: feed <name> ... HTTP <code>` / `fetch failed`
  ([news.py:154](src/collectors/news.py#L154), [news.py:161](src/collectors/news.py#L161))
  — clearly "couldn't check". Silence = "no news". ✅ distinct.
- **`/api/health`:** `get_feed_status()` returns per-feed `ok|down|unknown`; any "down"
  flips `assemble_health` to `degraded` ([api.py:213-214](src/outputs/api.py#L213-L214)),
  surfaced under `news_feeds` ([api.py:240](src/outputs/api.py#L240)). ✅ distinct.
- **Dashboard cockpit:** ❌ **identical.** `AtlasState` carries **no feed-health field**
  — `_build_current_state` attaches `day_schedule` / `today_events` / breaking alerts /
  `event_reaction` but never `get_feed_status()`
  ([api.py:421-447](src/outputs/api.py#L421-L447)). The dashboard consumes only the WS
  `AtlasState` and never reads `/api/health` (no `api/health` / `feed_status` reference
  in `dashboard/src`). So an all-feeds-down outage renders exactly like a genuinely quiet
  day: `AlertFeed` shows **"No active alerts."** ([AlertFeed.jsx:24-25](dashboard/src/components/AlertFeed.jsx#L24-L25))
  and the news gauge is unmoved (it is *calendar*-driven, not RSS-driven —
  [App.jsx:164-169](dashboard/src/App.jsx#L164-L169)).

**Severity.** The task states identical presentation of these two states "is a CRITICAL
finding." Held here at **HIGH** (matching A1) **because an honest signal genuinely
exists at `/api/health` + logs** — but on the surface the trader actually watches, the
two are indistinguishable, so the task's CRITICAL framing is warranted for the cockpit
specifically. Report-only fix (as A1): attach `news_feed_status` (and `calendar_source`)
to `AtlasState` and render a "news monitor degraded — N/10 feeds down" banner.

---

## Item 4 — Kill-switch / manual STANDDOWN override

**None exists.** A repo-wide search for `kill | override | force*standdown | manual |
panic | disable` returns only the *computed*-standdown machinery, no operator control.

- `standdown_active` is derived **solely** from `stance == "STANDDOWN"`
  ([brain.py:574](src/engine/brain.py#L574)), which is produced only by `decide_stance`
  from calendar/session/price inputs. There is no term a human can set.
- No env var, config flag, sentinel file, or control route forces STANDDOWN.
  `CVD_SESSION_ANCHOR` ([settings.py:171](config/settings.py#L171)) is a behavior toggle,
  not a kill-switch. The API exposes only `GET /`, `GET /api/state`, `GET /api/health`,
  `WS /ws` — **no POST / control endpoint** ([api.py:664-763](src/outputs/api.py#L664-L763)).

**Impact.** If Arif personally distrusts current conditions (e.g. a headline the RSS set
missed, a broker outage, a gut call), there is **no way to make ATLAS display STANDDOWN**
short of editing code/thresholds. For an advisory-only system this is not a safety
*hazard* (ATLAS never trades), but it is a genuine missing trader-control feature the
task explicitly asked to confirm — hence **MEDIUM**. Report-only recommendation: a
single operator override read each rebuild cycle (env `ATLAS_FORCE_STANDDOWN`, a
`data/force_standdown` sentinel file, or a local `POST /api/override` guarded to
localhost) that clamps `stance→STANDDOWN` + sets `standdown_active`/`standdown_reason`
in `_build_current_state` **after** the brain runs (keeping `brain.py` pure, mirroring
the H1/H2 clamp seam).

---

## Item 5 — Graceful shutdown / restart: is a frozen "last known" stance shown as live?

**Partially guarded — the service-down IS signaled, but the STANCE banner itself is not
marked stale.** Two halves:

**What IS honest (✅).** On graceful shutdown (`Ctrl-C` → lifespan cancels tasks, stops
scheduler + collector, closes WS — [api.py:518-538](src/outputs/api.py#L518-L538)), the
dashboard socket's `onclose` fires `scheduleReconnect()`
([useAtlasState.js:102-105](dashboard/src/hooks/useAtlasState.js#L102-L105)): status →
"reconnecting", then "disconnected" after `RECONNECT_MAX_ATTEMPTS=6`
([useAtlasState.js:54](dashboard/src/hooks/useAtlasState.js#L54)). Independently, the 1 s
staleness ticker climbs and flips `isStale` past `STALE_THRESHOLD_S=65`
([useAtlasState.js:112-115](dashboard/src/hooks/useAtlasState.js#L112-L115),
[config.js:33](dashboard/src/config.js#L33)) even on a silently-dead-but-open socket.
The always-visible `ConnectionStatus` pill shows RECONNECTING/DISCONNECTED, and a
never-connected reload shows *"ATLAS backend unreachable — start the service"*
([App.jsx:126-128](dashboard/src/App.jsx#L126-L128)). So the service being down is **not
silent**.

**The gap (⚠️ MEDIUM).** `dimmed = status !== "live" || isStale`
([App.jsx:44](dashboard/src/App.jsx#L44)) is passed **only to the two `AssetPanel`s**
(prices + bias) and `MacroStrip` ([App.jsx:146-163](dashboard/src/App.jsx#L146-L163)).
It is **not** passed to `StanceBar` — the single most important element — nor to
`NewsRiskMeter` / `SessionTimeline` / `EventTimeline` / `AlertFeed`
([App.jsx:135-142](dashboard/src/App.jsx#L135-L142)). So when the backend is stopped or
the rebuild loop stalls (C1), the big AGGRESSIVE / CAUTIOUS / STANDDOWN banner keeps
rendering at **full saturation at its last value**, with no "stale / last-known" badge on
that element. The frozen stance *is* still on screen; the only cues it is old are the
peripheral pill and the desaturated neighbor panels — not the banner itself. The one
subtle in-element cue is the footer `STATE: <last_updated>` timestamp
([App.jsx:204](dashboard/src/App.jsx#L204)), which simply stops advancing.

Under the strict ATLAS rule ("stale presented as live = CRITICAL") a case exists to rate
this HIGH, but it is held at **MEDIUM** because a prominent, always-visible global
down/stale signal genuinely exists (the pill + desaturated price/bias panels + the
unreachable banner). Report-only fix: thread `dimmed` (or a dedicated `stale` prop) into
`StanceBar` so the headline verdict visibly desaturates and/or shows a "LAST KNOWN —
service <reconnecting|down>" caption whenever `status !== "live" || isStale`, closing the
one element that currently renders a frozen stance at full confidence.

---

## Bottom line (Addendum 6)

- **Item 1:** every external dep has a timeout + a graceful `[]`/degrade path; price
  streams have true infinite-retry resilience; calendar/RSS retry only on their 30 min /
  120 s schedules and sends get no retry (AD6-6). The stance degrades toward caution on
  price failure but can go **more optimistic on calendar exhaustion** (AD6-3 = C2/C3) —
  the sole violation of "never silently optimistic."
- **Item 2:** the historical `TELEGRAM_CHAT_ID` blocker is **fixed on disk** (valid
  10-digit id, validator passes, loud startup check already wired); **invariant #8 is
  stale**. One manual step remains — a live send to confirm the bot is `/start`-ed
  (not performed here: audit-only, no outward messages).
- **Item 3:** distinguishable in logs + `/api/health`, **indistinguishable on the
  dashboard** (AD6-2 = A1).
- **Item 4:** **no kill-switch / manual STANDDOWN override exists** (AD6-4).
- **Item 5:** service-down is signaled, but the **StanceBar is not desaturated** when
  stale/disconnected (AD6-5), so the headline verdict alone can read frozen-as-live.

*End of Addendum 6 — findings only; no code was modified.*

---

# Addendum 7 — Performance, Latency, Memory & AWS-Sizing Audit

> **Added:** 2026-07-01 · **Mode:** VERIFICATION ONLY — find & report, no code changed.
> **Scope:** ATLAS is a long-lived always-on service (AWS Session 9). This pass measures
> the *operational* properties the trading logic assumes but never checks: end-to-end
> latency (event → cockpit; scheduler → brief), multi-day memory growth, source-polling
> rate-limit exposure, sustained dashboard cost, and realistic instance sizing. Every
> number is derived from the cited constants + control flow (no live profiling was run —
> where a figure needs a live measurement to confirm, it is labelled *derived*). The
> ATLAS severity rule still applies: any path presenting *stale/failed data as live* is
> escalated.

## Summary table

| # | Severity | Finding | Anchor |
|---|---|---|---|
| P1 | MEDIUM ✅ RESOLVED | 06:00 brief **fires AT 06:00 and delivers seconds-to-15s AFTER** — it never completes *before* 06:00, and its caption is hardcoded `"06:00"` regardless of the real send time | [telegram.py:652-662](src/outputs/telegram.py#L652-L662), [telegram.py:424](src/outputs/telegram.py#L424) |
| P2 | MEDIUM ✅ RESOLVED | Forex Factory (faireconomy) fetched every 30 min with **no User-Agent** (default `python-httpx/…`) and no conditional GET — a known block/ratelimit trigger; if blocked → silent fallback (feeds C2/C3) | [calendar.py:380-381](src/collectors/calendar.py#L380-L381), [settings.py:178](config/settings.py#L178) |
| P3 | MEDIUM ✅ RESOLVED | RSS: all 10 feeds re-downloaded in **full every 120 s** (720 req/day/feed), **no ETag/If-Modified-Since**, and a rate-limited feed (429/503) is just marked "down" and retried at the same cadence — **no per-feed backoff** | [news.py:147-163](src/collectors/news.py#L147-L163), [settings.py:221](config/settings.py#L221) |
| P4 | MEDIUM ✅ RESOLVED | `data/alerts_log.jsonl` is append-only with **no rotation/size cap**, and `read_alerts`/`alert_log_summary` load the **entire file into memory** each call → unbounded disk + O(history) reads on a long run | [alert_log.py:44-45](src/outputs/alert_log.py#L44-L45), [alert_log.py:56-58](src/outputs/alert_log.py#L56-L58) |
| P5 | LOW | Healthy **price→cockpit latency ≈ 0–30 s** (avg ~15 s): the real-time WS only reaches the dashboard on the 30 s rebuild heartbeat — there is no push-on-tick | [api.py:462-467](src/outputs/api.py#L462-L467) |
| P6 | LOW | Breaking-news **event→alert ≈ up to 120 s** + **→cockpit ≈ +30 s** (≈150 s in-system) on top of the RSS feed's own publish lag | [api.py:487-488](src/outputs/api.py#L487-L488), [api.py:462-464](src/outputs/api.py#L462-L464) |
| P7 | LOW | `sent_pre_event_ids` grows for the whole process lifetime (never pruned) — negligible rate, technically unbounded | [api.py:568](src/outputs/api.py#L568) |
| P8 | INFO | Dashboard re-renders the **entire tree every 1 s** (two per-second tickers read at `App` root, no memoization) — constant cost, **not** growth; client state is fully replaced each message, so no unbounded client-side accumulation | [App.jsx:14-21](dashboard/src/App.jsx#L14-L21), [useAtlasState.js:83-85](dashboard/src/hooks/useAtlasState.js#L83-L85) |

---

## 1. End-to-end latency

### Measured latency budget (derived from the cadence constants + control flow)

| Event → surface | Chain | In-system latency | Cite |
|---|---|---|---|
| **Price tick → cockpit** | Binance push (sub-s) → `last_price`/kline updated instantly → **read only by the 30 s rebuild** → `broadcast` → WS (sub-s on LAN) | **0–30 s, avg ~15 s** | [prices.py:553](src/collectors/prices.py#L553), [api.py:462-467](src/outputs/api.py#L462-L467) |
| **Breaking news → Telegram/Discord** | RSS publishes (feed-side lag) → next `poll_once` (0–120 s) → score+dispatch (sub-s, up to 15 s TG timeout) | **0–120 s + feed lag** | [news.py:487-488](src/collectors/news.py#L487), [news.py:291-295](src/collectors/news.py#L291-L295) |
| **Breaking news → cockpit** | …then `merge_breaking_alerts` at next rebuild (0–30 s) | **0–150 s + feed lag** | [api.py:420-421](src/outputs/api.py#L420-L421) |
| **Calendar change → cockpit** | live feed refresh every 30 min (0–30 min) → cache → next rebuild (0–30 s). *Countdown itself* recomputes each rebuild (30 s granularity); only the event **set** is up to 30 min stale | **event set: 0–30 min; countdown: 0–30 s** | [settings.py:178](config/settings.py#L178), [api.py:432-433](src/outputs/api.py#L432-L433) |
| **Released `actual` → surprise alert** | feed populates `actual` ~30 min post-print → seen at next 30 min calendar refresh → next rebuild | **~30–60 min post-release** (confirmation layer, by design) | [api.py:441-447](src/outputs/api.py#L441-L447) |

**P5 (LOW) — the cockpit is a 30 s-cadence snapshot, not a live tape.** Even in the fully-healthy
path, a price move reaches the dashboard on the next `_rebuild_loop` beat, which `await
asyncio.sleep(STATE_REBUILD_SECONDS)`s *first* ([api.py:464](src/outputs/api.py#L464)). So the
displayed BTC/PAXG price and CVD are up to 30 s behind Binance. This is **under** the 45 s
`STALE_SECONDS` budget, so it never trips `is_stale` and never desaturates — correct by the
system's own honesty rule, but it means "real-time WS" describes the *transport*, not the *refresh
rate*. For a manual/discretionary desk this is acceptable; for anyone reading the number as a
tick-level quote it is not. **Report-only:** either state the 30 s cadence in the UI, or push a
lightweight price-only frame on kline close between full rebuilds. *(Not a defect — bounded and
honest; noted so the latency is on record.)*

**P6 (LOW) — breaking-news discovery floor ≈ 2–2.5 min in-system.** The two timers
(`NEWS_POLL_SECONDS=120`, `STATE_REBUILD_SECONDS=30`) are independent and unaligned, so worst-case
news→cockpit ≈ 150 s, plus the RSS source's own lag (several of the 10 feeds are minutes-to-days
behind by design — Reuters republisher, etc.). The direct alert channel (Telegram/Discord) is the
faster path at ≤120 s. For the exchange-hack / geopolitical-shock case this is the reaction floor;
it cannot be beaten without a lower poll interval (which worsens P3's rate-limit exposure — the two
trade off).

### P1 (MEDIUM) — the 06:00 brief completes AFTER 06:00, and is mis-captioned when late

**Directly answering the task's question — "does the brief reliably complete BEFORE 06:00?":
No, and it cannot, as built.** The job is a `CronTrigger(hour=MORNING_BRIEF_HOUR, minute=
MORNING_BRIEF_MINUTE)` = **06:00:00 Dhaka** ([telegram.py:652-662](src/outputs/telegram.py#L652-L662)).
APScheduler fires the coroutine *at* 06:00:00; only then does `generate_and_send_brief` read
snapshots, `build_atlas_state`, format, and POST to Telegram (timeout `TELEGRAM_TIMEOUT=15 s`,
[settings.py:125](config/settings.py#L125)) + Discord ([telegram.py:551-552](src/outputs/telegram.py#L551-L552)).
So the brief **lands a fraction of a second to ~15 s after 06:00** on a healthy path — it *starts*
at 06:00, never *finishes before* it. If the requirement is "in the trader's hand by 06:00 sharp,"
the trigger must move earlier (e.g. 05:58–05:59) or the state be pre-built just before the send.

Two compounding reliability facts (both feed AWS Session 9):

- **Mis-captioned late delivery.** `brief_time` is formatted from the constants as a literal
  `"06:00"` ([telegram.py:424](src/outputs/telegram.py#L424)) and stamped into the brief's "OPENING
  BIAS (06:00 — will evolve)" header regardless of the *actual* send time. Combined with
  `misfire_grace_time=3600` ([telegram.py:661](src/outputs/telegram.py#L661)), a host asleep/down at
  06:00 that wakes within the hour runs the missed job late (APScheduler coalesces), so a brief that
  actually sends at, say, 06:40 still says "06:00" — a stale timestamp presented as current (the
  bias data inside is fresh at send time, so this is a *label* defect, not stale data — hence MEDIUM,
  not CRITICAL). >1 h down → skipped with no catch-up (already **A5**).
- **No send retry / proactive failure surface** (already **A4**): a transient outage at 06:00 loses
  the day's brief; only `delivered:false` in the JSONL + a WARNING record it. Note per Addendum 6 the
  `TELEGRAM_CHAT_ID` blocker is now fixed on disk, so this send path is live (not a silent no-op),
  which is exactly why its timing/retry behaviour now matters.

**Report-only:** move the cron ~1–2 min earlier if "ready by 06:00" is intended; stamp the *actual*
Dhaka send time into the caption (or a "delivered HH:MM" line) so a misfire-grace late brief is
labelled honestly; add a bounded retry (2–3 attempts, short backoff) around the send.

---

## 2. Memory growth over a multi-day continuous run

Steady-state memory is **bounded** — the two accumulators that matter are TTL/`maxlen`-capped, and
connections are pruned. Findings:

**CONFIRMED SOUND (no leak):**
- **Kline windows are `maxlen`-bounded deques** (288 BTC / 576 PAXG) — a re-seed rebuilds the deque
  at the same cap ([prices.py:310](src/collectors/prices.py#L310), [prices.py:471-473](src/collectors/prices.py#L471-L473)).
  CVD is derived on demand, not accumulated ([prices.py:546-553](src/collectors/prices.py#L546-L553)).
- **News `_recent_store` is TTL-pruned every poll** (`NEWS_DEDUP_TTL_MINUTES=180`) at the top of
  every `poll_once` ([news.py:188-191](src/collectors/news.py#L188-L191), [news.py:218](src/collectors/news.py#L218)) —
  it holds ≤ ~3 h of headlines, not a growing history. `_feed_status` is fixed-size (one entry per
  feed, [news.py:86](src/collectors/news.py#L86)).
- **WS clients are pruned on disconnect AND on a failed broadcast send** — a reconnect drops the old
  socket (`WebSocketDisconnect → manager.disconnect`, [api.py:758-763](src/outputs/api.py#L758-L763))
  and `broadcast` removes any client that errors mid-send ([api.py:175-182](src/outputs/api.py#L175-L182)).
  No connection-object accumulation across reconnects.
- **All HTTP/WS clients use `async with`** (news/calendar/telegram/discord httpx, `websockets.connect`)
  → sockets close each cycle; no fd/connection leak over a long run
  ([news.py:147-152](src/collectors/news.py#L147-L152), [prices.py:507](src/collectors/prices.py#L507)).
- **State is a single-reference swap**, never an accumulating structure — `active_alerts` is rebuilt
  fresh every cycle by brain.py and bounded by the 180 min breaking-window merge, not appended-to.

**P7 (LOW) — `sent_pre_event_ids` never shrinks.** The Type-B dedup set on `app.state`
([api.py:568](src/outputs/api.py#L568)) gains one `event_id` per Tier-1 warned and is only cleared
on process restart. The growth rate is a few strings/week, so on any realistic uptime it is
negligible — but it is technically unbounded (no eviction of past-dated ids). *Report-only:* evict
ids whose event datetime is in the past.

**P4 (MEDIUM) — the alert log is unbounded on disk and read whole.** `record_alert` appends one JSON
line per SENT alert with no rotation, size cap, or retention ([alert_log.py:44-45](src/outputs/alert_log.py#L44-L45)).
On a 24/7 service this file grows without bound. Worse, `read_alerts` (and thus `alert_log_summary`)
`json.loads` **every line into memory on each call** ([alert_log.py:56-58](src/outputs/alert_log.py#L56-L58)) —
so any future dashboard/health consumer of the summary pays O(total-history) per read. It is not on
the hot alert path today (observational only), so RAM impact now is nil, but the disk file is the one
genuinely unbounded artifact in the system. *Report-only:* rotate/cap the JSONL (size or daily file),
and give `read_alerts` a tail-read fast path instead of full-file parse.

*(No live heap profile was run; the above is a static read of every accumulating structure. A
multi-day `tracemalloc`/RSS watch is recommended before Session 9 to confirm empirically, but no
unbounded in-RAM growth path was found in source.)*

---

## 3. RSS + calendar polling — rate-limit / block exposure

**P3 (MEDIUM) — RSS polling is aggressive and unconditional.** Every `NEWS_POLL_SECONDS=120`
([settings.py:221](config/settings.py#L221)) all 10 feeds are fetched **in full** — `fetch_feed`
issues a plain `client.get(url)` with only a static User-Agent, **no `If-Modified-Since`/`If-None-Match`**
([news.py:147-152](src/collectors/news.py#L147-L152)) — so each feed is re-downloaded whole 30×/hour
(720×/day). On a 429/503 the feed is logged, marked `"down"`, and **retried at the same 120 s cadence
next cycle** — there is no per-feed exponential backoff or `Retry-After` honouring
([news.py:153-163](src/collectors/news.py#L153-L163)). Most of the chosen hosts (CNBC, MarketWatch,
FXStreet) tolerate 2 min polling, but any feed that rate-limits will keep being hammered, and a
sustained 429 can escalate to an IP block. A polite UA is set ([news.py:65](src/collectors/news.py#L65)),
which helps — but conditional GETs would cut both bandwidth and block risk by ~an order of magnitude.
*Report-only:* send ETag/Last-Modified conditional headers (feeds echo them), add per-feed backoff on
429/503, and consider 300 s for the slow republisher feeds. Note P6's tradeoff: a *longer* poll raises
news latency, so tune per-feed rather than globally.

**P2 (MEDIUM) — the Forex Factory (faireconomy) fetch is the higher block risk.** `fetch_live_calendar`
GETs `ff_calendar_thisweek.json` with **no headers at all** — httpx's default UA is
`python-httpx/<ver>` ([calendar.py:380-381](src/collectors/calendar.py#L380-L381)), and faireconomy /
ForexFactory are historically known to 403 non-browser agents and to block IPs that fetch the weekly
JSON too often. The cadence is `CALENDAR_REFRESH_MINUTES=30` = 48×/day
([settings.py:178](config/settings.py#L178)), but the *this-week* JSON changes rarely (a few times a
week), so 30 min is far more frequent than the data warrants. If faireconomy starts 403/blocking, the
system degrades **silently to the hardcoded fallback** (`fetch → [] → source="fallback"`), which is the
exact input to **C2 (horizon exhaustion) / C3 (coverage-blind merge)** — a block here is not cosmetic,
it can eventually push the stance falsely-optimistic. *Report-only:* set a browser-like `User-Agent`,
raise the cadence to ≥60 min (hourly is plenty for a weekly schedule), and add conditional GET; surface
a *persistent* fallback (not just momentary) to `/api/health` so a block is visible, not silent.

---

## 4. Dashboard performance under continuous updates

**CONFIRMED SOUND — no growing client-side state, no render-lag accumulation.**
- Every WS frame **replaces** state wholesale via `setState(data)` ([useAtlasState.js:83](dashboard/src/hooks/useAtlasState.js#L83)) —
  the client never appends to an array that grows over hours. `active_alerts`, `spark[]` (backend-capped
  at `SPARK_POINTS=10`, [settings.py:136](config/settings.py#L136)), `day_schedule`, and `today_events`
  all arrive fixed-size from the server each cycle.
- Reconnect timers and the staleness ticker are cleared on unmount ([useAtlasState.js:117-129](dashboard/src/hooks/useAtlasState.js#L117-L129));
  StrictMode double-mount is handled (nulls `onclose` before closing) — no zombie sockets/intervals
  accumulate.

**P8 (INFO) — the whole tree re-renders once per second, forever.** Two independent 1 s intervals feed
values read at the `App` root: the Dhaka clock (`useDhakaTime`, [App.jsx:14-21](dashboard/src/App.jsx#L14-L21))
and the staleness `secondsSinceUpdate` ticker ([useAtlasState.js:112-115](dashboard/src/hooks/useAtlasState.js#L112-L115)).
Because both are consumed at the top of `App` and no child is memoized (`React.memo`/`useMemo`), every
panel — including the hand-rolled SVG sparklines — re-renders every second regardless of whether the
30 s state changed. This is **constant** work (a handful of small inline-styled divs + two tiny SVG
paths), **not** a growing cost — there is no render-lag drift or leak over many hours. It is a minor
efficiency note only: memoizing the panels and/or isolating the clock into a leaf component would drop
steady-state re-renders ~30×. Harmless for a single-user cockpit on a modern browser; flagged for
completeness. *(A live many-hour DevTools profile would confirm zero heap drift; static analysis shows
no accumulation path.)*

---

## 5. Realistic AWS instance sizing

**Workload shape (one asyncio process, [main.py](src/main.py) → uvicorn):**
- **Steady driver:** one persistent Binance combined WS (BTC+PAXG `aggTrade`+`kline_5m`). BTC
  `aggTrade` is the only high-rate stream — typically tens of msgs/s, bursting to low-hundreds in
  volatility; each message is one `json.loads` + dict route + `float`/kline-upsert
  ([prices.py:518-544](src/collectors/prices.py#L518-L544)). Light but continuous, single-threaded.
- **Periodic spikes:** RSS poll every 120 s = 10 concurrent httpx fetches + **feedparser** parsing 10
  feeds (the largest transient CPU/RAM bump — pure-Python XML parse); calendar every 30 min; REST seed
  on startup + each reconnect; 30 s rebuild (ATR/VWAP recompute over 288/576 candles — trivial); one
  brief/day.
- **Serving:** FastAPI + uvicorn, a handful of WS clients (personal use, ~1–3), a tiny static bundle.
- **No numpy/pandas** — all math is pure Python; the heaviest dep is feedparser.

**Derived footprint:** Python 3.11 + FastAPI/uvicorn/httpx/websockets/feedparser resident ≈ **80–150 MB
RSS** steady-state; bounded structures add little (≤864 kline dicts + ≤~few-hundred news items);
feedparser adds a transient tens-of-MB during a poll. Steady ~**150–250 MB**, short peaks under
~**350 MB**. CPU is mostly idle with sub-second bursts — a textbook **burstable** profile (idle credits
cover the poll/parse spikes; no sustained load that needs fixed-performance M/C instances).

**Recommendation:**

| Tier | Instance | vCPU / RAM | Verdict |
|---|---|---|---|
| **Recommended** | **t4g.small** (Graviton/ARM) | 2 / 2 GB | Comfortable headroom for feedparser peaks + OS + a rebuild; ~\$0.0134/hr on-demand (~\$10/mo, less on a 1-yr reserved/savings plan). ARM is ~20% cheaper than x86 t3.small and all deps are pure-Python/ARM-wheel-available. |
| Minimum viable | t4g.micro | 2 / 1 GB | Works; 1 GB is enough given ~350 MB peak, but add a small swapfile to absorb feedparser bursts + `pip`/deploy. |
| Not advised | t4g.nano | 2 / 0.5 GB | Too tight — a feedparser poll peak can approach the cap; only with swap + explicit soak testing. |

- **Architecture:** it is a **singleton stateful process** — no load balancer, no autoscaling, single
  AZ. Run under systemd (`deploy/atlas.service`, §4) with `Restart=always`. Restart is cheap but resets
  the in-memory news store + `sent_pre_event_ids` (documented; re-seed + possible re-warn = **A6**), and
  a restart across 06:00 interacts with the brief misfire-grace (P1/A5).
- **Storage:** default 8 GB gp3 EBS is ample; the **only growing artifact is `data/alerts_log.jsonl`**
  (P4, unbounded — add logrotate or a cap) plus process logs. Budget for slow growth, not a spike.
- **Network:** WS ingest is a few KB/s (bursty); RSS pulls ~all-10-feeds-in-full every 2 min with no
  conditional GET (P3) ≈ a few MB/cycle → low single-digit GB/month — trivial for any tier. Conditional
  GETs (P2/P3) would cut this substantially.
- **Region:** put it near the trader (Dhaka → ap-south-1 Mumbai or ap-southeast-1 Singapore) to minimise
  dashboard WS RTT; Binance WS + the US feeds add their own RTT regardless.

*Net: a single **t4g.small** (or t4g.micro + swap for the budget-minded) runs the whole stack — WS +
periodic polling + FastAPI + dashboard — with room to spare. The constraint is never throughput; it is
the feedparser RAM peak and the unbounded log file, both addressed above.*

---

## Bottom line (Addendum 7)

- **Latency:** all budgets are bounded and mostly fine for a manual desk, with two numbers worth
  stating plainly — the cockpit is a **30 s snapshot** (P5), and breaking news has a **~2.5 min
  in-system floor** (P6). The one requirement mismatch is the **06:00 brief, which completes *after*
  06:00 and mis-labels late deliveries** (P1).
- **Memory:** no unbounded in-RAM growth path in source — deques, news store, and connections are all
  capped/pruned (confirmed sound). The only truly unbounded artifact is the **on-disk alert log** (P4);
  `sent_pre_event_ids` is unbounded-but-negligible (P7).
- **Rate-limits:** both external polls are more aggressive than the data warrants and lack conditional
  GET — the **faireconomy calendar fetch (P2)** is the higher block risk (and a block feeds the C2/C3
  falsely-optimistic path), with **RSS (P3)** second.
- **Dashboard:** no client-side growth or render-lag drift (confirmed sound); a per-second full-tree
  re-render is constant-cost only (P8).
- **AWS:** a **t4g.small** (2 vCPU / 2 GB, ARM) is the comfortable pick; t4g.micro + swap is the viable
  minimum. Run it as a systemd singleton; the only capacity watch-items are the feedparser RAM peak and
  the unbounded JSONL log.

*End of Addendum 7 — findings only; no code was modified.*

---

# Addendum 8 — Secrets Handling & AWS Deployment Readiness

> **Added:** 2026-07-01 · **Mode:** VERIFICATION ONLY — find & report, no code changed.
> **Scope:** (1) confirm secrets load from environment, are gitignored, and are absent
> from git history, and that the Telegram token/chat id are never logged or exposed via
> the dashboard/API; (2) assess AWS deployment readiness — process supervision,
> durable logging, monitoring/alerting, network exposure, IAM, dependency
> vulnerabilities, dev/prod parity, rollback. Session 9 (AWS deploy) is marked
> **not started** in §13 — several findings here are "not yet designed," reported as
> open pre-requisites rather than defects in shipped code.

## Summary table

| # | Severity | Finding | Anchor |
|---|---|---|---|
| S1 | **CONFIRMED SOUND** | Secrets load only via `os.getenv` (through `python-dotenv`), `.env` is gitignored and was never committed (verified against full git history) | [settings.py:24](config/settings.py#L24), [settings.py:365-374](config/settings.py#L365-L374), [.gitignore:2](.gitignore#L2) |
| S2 | **CONFIRMED SOUND** | Token/chat-id/webhook are never logged by value — only presence/shape/char-count; `/api/state`, `/api/health`, and the dashboard bundle carry no secret fields | [telegram.py:143-165](src/outputs/telegram.py#L143-L165), [api.py:185-230](src/outputs/api.py#L185-L230) |
| S3 | LOW ✅ RESOLVED | The Telegram Bot API URL embeds the bot token (`/bot<TOKEN>/sendMessage`) and is passed to httpx; httpx's own INFO-level request logger would otherwise print it. The production entry point already quiets it — but the mitigation is duplicated per-module, not centralized, so a future entry point could reintroduce the leak | [telegram.py:500](src/outputs/telegram.py#L500), [main.py:39-45](src/main.py#L39-L45), [telegram.py:731-737](src/outputs/telegram.py#L731-L737) |
| A1 | **HIGH** ✅ RESOLVED | `requirements.txt` pins `fastapi==0.115.6` → transitively `starlette==0.41.3`, which carries **6 known CVEs** — including an unauthenticated remote CPU-exhaustion DoS (`Range` header) directly reachable via ATLAS's own active `StaticFiles` mount, and a Windows-only NTLM-credential-leaking SSRF also via `StaticFiles`. A fresh install from the committed lockfile provisions this vulnerable stack | requirements.txt:12 (pinned deps), [api.py:771](src/outputs/api.py#L771) |
| A2 | **HIGH** | Process supervision does not exist yet — `deploy/` contains only `.gitkeep`; no systemd unit, Docker restart policy, or process manager is committed. A crash currently has no restart path | deploy/.gitkeep (only file present) |
| A3 | **MEDIUM** ✅ RESOLVED | No durable logging exists — `logging.basicConfig` writes to stderr only, no `FileHandler`/rotation, no shipping to CloudWatch or any persisted store; logs vanish on process restart | [main.py:39-42](src/main.py#L39-L42) |
| A4 | **MEDIUM** ✅ RESOLVED | No external monitoring/alerting exists for "ATLAS process died" or "06:00 brief failed to send" — `/api/health` and the alert-log `delivered:false` record are both passive/pull-only; nothing polls them or pages the trader (compounds the already-reported A4 in Addendum 2) | [api.py:702](src/outputs/api.py#L702), [alert_log.py:33-45](src/outputs/alert_log.py#L33-L45) |
| A5 | MEDIUM | Network exposure has no plan yet: `API_HOST` is hardcoded `"127.0.0.1"` (not env-configurable), there is no HTTPS/reverse-proxy in the repo, and **no endpoint requires authentication** — `/api/state`/`/api/health`/`/ws` are open reads. No control/kill-switch endpoint exists to worry about (ATLAS never executes trades), but if the host binding is changed to `0.0.0.0` for AWS without adding auth/TLS, the trader's live bias/stance becomes an unauthenticated public read, and A1's DoS becomes remotely reachable | [settings.py:306](config/settings.py#L306), [api.py:656-660](src/outputs/api.py#L656-L660) |
| A6 | LOW ✅ RESOLVED | IAM/security-group review is not applicable yet — grep confirms zero AWS-SDK usage anywhere (`boto3`, CloudWatch, Secrets Manager) — there is no AWS-native surface to scope least-privilege against until Session 9 designs one | (no matches for `boto3`/`aws_`/`cloudwatch`/`secretsmanager` in src/, config/, requirements.txt) |
| A7 | **HIGH** ✅ RESOLVED | `requirements.txt` (the committed source of truth for a fresh install) has drifted from the versions actually verified to run — the live dev environment has already moved to `fastapi 0.136.1`/`starlette 1.0.0`/`httpx 0.28.1`/`uvicorn 0.46.0`/`websockets 15.0.1`/`python-telegram-bot 22.3`, all past A1's CVE fix versions, but none of that is reflected in the lockfile | requirements.txt (pinned versions) vs. installed environment (`pip freeze`) |
| A8 | LOW ✅ RESOLVED | `pytest==8.3.4` (CVE-2025-71176, local `/tmp` race on UNIX) ships in the **same** `requirements.txt` as production runtime deps rather than a separate dev-only requirements file, so a production install unnecessarily inherits a test-framework CVE it never exercises | [requirements.txt:28](requirements.txt#L28) |
| A9 | LOW ✅ RESOLVED | `python-dotenv==1.0.1` carries CVE-2026-28684 (symlink-follow overwrite in `set_key()`/`unset_key()`), but grep confirms ATLAS never calls either function — read-only `load_dotenv()` usage is unaffected. Low practical relevance; cheap to bump to 1.2.2+ regardless | [settings.py:24](config/settings.py#L24) (grep: no `set_key`/`unset_key` call sites) |
| A10 | LOW | No rollback plan exists — no CI/CD, no git tags/releases, no `.github/workflows`, no versioned deploy artifact. A bad Session-9 deploy would have to be rolled back by manually finding and re-checking-out a prior commit SHA | (no `.github/` directory; `git tag` returns empty) |
| A11 | INFO | No `docs/README_AWS.md` or any AWS-specific documentation exists yet, matching §13's "not started" status — noted so this addendum isn't mistaken for a claim that Session 9 planning has begun | (no file matching `*aws*`/`*deploy*` under `docs/`) |

---

## SECRETS

### S1 — Secrets load only from environment; clean git provenance (CONFIRMED SOUND)

- `config/settings.py` calls `load_dotenv(_PROJECT_ROOT / ".env")` once at import
  ([settings.py:24](config/settings.py#L24)), then every secret is read through the
  single `get_secret()` helper (`os.getenv(name)`,
  [settings.py:365-374](config/settings.py#L365-L374)) — `TELEGRAM_BOT_TOKEN`,
  `TELEGRAM_CHAT_ID`, `DISCORD_WEBHOOK_URL`, `FRED_API_KEY`
  ([settings.py:377-380](config/settings.py#L377-L380)). No secret is hardcoded in
  source anywhere (grep for the four names outside `settings.py`/`.env`/`.env.example`
  turns up only call sites reading them back via `get_secret`).
- `.env` is gitignored ([.gitignore:2](.gitignore#L2)) and `git ls-files` confirms it
  was **never tracked** — only `.env.example` (the placeholder template) is committed.
- **Full git history was searched, not just the current tree.** `git log --all -p
  -S"TELEGRAM_BOT_TOKEN="` and equivalent pickaxe searches for `discord.com/api/webhooks`
  and `FRED_API_KEY=` each return exactly **one** hit — the initial commit adding
  `.env.example` with its placeholder values (`123456789:AA-your-bot-token-…`,
  `000000000`, `.../webhooks/000/abcXYZ`, `your-optional-fred-api-key`). No commit,
  branch, or the four `origin/feat-*`/`origin/fix-*` remote branches ever added a real
  secret value. `data/` (which would hold `alerts_log.jsonl`) is also gitignored
  ([.gitignore:19](.gitignore#L19)) and confirmed to hold no secret fields — see S2.

### S2 — Token/chat-id/webhook are never logged, returned, or exposed (CONFIRMED SOUND)

- **Startup validation logs shape, never value.** `check_telegram_config_loud` /
  `validate_telegram_config` only report presence, digit-count, and a pass/fail reason
  string ([telegram.py:143-165](src/outputs/telegram.py#L143-L165),
  [telegram.py:106-127](src/outputs/telegram.py#L106-L127)) — the raw token/chat-id
  value is never interpolated into a log line anywhere in the module (verified by
  reading every `logger.*` call site in `telegram.py`/`discord.py`).
- **`get_secret()`'s own missing-secret warning names only the variable name**
  (`"Required secret %s is not set…"`, [settings.py:373](config/settings.py#L373)) —
  never the value (there is no value to log in that branch).
- **API responses carry no secret fields.** `assemble_health`
  ([api.py:185-230](src/outputs/api.py#L185-L230)) builds `/api/health` purely from
  price/calendar/feed/timing state; `/api/state` serves the `AtlasState` dict (§5
  schema) via `holder.get()` ([api.py:694-700](src/outputs/api.py#L694-L700)) — neither
  touches `settings.TELEGRAM_*`/`DISCORD_*`/`FRED_*`. A grep for those four names in
  `src/outputs/api.py` returns zero hits outside the two places that call
  `get_secret`/`check_telegram_config_loud` for internal decisioning.
  `alert_log.record_alert` persists only caller-supplied alert fields (type,
  delivered, headline, …) plus a timestamp — never the credentials used to send
  ([alert_log.py:33-45](src/outputs/alert_log.py#L33-L45)).
- **Dashboard bundle is clean** — this exact question was already answered in
  Addendum 4 (Check 5): no secret patterns in the built JS, no `VITE_*`/`import.meta.env`
  injection path, no `dashboard/.env`
  ([AUDIT_REPORT.md:1187-1193](#L1187-L1193) of this file, Addendum 4). Not re-litigated
  here — cited for completeness of this addendum's own scope.

### S3 — Bot-token-in-URL logging risk is mitigated, but the mitigation is duplicated, not centralized (LOW)

The Telegram Bot API is called as `f"{TELEGRAM_API_BASE}/bot{token}/sendMessage"`
([telegram.py:500](src/outputs/telegram.py#L500)) — the token lives in the URL path,
which is the only way the Bot API works. httpx's own logger prints
`"HTTP Request: {method} {url} …"` at **INFO** level by default, which would put the
token straight into stderr/journald on every send. The developer already caught this:
both the production entry point
(`logging.getLogger("httpx").setLevel(logging.WARNING)`,
[main.py:45](src/main.py#L45), with an explicit code comment naming the exact risk)
and `telegram.py`'s own standalone demo
([telegram.py:735-737](src/outputs/telegram.py#L735-L737)) quiet the `httpx` logger
before any send can occur. This is genuinely effective for the one real entry point
(`python -m src.main`) — **CONFIRMED SOUND in practice**, downgraded to LOW rather than
listed under CONFIRMED SOUND only because the guard is copy-pasted per-module
(`telegram.py`'s demo, `main.py`) instead of being a single reusable
`configure_logging()` call — a future third entry point (e.g. a management CLI) that
forgets to repeat the two lines would silently leak the token to its log stream.
Separately, the exception path `except Exception as exc: logger.warning("Telegram send
error: %s", exc)` ([telegram.py:519-520](src/outputs/telegram.py#L519-L520)) does not
call `resp.raise_for_status()` anywhere on this path, so `httpx.HTTPStatusError`
(whose `str()` *does* embed the full URL) is never raised here — the common
transport-level exceptions (`ConnectError`, `ReadTimeout`, …) do not embed the request
URL in their message. **Report-only recommendation:** factor the two logging lines
into one `configure_logging()` used by every entry point, so the mitigation can't be
forgotten by a future caller.

---

## AWS DEPLOYMENT READINESS

**Context:** §13's Progress Log marks Session 9 (AWS deploy) **⬜ not started**, and
that is exactly what was found — `deploy/` holds only a placeholder `.gitkeep`, and no
AWS documentation exists under `docs/`. The findings below are reported as **open
pre-requisites for Session 9**, not regressions in already-shipped code — except A1/A7,
which are live, verifiable defects in the committed dependency lockfile today,
independent of whether Session 9 has started.

### A1 / A7 — `requirements.txt` pins a vulnerable, stale dependency stack (HIGH)

`python -m pip_audit -r requirements.txt` was run against the exact pinned versions
(not the local environment) and found **9 known vulnerabilities across 3 packages**:

| Package (pinned) | CVE / advisory | Relevance to ATLAS |
|---|---|---|
| `fastapi==0.115.6` → `starlette==0.41.3` | **6 CVEs**, most relevantly: `CVE-2025-62727` (unauthenticated O(n²) `Range`-header CPU-exhaustion DoS against `FileResponse`/`StaticFiles`) and `CVE-2026-48818` (Windows-only: a UNC path resolved by `StaticFiles` triggers an outbound SMB connection that leaks the service account's NTLMv2 credentials) | **Directly reachable.** ATLAS actively mounts `StaticFiles` to serve the dashboard when `dashboard/dist` exists ([api.py:771](src/outputs/api.py#L771)), which it does today. `CVE-2025-62727` needs only one crafted HTTP request, no auth — and because ATLAS is a **single asyncio process** (CLAUDE.md's own architecture), a CPU-pinning DoS on the static route stalls the price WS/rebuild loop/dashboard WS too. `CVE-2026-48818` is Windows-specific — relevant to the *current* Windows dev host, not the planned Linux AWS target, but worth fixing before this box is ever network-reachable |
| `python-dotenv==1.0.1` | `CVE-2026-28684` — symlink-follow file overwrite in `set_key()`/`unset_key()` | Not exploitable as used — see S2/A9 (ATLAS only calls `load_dotenv()`, never `set_key`/`unset_key`) |
| `pytest==8.3.4` | `CVE-2025-71176` — UNIX `/tmp/pytest-of-{user}` race | Dev/test-only surface; not exercised by the running service — see A8 |

**The live dev environment has already moved past all of these** — `pip freeze` on
this machine shows `fastapi 0.136.1` / `starlette 1.0.0` / `httpx 0.28.1` /
`uvicorn 0.46.0` / `websockets 15.0.1` / `python-telegram-bot 22.3`, all newer than
`requirements.txt`'s pins and past every fix version above. That is reassuring for
*this* machine but means **`requirements.txt` no longer describes what's actually been
run/tested** — a fresh `pip install -r requirements.txt` on a new AWS box (the
documented Session-9 install step) would provision the **vulnerable** stack, not the
one the developer has been using. This is a dev/prod-parity gap in the literal sense:
"prod" (a fresh install) and "dev" (this drifted environment) are no longer the same
software.

`dashboard/`'s production JS dependencies (`react`, `react-dom`) were separately
checked with `npm audit --omit=dev`: **0 vulnerabilities.**

**Report-only recommendation:** re-pin `requirements.txt` to the versions already
verified working (or re-run the full test suite against fresh pins), re-run
`pip-audit` in CI on every dependency bump, and split `pytest` into a
`requirements-dev.txt` so production installs don't inherit test-tooling CVEs.

### A2 — No process supervision exists yet (HIGH, pre-Session-9)

`deploy/` contains only `.gitkeep` — there is no `atlas.service` systemd unit, no
Dockerfile/`restart: always`, and no other process manager config committed anywhere
in the repo. (Addendum 7's AWS-sizing section references `deploy/atlas.service` and
"`Restart=always`" as the **recommended** architecture — that file does not yet exist;
worth flagging explicitly so that reference isn't mistaken for confirmation it's already
in place.) As things stand, if `python -m src.main` is started manually (e.g. via SSH
+ `nohup`) on an AWS box today, any crash — including a hypothetical A1 DoS, an
unhandled exception outside the lifespan's own try/except boundaries, or an OOM kill —
leaves ATLAS down until a human notices and restarts it by hand, silently, for as long
as nobody checks. **Report-only recommendation:** author `deploy/atlas.service`
(`Restart=always`, `RestartSec`, `WantedBy=multi-user.target`) before Session 9's
first live deploy — this is squarely in-scope for that session, not a defect in
today's code.

### A3 — No durable logging exists yet (MEDIUM, pre-Session-9)

`main.py`'s only logging configuration is `logging.basicConfig(level=logging.INFO,
format=…)`, which defaults to a `StreamHandler` on stderr
([main.py:39-42](src/main.py#L39-L42)); grep confirms no `FileHandler` /
`RotatingFileHandler` / `TimedRotatingFileHandler` / `logging.config` anywhere in
`src/` or `config/`. Under a plain `nohup`/terminal run, all logs vanish with the
process. Under systemd (once A2 exists), stderr would land in `journald`, which is
durable **only if** `journald`'s persistent storage is configured
(`Storage=persistent` in `journald.conf`) — that is an OS-level setting outside this
repo's control, and nothing in the repo documents or enforces it. **Report-only
recommendation:** either configure `journald` persistence + a retention policy as part
of the Session-9 systemd setup, or ship logs to CloudWatch Logs (`awslogs`/the
CloudWatch agent), so a post-incident log read survives a restart or instance
replacement.

### A4 — No external monitoring/alerting exists yet (MEDIUM, pre-Session-9)

`/api/health` ([api.py:702](src/outputs/api.py#L702)) and the alert log's
`delivered:false` records ([alert_log.py:33-45](src/outputs/alert_log.py#L33-L45)) are
both **pull-only observational surfaces** — nothing in the repo polls either one and
nothing pages/emails/texts the trader. So: (a) if the whole ATLAS process dies, nothing
notifies Arif — he would only find out by opening the dashboard and seeing it
disconnected; (b) if the 06:00 brief fails on both channels (already flagged as
Addendum 2's A4 — "no retry/queue and no proactive failure surface"), the only record
is a `delivered:false` JSONL line nobody is watching. This compounds the earlier
finding rather than duplicating it: Addendum 2's A4 is about the *brief's own*
resilience; this is about the *absence of any watcher* for that failure (or a full
process death) at all. **Report-only recommendation:** a lightweight external
dead-man's-switch — e.g. a CloudWatch alarm on the EC2 instance/process, or a
scheduled Lambda/cron that hits `/api/health` and a second one that confirms the 06:00
brief's `delivered:true` landed in the JSONL by ~06:05 — so a failure surfaces to the
trader without a manual check.

### A5 — Network exposure has no plan yet (MEDIUM, pre-Session-9)

- `API_HOST = "127.0.0.1"` is a hardcoded literal, not env-configurable
  ([settings.py:306](config/settings.py#L306)) — today this correctly keeps the service
  unreachable off-box, which is good for the current dev-only state. But there is no
  documented AWS-facing plan (no reverse proxy, no TLS termination, no
  `API_HOST`-from-env) for when it needs to become reachable from wherever the trader's
  dashboard client actually runs.
- CORS is scoped to two local dev origins only
  ([settings.py:318-321](config/settings.py#L318-L321),
  [api.py:656-660](src/outputs/api.py#L656-L660)) — not `"*"`, which is good practice —
  but is itself hardcoded, so an AWS deployment serving the dashboard from a real
  domain would need this list extended (not currently parameterized by environment).
- **No endpoint requires authentication** — `/`, `/api/state`, `/api/health`, and `/ws`
  are all open reads ([api.py:665-772](src/outputs/api.py#L665-L772)). Per CLAUDE.md
  Rule 1, ATLAS never places trades, so there is genuinely **no control/kill-switch
  endpoint to secure** — the grep for POST/PUT/DELETE routes in `api.py` returns none;
  every route is a read. The residual risk is confidentiality, not trading-safety: if
  `API_HOST` is ever changed to `0.0.0.0` (or an AWS security group is
  misconfigured to expose the port) without adding auth, the trader's live market
  bias/stance becomes a public unauthenticated read, and A1's `StaticFiles` DoS becomes
  remotely triggerable by anyone. **Report-only recommendation:** for Session 9, put
  ATLAS behind a reverse proxy (nginx/Caddy/ALB) terminating TLS, restrict the security
  group to the trader's own IP/VPN, and consider a shared-secret header or basic auth
  on `/api/*`/`/ws` even though the data is advisory-only — cheap insurance for a
  personal system.

### A6 — IAM/security groups: not yet applicable (LOW, informational)

Grep across `src/`, `config/`, and `requirements.txt` for `boto3`, `aws_access`,
`aws_secret`, `cloudwatch`, `secretsmanager` returns **zero matches** — ATLAS does not
call any AWS-native service today, so there is no IAM policy or resource ARN to audit
for least-privilege yet. This becomes relevant only once Session 9 decides how `.env`
itself is provisioned on the instance (a plain gitignored file with restrictive
`chmod 600` permissions vs. AWS Secrets Manager/SSM Parameter Store) — noted here as an
open design question for that session rather than a finding against current code.

### A8 / A9 / A10 / A11 — Supporting notes (LOW/INFO)

- **A8** — `pytest` (with its own CVE, low real-world relevance) ships in the same
  `requirements.txt` as runtime deps rather than a `requirements-dev.txt`
  ([requirements.txt:28](requirements.txt#L28)) — production installs pull in a test
  framework they never run.
- **A9** — `python-dotenv`'s symlink CVE requires `set_key()`/`unset_key()`, which
  ATLAS never calls (grep confirms zero call sites) — cheap to fix by bumping the pin
  regardless, but not a live exposure today.
- **A10** — no `.github/workflows`, no git tags/releases (`git tag` is empty) — a bad
  Session-9 deploy has no scripted rollback; recovery would be "SSH in, `git checkout
  <known-good SHA>`, restart the service" by hand. Worth a documented runbook once A2's
  systemd unit exists.
- **A11** — confirms §13's own "not started" status for completeness: no
  `docs/README_AWS.md` or equivalent exists, so this addendum should not be read as
  implying Session-9 planning is underway — it audits the *current* gap, per the task
  that requested this pass.

---

## Bottom line (Addendum 8)

- **Secrets: clean.** Load path, git history (current tree + full history + all
  branches), and every consumer-facing surface (logs, `/api/state`, `/api/health`,
  dashboard bundle, alert log) were checked and none expose the Telegram token, chat
  id, Discord webhook, or FRED key by value. The one residual note (S3) is a
  duplicated-not-centralized mitigation, already effective today.
- **AWS readiness: as expected for "not started," plus one live defect.** Process
  supervision, durable logging, external monitoring, and a network-exposure/auth plan
  are all correctly reported as **not yet built** rather than broken — that matches
  §13. The one finding that is a **defect in already-committed code, independent of
  Session 9's start date**, is A1/A7: `requirements.txt` pins a `fastapi`/`starlette`
  combination with 6 known CVEs (one an unauthenticated DoS directly reachable through
  ATLAS's own active `StaticFiles` mount), while the actual verified-working
  environment has already silently drifted to safe versions — the lockfile should be
  re-pinned before it is ever used to provision a fresh AWS box.

*End of Addendum 8 — findings only; no code was modified.*
