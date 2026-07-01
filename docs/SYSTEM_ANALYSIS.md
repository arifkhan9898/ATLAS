# ATLAS — System Analysis & Reference Audit

> **Status:** Reference document — describes ATLAS **as-built** at the audit date.
> **Audit date:** 2026-06-27 (Asia/Dhaka). **Scope:** Sessions 0–8 complete; Session 9 (AWS) not started.
> **Author:** Verification + documentation pass. **No code was changed** producing this report.
> This complements [CLAUDE.md](../CLAUDE.md) (the spec / source of truth). Where the
> running system diverges from the spec, this document flags it with ⚠️.

---

## 0. Methodology & Live Snapshot

This report documents **what the system actually does**, verified three ways:

1. **Live run.** `python -m src.main` was confirmed running as a single in-process
   asyncio service on `127.0.0.1:8000` (a fresh launch fails to bind because a healthy
   instance already held the port). Its `/api/state`, `/api/health`, and `/ws`
   endpoints were read to capture real output.
2. **Direct code reading.** Every module's source was read in full and every
   non-trivial claim is cited to a `file:line`.
3. **Multi-agent audit with adversarial verification.** Eight independent analysis
   passes (one per section) produced candidate findings; every candidate **defect**
   was then re-checked by a separate adversarial verifier that defaulted to refuting
   it. Findings that survived are in the Defects list; refuted/expected ones were
   dropped or reclassified as documented limitations.

### Live snapshot used as ground truth

Captured ~16:50 Asia/Dhaka on **Saturday 2026-06-27** (a weekend — note the
GREEN→YELLOW session cap is active throughout):

| Field | Value |
|---|---|
| Service health | `status: "ok"` — uptime ~2h, 1 dashboard client |
| Prices | BTC `$60,411.42` (fresh), PAXG `$4,081.43` (fresh) — neither stale |
| Calendar | `source: "live"` (faireconomy feed) |
| News feeds | **All 10 OK** (CNBC, CNBC-Econ, MarketWatch, Reuters, Investing, Fed, ForexLive, FXStreet, CoinDesk, Cointelegraph) — the historical Reuters 404 is resolved |
| Session | `London Open` / `YELLOW` — "Weekend — thin crypto liquidity, no green windows" |
| News risk | `LOW` — next Tier 1 = US Non-Farm Payrolls, ~8,739 min out |
| BTC bias | `BULLISH 32` — "Above VWAP, negative order flow, +1.8% 24h trend" |
| XAU bias | `NEUTRAL 3` — "negative order flow, Above VWAP, +0.8% 24h trend — no clear lean" |
| Stance | `CAUTIOUS` — "Moderate session, no strong edge" |
| Macro | `dxy: null`, `us10y: null` (deferred enrichment) |
| Alerts | INFO "BTC ATR 0th pct — clean structure" + **WARNING "BREAKING [4/5] Iran says it hits US-linked targets… (Investing)"** — breaking-news pipeline live |
| WebSocket | Full `AtlasState` on connect + ~30s heartbeat (BTC ticked 60411→60383 between two pulls) |
| Dashboard | Served at `/` from the built `dist/`; no `MOCK_STATE` remains |
| Test suite | **257 passed** (`python -m pytest -q`) |

> **Note on `atr_pct`:** despite its name, this field holds an **ATR percentile rank
> (0–100)**, not ATR as a percent of price — it is `compute_atr_percentile(...)` at
> [prices.py:479](../src/collectors/prices.py#L479). The live values (BTC 0.18, XAU
> 3.47) are calm percentile positions, not volatilities. This is referenced
> throughout §2–§4 and matters for the BTC-vs-PAXG threshold analysis in §3.

---


## 1. FEATURE & FUNCTIONALITY INVENTORY

ATLAS is a single-process Python asyncio service that fuses Binance market data, a US economic calendar, and RSS breaking-news into ONE `AtlasState` object, surfaced over HTTP/WebSocket to a React dashboard and (when credentials are set) to Telegram + Discord. It is advisory only — no order placement anywhere ([CLAUDE.md §2](../CLAUDE.md); confirmed: nothing in `src/` touches an exchange order endpoint). What follows documents what each module ACTUALLY does, as verified against the code (not the Progress Log prose).

### 1.1 Module-by-module inventory

#### `src/engine/session.py` — Dhaka session clock + quality (Module 4 / "Session 1")
Pure, synchronous, network-free. Given a Dhaka-aware `datetime` (plus optional news-proximity and ATR-percentile context) it resolves which of the 10 trading windows is current and computes its quality after a deterministic downgrade pipeline: ATR spike (one level down) → weekend cap (GREEN→YELLOW) → news floor (force RED), with the reason naming the single binding constraint ([session.py:163-215](../src/engine/session.py#L163)). Windows are sorted once at import from `SESSION_WINDOWS` ([session.py:90](../src/engine/session.py#L90)); the convention is inclusive-start/exclusive-end with `00:00` as an end meaning 1440 ([session.py:75-85](../src/engine/session.py#L75)).
- INPUTS: `now: datetime`, `next_tier1_minutes: int|None`, `atr_percentile: float|None`; reads `SESSION_WINDOWS`, `ATR_SPIKE_PERCENTILE`, `SESSION_RED_MINUTES`, `DHAKA_TZ`.
- OUTPUTS: `get_session_state()` → dict (`session_name`, `session_quality`, `session_quality_reason`, plus extensions `base_quality`, `is_weekend`, `downgrades_applied`, `minutes_remaining_in_window`, `next_window_name`, `next_window_start`, `dhaka_time`). `get_day_schedule()` → list of 10 window dicts with `display_quality` (weekend-capped) + `status` (done/active/upcoming).
- PUBLIC INTERFACE (verified imports): `get_session_state` (imported by [brain.py:53](../src/engine/brain.py#L53)); `get_day_schedule` (imported by [telegram.py:47](../src/outputs/telegram.py#L47) and [api.py:70](../src/outputs/api.py#L70)).

#### `src/collectors/prices.py` — Binance price collector for BTC + PAXG (Module 2)
Two layers. LAYER A is pure compute: `compute_cvd_delta` enforcing the §2 rule (`is_buyer_maker=True` → `-quantity`) ([prices.py:68-79](../src/collectors/prices.py#L68)), `compute_atr` (simple-mean True Range, not Wilder) ([prices.py:82](../src/collectors/prices.py#L82)), `compute_atr_percentile` (mean-rank 0–100) ([prices.py:110](../src/collectors/prices.py#L110)), `compute_vwap` (rolling ~24h-anchored) ([prices.py:126](../src/collectors/prices.py#L126)), `compute_change_pct`, `build_sparkline`, `retry_delay`. LAYER B is the async `PriceCollector`: REST-seeds 288×5m bars per symbol, opens ONE combined WebSocket (`aggTrade` + `kline_5m` for both symbols), re-seeds on every reconnect with exponential backoff, and runs a per-asset staleness guard on `last_message_time` ([prices.py:294-410](../src/collectors/prices.py#L294)). `snapshot()` lazily recomputes ATR/VWAP/spark and returns the §5 per-asset shape plus extensions `cvd`, `is_stale`, `last_update` ([prices.py:429-493](../src/collectors/prices.py#L429)).
- INPUTS: live Binance REST (`BINANCE_REST_KLINES`) + WS (`BINANCE_WS_BASE`); symbols `BTC_SYMBOL`/`XAU_SYMBOL`.
- OUTPUTS: `snapshot(symbol)` → per-asset dict (price, change_1h, change_24h, atr_pct, vwap, above_vwap, spark, cvd, is_stale, last_update).
- PUBLIC INTERFACE: class `PriceCollector` (`.run()`, `.snapshot()`, `.stop()`, `.symbols`) — instantiated by [api.py lifespan:503](../src/outputs/api.py#L503) and the brain/telegram demos. Layer-A functions are imported by tests, not by other src modules.

#### `src/engine/brain.py` — the synthesizer (Module 5)
The heart. LAYER A pure functions: `compute_asset_bias` blends 4 weighted signals — VWAP position, 1h momentum, 24h trend, and **CVD sign-only** — into a score in [-1,1], strength = round(|score|·100), with a NEUTRAL band ([brain.py:111-173](../src/engine/brain.py#L111)); `compute_news_risk_level` maps Tier-1 minutes to LOW/MEDIUM/HIGH/CRITICAL ([brain.py:224-245](../src/engine/brain.py#L224)); `decide_stance` is the exact §5 priority ladder, first-match-wins ([brain.py:248-341](../src/engine/brain.py#L248)); `build_active_alerts` produces the contextual DANGER/WARNING/SUCCESS/INFO feed with the CPI/PCE divergence note ([brain.py:344-442](../src/engine/brain.py#L344)). LAYER B `build_atlas_state` orchestrates calendar → session → bias → news → stance → alerts into the canonical §5 dict ([brain.py:448-565](../src/engine/brain.py#L448)). BTC's `atr_pct` is the market-volatility proxy for BOTH the session downgrade and the stance ATR rule ([brain.py:476-498](../src/engine/brain.py#L476)).
- INPUTS: `now`, `btc_snapshot`, `xau_snapshot`, optional `dxy`/`us10y` (pass-through). Calls `get_next_tier1_event` (calendar) and `get_session_state` (session).
- OUTPUTS: the full §5 `AtlasState` dict.
- PUBLIC INTERFACE: `build_atlas_state` — imported by [telegram.py:45](../src/outputs/telegram.py#L45) and [api.py:69](../src/outputs/api.py#L69). (Layer-A funcs imported by tests.)

#### `src/collectors/calendar.py` — live calendar + hardcoded fallback (Module 1)
LAYER A pure parse/enrich/merge: `parse_feed_entry` (USD-only filter, ISO+offset → Dhaka-aware, None-safe), `classify_tier` (curated `TIER_1_KEYWORDS`/`TIER_2_KEYWORDS` then feed `raw_impact`), `derive_directional_bias` (the §8 "if hot" encoding — inflation→BTC↓/XAU↑ divergence checked first), `enrich_event` (full events_2026 schema + synthesized `event_id`), `merge_calendars` (week-split: live owns this week, hardcoded is the future fallback) ([calendar.py:124-311](../src/collectors/calendar.py#L124)). LAYER B: module cache seeded to the hardcoded list at import ([calendar.py:320-327](../src/collectors/calendar.py#L320)); `fetch_live_calendar` (httpx, []-on-any-failure) and `refresh_calendar` (sanity gate `CALENDAR_MIN_EVENTS_SANITY` → fallback, else merge → "live") ([calendar.py:330-402](../src/collectors/calendar.py#L330)).
- INPUTS: `CALENDAR_FEED_URL` (Forex Factory weekly JSON), `config/events_2026.py`.
- OUTPUTS: enriched event dicts in the cache; "live"/"fallback" source string.
- PUBLIC INTERFACE: `get_next_tier1_event` ([brain.py:36](../src/engine/brain.py#L36)); `get_events_for_day` ([telegram.py:33](../src/outputs/telegram.py#L33), [api.py:57](../src/outputs/api.py#L57)); `refresh_calendar`, `schedule_calendar_refresh`, `get_calendar_source` (api.py).

#### `src/engine/scorer.py` — pure breaking-news scoring (Module 6a)
Side-effect-free brain for ONE headline: `normalize_headline` (lowercase/strip/stopword-drop), `match_tier_keywords` (TEXT-ONLY tiering on word boundaries, exclusion phrases stripped first), `score_headline` (deterministic 1–5: tier base 4/3/1, ≥2 distinct Tier-1 → 5, sub-`SOURCE_CREDIBILITY_DOCK` source docked one notch — **severity-by-keyword, NOT surprise-magnitude** ([scorer.py:183-206](../src/engine/scorer.py#L183))), `infer_news_direction` (9 ordered §8 themes → BTC/XAU/DXY ([scorer.py:62-114](../src/engine/scorer.py#L62))), `headline_similarity` (Jaccard) + `is_duplicate`.
- INPUTS: a headline string + a source credibility weight.
- OUTPUTS: `{score,tier,matched_keywords}`, `{btc,xau,dxy,theme}`, similarity float / bool.
- PUBLIC INTERFACE: `infer_news_direction`, `is_duplicate`, `normalize_headline`, `score_headline` — all imported by [news.py:52-57](../src/collectors/news.py#L52).

#### `src/collectors/news.py` — breaking-news monitor (Module 3)
LAYER B of the news system. `fetch_feed` (httpx bytes → feedparser, []-on-any-failure, records per-feed `_feed_status`) ([news.py:130-179](../src/collectors/news.py#L130)); `poll_once` (concurrent fetch all feeds, oldest→newest, normalize → dedup vs in-memory store → score+direction → record; **silent-seed** on first pass, **age-guard** > `NEWS_MAX_AGE_MINUTES`, gate `score >= ALERT_SCORE_MIN` → dispatch) ([news.py:199-266](../src/collectors/news.py#L199)); `dispatch_breaking_alert` sends to Telegram AND Discord concurrently ([news.py:272-287](../src/collectors/news.py#L272)); `format_breaking_telegram` renders the §9 Type C HTML with the divergence tag. The recent-store is an in-memory list, TTL `NEWS_DEDUP_TTL_MINUTES`, serving both dedup AND the dashboard read.
- INPUTS: the 10 RSS feeds in `NEWS_FEEDS`.
- OUTPUTS: dispatched alerts (Telegram/Discord); `get_recent_alerts()` for the dashboard; `get_feed_status()` for health.
- PUBLIC INTERFACE: `get_feed_status`, `get_recent_alerts`, `poll_once` — imported by [api.py:63-67](../src/outputs/api.py#L63); `run_monitor` (standalone). Live run confirms all 10 feeds "ok" (the historical Reuters 404 is RESOLVED — the feed list was changed from the single Reuters agency URL to a 10-feed set, [settings.py:119-150](../config/settings.py#L119)).

#### `src/outputs/telegram.py` — Morning Brief (Module 7a)
LAYER A pure formatters: `html_escape`, `derive_day_posture` (event-count → CLEAR/NORMAL/CAUTIOUS/HIGH-ALERT), `compute_blackout_window` ([−`STANDDOWN_MINUTES`, +`POST_EVENT_BLACKOUT_MINUTES`], same-day clamped), `format_event_line`, `format_session_plan`, `format_bias_line`, `format_morning_brief` (full §9 Type A) ([telegram.py:72-373](../src/outputs/telegram.py#L72)). LAYER B: `send_telegram_message` (httpx POST, never raises, no-ops without creds), `generate_and_send_brief` (live snapshots → state → brief → send), `schedule_morning_brief` (APScheduler cron 06:00 Dhaka).
- INPUTS: AtlasState + day schedule + today's events; secrets `TELEGRAM_BOT_TOKEN`/`TELEGRAM_CHAT_ID`.
- OUTPUTS: one HTML Telegram message (Type A only — Types B/C are not built here).
- PUBLIC INTERFACE: `html_escape`, `send_telegram_message` (imported by [news.py:59](../src/collectors/news.py#L59)); `schedule_morning_brief` (imported by [api.py:71](../src/outputs/api.py#L71)). NOTE: §9 Type B (Pre-Event Warning) is NOT implemented anywhere; only Type A (brief) and Type C (breaking) ship.

#### `src/outputs/discord.py` — webhook mirror (Module 7b)
`build_breaking_embed` (pure §9 Type C embed, critical-red for 5/5 else high-orange, "· divergence" tag) ([discord.py:62-90](../src/outputs/discord.py#L62)); `send_discord_alert` (POST embed, never raises, no-ops without `DISCORD_WEBHOOK_URL`); `send_discord_message` (plain-content fallback for future Type A/B mirrors, currently unused by any caller).
- INPUTS: a breaking-news item dict; secret `DISCORD_WEBHOOK_URL`.
- OUTPUTS: a Discord webhook POST.
- PUBLIC INTERFACE: `send_discord_alert` (imported by [news.py:58](../src/collectors/news.py#L58)); `build_breaking_embed` (used by the news demo). `send_discord_message` is dead code so far (no importer).

#### `src/outputs/api.py` + `src/main.py` — FastAPI server + orchestrator (Module 6)
LAYER A pure/in-process helpers: `StateHolder` (single-writer reference swap) ([api.py:108](../src/outputs/api.py#L108)), `ConnectionManager` (broadcast + prune dead clients) ([api.py:135](../src/outputs/api.py#L135)), `assemble_health` (degraded if any price stale OR calendar fallback OR any feed down) ([api.py:178](../src/outputs/api.py#L178)), `merge_breaking_alerts` ([api.py:259](../src/outputs/api.py#L259)), `build_today_events` ([api.py:279](../src/outputs/api.py#L279)), `wait_for_collector_ready` ([api.py:344](../src/outputs/api.py#L344)). LAYER B: the `lifespan` runs the ordered startup (collector → ready-wait → calendar refresh → silent news seed → first state built synchronously → one shared scheduler → news + rebuild loops) and clean shutdown ([api.py:461-554](../src/outputs/api.py#L461)). `_rebuild_loop` is the ONLY writer of AtlasState: every `STATE_REBUILD_SECONDS` it builds a complete new dict, merges breaking alerts, attaches `day_schedule`/`today_events`, swaps into the holder, and broadcasts ([api.py:397-418](../src/outputs/api.py#L397)). Routes: `GET /` (built dashboard or JSON index), `GET /api/state`, `GET /api/health`, `WS /ws`. `main.py` is a thin uvicorn launcher ([main.py:29-58](../src/main.py#L29)).
- INPUTS: all collectors/engine via their sync interfaces; serves on `API_HOST:API_PORT`.
- OUTPUTS: JSON `/api/state` + `/api/health`, WS `/ws` (state on connect + every heartbeat), static dashboard at `/`.
- PUBLIC INTERFACE: `create_app()` / module-level `app` (launched by `main.py` via `"src.outputs.api:app"`).

#### `dashboard/src/` — React cockpit (Module / Session 8)
A Vite + React app (react/react-dom/vite only, inline styles, hand-rolled SVG sparkline — no Tailwind/Recharts). `hooks/useAtlasState.js` owns the WebSocket + connection honesty: open→"live", message→parse/setState, close/error→capped backoff reconnect (`RECONNECT_BASE_MS·2^n ≤ RECONNECT_MAX_MS`, `RECONNECT_MAX_ATTEMPTS` → "disconnected"), and a 1s ticker that flips `isStale` once `secondsSinceUpdate > STALE_THRESHOLD_S` (65s ≈ 2× the 30s beat) even on a silently-dead-but-open socket ([useAtlasState.js:34-141](../dashboard/src/hooks/useAtlasState.js#L34)). `App.jsx` lays out the header, `MacroStrip`, `StanceBar`, two `AssetPanel`s, `NewsRiskMeter`, `SessionTimeline`, `EventTimeline`, `AlertFeed` ([App.jsx:49-208](../dashboard/src/App.jsx#L49)). Honesty is pervasive: `dimmed = status !== "live" || isStale` desaturates the price+bias panels ([App.jsx:44](../dashboard/src/App.jsx#L44)); per-asset `is_stale` badges that panel "STALE" even when the connection is live ([AssetPanel.jsx:46-102](../dashboard/src/components/AssetPanel.jsx#L46)); DXY/US10Y render "—" when null and the mock's invented dominance/Fear&Greed/funding cells were replaced with real CVD/session/news/connection cells ([MacroStrip.jsx:11-37](../dashboard/src/components/MacroStrip.jsx#L11)); the news gauge maps `news_risk_level` to an arc position (no fabricated score) with minutes-to-event in the centre ([NewsRiskMeter.jsx:8-49](../dashboard/src/components/NewsRiskMeter.jsx#L8)).
- INPUTS: `WS /ws` (and `window.location` to derive `WS_URL` in prod, [config.js:10-19](../dashboard/src/config.js#L10)).
- OUTPUTS: the visual cockpit.
- PUBLIC INTERFACE: `useAtlasState()` hook; the served `dist/` consumed by api.py's `StaticFiles` mount.

### 1.2 End-to-end data flow

The whole stack runs in ONE asyncio process; the rebuild loop is the single assembly point.

```
 RAW SOURCES                COLLECTORS (writers of own state)        ENGINE (pure)
 ───────────                ────────────────────────────────        ─────────────
 Binance REST+WS  ───────►  PriceCollector (AssetState)   ──snapshot()──►
   aggTrade/kline_5m          • compute_cvd_delta/atr/vwap                │
                              • staleness guard                          │
                                                                          ▼
 Forex Factory JSON ─────►  calendar cache  ──get_next_tier1_event()──► build_atlas_state()
   (+ events_2026.py)         refresh_calendar / merge      get_session_state() ──►
                                                            compute_asset_bias    │
 10× RSS feeds ──────────►  news monitor (_recent_store)    compute_news_risk     │
   fetch_feed/poll_once       score_headline (Layer A)      decide_stance         │
        │                     dispatch (score>=4)           build_active_alerts   │
        │                                                                          ▼
        │   ┌──────────────── THE SINGLE-WRITER REBUILD LOOP (api.py:_rebuild_loop) ───────────────┐
        │   │ every STATE_REBUILD_SECONDS (30s):                                                   │
        │   │   btc/xau = collector.snapshot()                                                     │
        │   │   state   = build_atlas_state(now, btc, xau, dxy=None, us10y=None)                   │
        └───┼─► state["active_alerts"] = merge_breaking_alerts(state[...], get_recent_alerts())    │
            │   state["day_schedule"]  = get_day_schedule(now)                                     │
            │   state["today_events"]  = build_today_events(get_events_for_day(now), ...)          │
            │   holder.set(state)   ── single atomic reference swap (never mutated in place) ──     │
            │   manager.broadcast(state)                                                           │
            └───────────────────────────────────────────────────────────────────────────────────┘
                          │                                   │
                          ▼                                   ▼
              GET /api/state  (holder.get)         WS /ws broadcast (on connect + every beat)
                          │                                   │
                          ▼                                   ▼
                React dashboard  (useAtlasState)      Telegram + Discord
                  StanceBar / AssetPanel / etc.       (06:00 brief via scheduler;
                                                       breaking alerts via dispatch_breaking_alert)
```

Note the two alert paths: breaking news is dispatched to Telegram/Discord *immediately* inside `poll_once` (real-time), AND surfaced on the dashboard via the rebuild loop's `merge_breaking_alerts` (every 30s). The morning brief is a separate scheduled path (APScheduler cron → `generate_and_send_brief`), not part of the rebuild loop.

### 1.3 Feature status: LIVE | STUBBED | DEFERRED

| Feature | Status | Evidence |
|---|---|---|
| Session clock + quality downgrades | LIVE | [session.py:137-236](../src/engine/session.py#L137); live: "London Open" YELLOW, weekend-capped |
| BTC + PAXG prices / ATR% / VWAP / CVD | LIVE | [prices.py:429-493](../src/collectors/prices.py#L429); live: btc 60411.42, xau 4081.43, not stale |
| Asset bias (4 weighted signals) | LIVE | [brain.py:111-173](../src/engine/brain.py#L111) |
| CVD in bias — **sign only** | LIVE (intentionally reduced) | `flow_sig = _sign(cvd)`, magnitude normalization deferred per-asset ([brain.py:150](../src/engine/brain.py#L150), [brain.py:119-122](../src/engine/brain.py#L119)) |
| Stance ladder + standdown | LIVE | [brain.py:248-341](../src/engine/brain.py#L248); live: CAUTIOUS |
| Live economic calendar + fallback | LIVE | [calendar.py:330-402](../src/collectors/calendar.py#L330); live: `calendar_source` "live" |
| Breaking-news scoring + dual-channel dispatch | LIVE | [news.py:199-287](../src/collectors/news.py#L199); live alert: "BREAKING [4/5] Iran…" |
| Telegram Morning Brief (Type A) | LIVE | [telegram.py:312-444](../src/outputs/telegram.py#L312); creds now present per MEMORY |
| Discord breaking mirror (Type C) | LIVE | [discord.py:62-120](../src/outputs/discord.py#L62) |
| FastAPI /api/state, /api/health, /ws | LIVE | [api.py:607-659](../src/outputs/api.py#L607) |
| React dashboard (one-command serve) | LIVE | [App.jsx](../dashboard/src/App.jsx); served at `GET /` from dist |
| §9 Type B Pre-Event Warning (45-min) | DEFERRED / not built | No formatter or scheduled job exists; only Type A + Type C present |
| Telegram/Discord mirror of Type A/B | STUBBED | `send_discord_message` exists but has no caller ([discord.py:123](../src/outputs/discord.py#L123)) |
| DXY (Yahoo `DX-Y.NYB`) | DEFERRED / never wired | No collector; passed `dxy=None` ([api.py:379](../src/outputs/api.py#L379)); live `dxy` null; UI shows "—" |
| US10Y (FRED `DGS10`) | DEFERRED / never wired | No FRED HTTP call anywhere; `us10y=None`; live `us10y` null |
| FRED API key | LOADED, UNUSED | `FRED_API_KEY = get_secret(...)` ([settings.py:243](../config/settings.py#L243)) but no module reads it |
| XAUUSD via MT5 | NOT USED (by design) | PAXGUSDT proxy is the only gold source ([settings.py:32](../config/settings.py#L32)) |
| News severity-by-surprise-magnitude | DEFERRED | Severity is by-keyword only; no forecast anchor ([scorer.py:193-198](../src/engine/scorer.py#L193)) |
| Calendar surprise-magnitude weighting | DEFERRED | `derive_directional_bias` encodes direction only ([calendar.py:210-213](../src/collectors/calendar.py#L210)) |
| `actual` field on events | RESERVED / unused | Carried additively for future surprise logic ([calendar.py:268-269](../src/collectors/calendar.py#L268)) |
| Multi-tier (Tier 2/3) news risk | DEFERRED | `compute_news_risk_level` is Tier-1-only ([brain.py:233-237](../src/engine/brain.py#L233)) |
| Session-anchored VWAP | DEFERRED | Rolling ~24h VWAP only ([prices.py:126-133](../src/collectors/prices.py#L126)) |
| Persistent news dedup across restart | DEFERRED | In-memory store only ([news.py:27-31](../src/collectors/news.py#L27)) |
| AWS deploy (systemd) | NOT STARTED | Session 9 ([CLAUDE.md §13](../CLAUDE.md)) |


## 2. CALCULATIONS & ALGORITHMS

This section documents every computed value in ATLAS's pure (network-free, clock-free) layer, with the actual formula, the source constants from `config/settings.py`, the exact `file:line`, and any documented known limitation. All four bias weights, all news/session thresholds, and the CVD sign rule are reproduced verbatim from code.

---

### 2.1 CVD — Cumulative Volume Delta (the `is_buyer_maker` rule)

CLAUDE.md §2/§4 declares a hard, never-invert rule: Binance `is_buyer_maker=True` means the **seller** was the aggressor → a **negative** delta. The code encodes this exactly once, in [prices.py:68-79](../src/collectors/prices.py#L68-L79):

```python
def compute_cvd_delta(quantity, is_buyer_maker):
    return -quantity if is_buyer_maker else quantity
```

- `is_buyer_maker=True` (buyer is passive maker → seller aggressive → selling pressure) → `-quantity`.
- `is_buyer_maker=False` (buyer is the aggressor → buying pressure) → `+quantity`.

The running CVD accumulates per-asset on every `aggTrade`. The trade handler reads Binance field `"m"` as `is_buyer_maker` and does `state.cvd += compute_cvd_delta(quantity, is_buyer_maker)`. CVD is **session-anchored** (Option A): `_maybe_roll_session_cvd` resets it to `0.0` at every Dhaka session-window boundary (the CLAUDE.md §7 windows, detected via `session.current_window_name`), so it measures net aggressive order flow *within the current window* rather than an unbounded sum since process start. Within a window it oscillates (rises on net buying, falls on net selling); a REST re-seed on reconnect does **not** reset it (the anchor is the session clock, not the seed). Gate with `CVD_SESSION_ANCHOR` (default `True`; `False` = legacy accumulate-forever).

| Property | Value | Source |
|---|---|---|
| Sign rule | `True` → `-qty`, `False` → `+qty` | `compute_cvd_delta` |
| Accumulation | running sum on every aggTrade | `_on_trade` |
| Reset behaviour | session-anchored — reset to 0 at each Dhaka §7 window boundary (Option A); survives re-seed within a window | `_maybe_roll_session_cvd`, `CVD_SESSION_ANCHOR` |

**KNOWN LIMITATION — CVD is sign-only downstream.** The bias engine consumes only `sign(cvd)`, never magnitude (see §2.6), because BTC and PAXG CVD scales differ ~20×. Session-anchoring (Option A) bounds CVD to the current window and makes the snapshot magnitude a readable per-window figure, but the cross-asset scale gap keeps the bias sign-only.

**KNOWN LIMITATION — CVD undercounts across a WS reconnect.** aggTrades have no REST backfill, so trades printing during a WebSocket outage are permanently missing from the running sum. If the outage does not cross a session-window boundary (so `_maybe_roll_session_cvd` doesn't zero it), post-reconnect CVD = pre-outage partial sum + post-reconnect trades — an undercount of the current window's true flow. Impact is bounded (the §2 sign rule is never inverted; the bias uses sign-only behind a per-asset magnitude floor) and it self-heals at the next window roll. Intentionally left as-is: the only "repair" — resetting CVD on reconnect — would discard valid pre-outage flow, which is strictly worse.

---

### 2.2 ATR — Average True Range, period, and percentile rank

**True Range / ATR** ([prices.py:82-107](../src/collectors/prices.py#L82-L107)). Classic simple-mean ATR (NOT Wilder's smoothing), over `ATR_PERIOD = 14` candles ([settings.py:95](../config/settings.py#L95)):

```
TR_i = max(high_i - low_i, |high_i - prev_close|, |low_i - prev_close|)
ATR  = mean( last `period` of TR_1 .. TR_{n-1} )
```

TRs are computed for candles `1..n-1` (the first candle has no predecessor). With fewer than `period` TRs available, every available TR is averaged (graceful startup). Returns `0.0` when fewer than two candles exist.

**ATR percentile (mean-rank)** ([prices.py:110-123](../src/collectors/prices.py#L110-L123)). The current ATR is ranked against a trailing ATR distribution using the "mean rank" convention — values strictly below count fully, ties count half:

```
atr_pct = (count(v < current) + 0.5 * count(v == current)) / n * 100
```

So a value above the whole series → 100, below all → 0, the median → ~50. Empty series → `0.0` (treated as calm, never spuriously triggers a volatility downgrade).

**The distribution** is built by `_rolling_atr_series` ([prices.py:178-189](../src/collectors/prices.py#L178-L189)): it slides a `(period+1)`-candle window across the full held history (`KLINE_SEED_LIMIT = 288` 5m bars ≈ 24h, [settings.py:94](../config/settings.py#L94)), producing one ATR per window position. The snapshot wires it together at [prices.py:478-479](../src/collectors/prices.py#L478-L479): `atr_pct = compute_atr_percentile(compute_atr(klines, 14), _rolling_atr_series(klines, 14))`. The percentile is recomputed lazily on every `snapshot()` call.

| Property | Value | Source |
|---|---|---|
| Method | simple-mean TR (not Wilder) | [prices.py:82](../src/collectors/prices.py#L82) |
| `ATR_PERIOD` | `14` | [settings.py:95](../config/settings.py#L95) |
| Percentile convention | mean-rank (below + 0.5·ties)/n·100 | [prices.py:121-123](../src/collectors/prices.py#L121) |
| Distribution window | rolling over ~24h (288 bars) | [prices.py:186](../src/collectors/prices.py#L186) |

> WARNING: `atr_pct` in the AtlasState is a **percentile rank (0–100)**, NOT a percent-of-price. The §5 schema names the field `atr_pct` and the live `/api/state` ground truth reports `btc.atr_pct` 0.18 and `xau.atr_pct` 3.47 as if they were percent-of-price, but a fresh live pull during this audit returned `btc.atr_pct = 23.9` and `xau.atr_pct = 31.4` — i.e. percentile ranks. The field is a percentile rank; the small ground-truth values were simply low ranks at that moment. Consumers (session downgrade, stance, alerts) all correctly compare it against `ATR_SPIKE_PERCENTILE = 80` as a percentile.

---

### 2.3 VWAP — typical-price × volume, anchoring, and `above_vwap`

VWAP ([prices.py:126-145](../src/collectors/prices.py#L126-L145)):

```
typical_i = (high_i + low_i + close_i) / 3
VWAP = Σ(typical_i * volume_i) / Σ(volume_i)
```

Returns `0.0` when there are no candles or zero total volume (divide-by-zero guard).

**Anchoring: rolling, NOT session-anchored.** VWAP is computed over the entire held kline deque, which is a bounded rolling window of `KLINE_SEED_LIMIT = 288` 5m bars (~24h). So it is effectively a **rolling 24h-anchored VWAP**, sliding continuously as new candles push old ones off the deque's `maxlen` ([prices.py:254](../src/collectors/prices.py#L254)).

**`above_vwap`** ([prices.py:488](../src/collectors/prices.py#L488)): `current > vwap`, where `current` is the live last trade price (falling back to the latest candle close if no trade has printed, [prices.py:467](../src/collectors/prices.py#L467)).

**KNOWN LIMITATION (documented in code, [prices.py:130-133](../src/collectors/prices.py#L130-L133)):** a true session-anchored VWAP (reset at the Dhaka session open) is an explicit later refinement. The current rolling 24h VWAP does not reset at session boundaries, so it lags a genuine intraday session VWAP.

---

### 2.4 change_1h / change_24h — reference-candle math

Generic percent change ([prices.py:148-155](../src/collectors/prices.py#L148-L155)): `(current - reference) / reference * 100`, with a divide-by-zero guard (`reference == 0 → 0.0`).

The references differ ([prices.py:469-476](../src/collectors/prices.py#L469-L476)):

| Metric | Reference candle | Detail |
|---|---|---|
| `change_1h` | **close** 12 bars back (`_BARS_PER_HOUR = 12` × 5m = 1h, [prices.py:62](../src/collectors/prices.py#L62)) | falls back to oldest held close if `< 13` candles held |
| `change_24h` | **open** of the oldest held candle (`klines[0]["open"]`, ~24h ago) | uses OPEN, not close |

Note the asymmetry: `change_1h` references a **close**, `change_24h` references an **open**. `current` is the live last price (or latest close).

---

### 2.5 Sparkline & reconnect backoff (supporting pure funcs)

- **Sparkline** ([prices.py:158-165](../src/collectors/prices.py#L158-L165)): last `SPARK_POINTS = 10` ([settings.py:96](../config/settings.py#L96)) closes, oldest→newest (`[k["close"] for k in klines[-n:]]`).
- **Backoff** ([prices.py:168-174](../src/collectors/prices.py#L168-L174)): `retry_delay = min(cap, base * 2**attempt)` with `WS_BACKOFF_BASE = 1.0`, `WS_BACKOFF_MAX = 60.0` ([settings.py:99-100](../config/settings.py#L99-L100)).
- **Staleness** ([prices.py:442-445](../src/collectors/prices.py#L442-L445)): `is_stale` if no message within `STALE_SECONDS = 30` ([settings.py:97](../config/settings.py#L97)); any message (trade OR kline) refreshes `last_message_time` ([prices.py:408](../src/collectors/prices.py#L408)).

---

### 2.6 Bias engine — 4-signal weighted blend

`compute_asset_bias` ([brain.py:111-173](../src/engine/brain.py#L111-L173)) blends four signals, each normalised to a "full ±1 vote" then clamped to `[-1, +1]` ([brain.py:91-93](../src/engine/brain.py#L91)):

| Signal | Raw input | Normaliser (full ±1 vote) | Weight | Code |
|---|---|---|---|---|
| VWAP position | `(price-vwap)/vwap*100` | `BIAS_VWAP_FULL_PCT = 1.0`% | `BIAS_WEIGHT_VWAP = 0.35` | [brain.py:140-144](../src/engine/brain.py#L140) |
| 1h momentum | `change_1h` (already %) | `BIAS_MOMENTUM_FULL_PCT = 1.0`% | `BIAS_WEIGHT_MOMENTUM = 0.25` | [brain.py:146](../src/engine/brain.py#L146) |
| 24h trend | `change_24h` (already %) | `BIAS_TREND_FULL_PCT = 3.0`% | `BIAS_WEIGHT_TREND = 0.25` | [brain.py:148](../src/engine/brain.py#L148) |
| Order flow | `sign(cvd)` ∈ {-1,0,+1} | (already ±1) | `BIAS_WEIGHT_CVD = 0.15` | [brain.py:150](../src/engine/brain.py#L150) |

Weights from [settings.py:68-71](../config/settings.py#L68-L71); normalisers from [settings.py:73-75](../config/settings.py#L73). The weights total `0.35+0.25+0.25+0.15 = 1.0`, so since each clamped signal ∈ [-1,1] the score is guaranteed ∈ [-1,1]:

```
score = 0.35*vwap_sig + 0.25*mom_sig + 0.25*trend_sig + 0.15*flow_sig    # [brain.py:152-157]
strength = round(|score| * 100)                                          # [brain.py:158]
```

**Label decision** ([brain.py:160-165](../src/engine/brain.py#L160)):
- `strength < BIAS_NEUTRAL_BAND` (`20`, [settings.py:76](../config/settings.py#L76)) → `NEUTRAL`
- else `score > 0` → `BULLISH`, else `BEARISH`

**Reason string** (`_bias_reason`, [brain.py:176-221](../src/engine/brain.py#L176)): each signal contributes a fragment only if non-flat (`|sig| >= _SIGNAL_FLAT_EPS = 0.05`, [brain.py:60](../src/engine/brain.py#L60)). Fragments are ranked by **absolute weighted contribution** (`weight * |sig|`) descending, and the top 3 are joined with commas ([brain.py:213-216](../src/engine/brain.py#L213)). VWAP renders "Above/Below VWAP", momentum/trend render the signed percent, flow renders "positive/negative order flow". A NEUTRAL bias appends "— no clear lean"; a stale snapshot appends "(last known — data stale)" **last** so `endswith()` detection works ([brain.py:217-220](../src/engine/brain.py#L217)).

Live verification (audit pull): `btc_bias BULLISH 26 | "Above VWAP, negative order flow, +1.3% 24h trend (last known — data stale)"` — note the divergent driver "negative order flow" (sign-only CVD vote) outranks the +1.3% 24h trend because `0.15*1.0 = 0.15` exceeded `0.25*(1.3/3.0) ≈ 0.108`, confirming the contribution-ranking logic.

**KNOWN LIMITATION — CVD sign-only (documented [brain.py:119-122](../src/engine/brain.py#L119)).** Because PAXG trades far less than BTC, the CVD *scale* differs by an order of magnitude (live: BTC cvd ~73, XAU cvd ~3.7), so v1 uses only the sign of CVD, contributing a fixed ±0.15 to the score regardless of order-flow magnitude. Per-asset CVD distribution normalisation is deferred. See §2 Tuning notes — this fixed-weight sign vote is identical for both assets despite their ~20× CVD-magnitude gap.

---

### 2.7 News risk level

`compute_news_risk_level(minutes, tier)` ([brain.py:224-245](../src/engine/brain.py#L224)) maps proximity to the next **Tier 1** event onto a risk level. A non-Tier-1 tier or `minutes is None` → `LOW`:

| Condition | Level | Constant |
|---|---|---|
| `minutes <= 30` | `CRITICAL` | `STANDDOWN_MINUTES = 30` ([settings.py:55](../config/settings.py#L55)) |
| `minutes <= 90` | `HIGH` | `CAUTION_MINUTES = 90` ([settings.py:56](../config/settings.py#L56)) |
| `minutes <= 240` | `MEDIUM` | `NEWS_MEDIUM_MINUTES = 240` ([settings.py:58](../config/settings.py#L58)) |
| else / None / not Tier 1 | `LOW` | — |

**KNOWN LIMITATION (documented [brain.py:233-235](../src/engine/brain.py#L233)):** only Tier 1 events are surfaced this session (via `get_next_tier1_event`). Tier 2/3 events never raise the news risk level; multi-tier scaling is a future refinement.

---

### 2.8 News scoring — tier base × keyword × source credibility → 1..5

`score_headline(text, source_weight)` ([scorer.py:183-206](../src/engine/scorer.py#L183)):

```
tier, matched = match_tier_keywords(text)         # TEXT-ONLY, word-boundary, exclusions stripped first
base = {1: 4, 2: 3, 3: 1}[tier]                    # _TIER_BASE_SCORE  [scorer.py:49]
if tier == 1 and len(set(matched)) >= 2: base = 5  # compounding: 2+ distinct Tier-1 catalysts → max
if source_weight < SOURCE_CREDIBILITY_DOCK (0.8): base = max(1, base - 1)   # low-credibility dock
score = max(1, min(5, base))
```

- Base scores `{1:4, 2:3, 3:1}` ([scorer.py:49](../src/engine/scorer.py#L49)).
- **Compounding rule:** ≥2 *distinct* Tier-1 keywords in one headline → `base = 5` ([scorer.py:201-202](../src/engine/scorer.py#L201)).
- **Credibility dock:** `source_weight < SOURCE_CREDIBILITY_DOCK = 0.8` ([settings.py:156](../config/settings.py#L156)) → drop one notch (floored at 1) ([scorer.py:203-204](../src/engine/scorer.py#L203)). Of the 10 feeds, only Cointelegraph (`0.8` — NOT below 0.8, so not docked) and any sub-0.8 source would be affected; CoinDesk is `0.85`. **No current feed is below 0.8**, so the dock is presently inert.
- Alert gate: `ALERT_SCORE_MIN = 4` ([settings.py:82](../config/settings.py#L82)) — only score ≥ 4 dispatches.

**Tier classification** (`match_tier_keywords`, [scorer.py:161-177](../src/engine/scorer.py#L161)) is TEXT-ONLY (no feed `raw_impact`, unlike `calendar.classify_tier`). It strips `NEWS_KEYWORD_EXCLUSIONS` phrases first ([settings.py:171-176](../config/settings.py#L171)) so "war" in "price war" cannot fire, then matches `TIER_1_KEYWORDS` / `TIER_2_KEYWORDS` ([settings.py:207-216](../config/settings.py#L207)) on word boundaries (`\b`). No Tier-1/2 match → `(3, [])` (Tier-3 keywords are deliberately not surfaced).

**KNOWN LIMITATION (documented [scorer.py:193-197](../src/engine/scorer.py#L193)):** severity-BY-KEYWORD, not surprise-magnitude. A breaking headline has no forecast anchor, so the score grades *which keywords fired*, never *how much* a number beat expectations. Surprise weighting awaits a structured-data join.

---

### 2.9 News direction — §8 theme map, FIRST-match precedence

`infer_news_direction(text)` ([scorer.py:209-226](../src/engine/scorer.py#L209)) strips exclusions, then iterates `_NEWS_THEMES` ([scorer.py:62-114](../src/engine/scorer.py#L62)) and returns the **first** theme with any word-boundary keyword hit. No match → all `mixed`, theme `"general"`. The ORDER is the precedence (the §8 divergence encoding):

| # | Theme | BTC | XAU | DXY | Precedence note |
|---|---|---|---|---|---|
| 1 | rate cut | bullish | bullish | bearish | |
| 2 | rate hike | bearish | bearish | bullish | |
| 3 | hot inflation | **bearish** | **bullish** | bullish | THE §8 divergence (BTC↓ / gold↑) |
| 4 | hack | bearish | bullish | mixed | |
| 5 | ETF approval | bullish | mixed | mixed | |
| 6 | ETF denial | bearish | mixed | mixed | |
| 7 | tariffs / trade war | bullish | bullish | mixed | ranked **above** war so "trade war" → tariffs |
| 8 | ceasefire | mixed | bearish | mixed | ranked **above** war so "ceasefire in the war" → de-escalation |
| 9 | geopolitical (war/attack/strike) | mixed | bullish | bullish | generic kinetic conflict |

The ordering of themes 7→8→9 is deliberate so compound-word containment ("trade war", "ceasefire in the war" both contain "war") resolves to the correct theme. The hot-inflation row is the single most exploitable §8 pattern (BTC down WHILE gold up); whether BTC and XAU oppose is left for the formatter to read off the returned directions.

---

### 2.10 Stance — the §5 priority ladder

`decide_stance(...)` ([brain.py:248-341](../src/engine/brain.py#L248)) resolves the single overall stance, first-match-wins, naming the binding rule:

| # | Rule | Threshold | Result | Code |
|---|---|---|---|---|
| 1 | Tier 1 ≤ `STANDDOWN_MINUTES` | `30` | STANDDOWN | [brain.py:272](../src/engine/brain.py#L272) |
| 2 | `session_quality == "RED"` | — | STANDDOWN | [brain.py:282](../src/engine/brain.py#L282) |
| 3 | Tier 1 ≤ `CAUTION_MINUTES` | `90` | CAUTIOUS | [brain.py:289](../src/engine/brain.py#L289) |
| 4 | `atr_percentile > ATR_SPIKE_PERCENTILE` | `80` | CAUTIOUS | [brain.py:299](../src/engine/brain.py#L299) |
| 5 | `any_stale` | — | CAUTIOUS (blocks AGGRESSIVE, never standdowns alone) | [brain.py:310](../src/engine/brain.py#L310) |
| 6 | `GREEN` AND `max(strength) > BIAS_STRONG` | `60` | AGGRESSIVE (names the asset) | [brain.py:317](../src/engine/brain.py#L317) |
| 7 | else | — | CAUTIOUS | [brain.py:334-341](../src/engine/brain.py#L334) |

Thresholds: `STANDDOWN_MINUTES = 30`, `CAUTION_MINUTES = 90` ([settings.py:55-56](../config/settings.py#L55)), `ATR_SPIKE_PERCENTILE = 80` ([settings.py:79](../config/settings.py#L79)), `BIAS_STRONG = 60` ([settings.py:62](../config/settings.py#L62)).

The AGGRESSIVE branch (rule 6) uses strict `> BIAS_STRONG` and names BTC, XAU, or both. Rule 5 (stale) deliberately downgrades to CAUTIOUS but never escalates to STANDDOWN — "a quiet feed is not a market emergency" ([brain.py:308-309](../src/engine/brain.py#L308)). Live verification: with both snapshots stale, the audit pull returned `stance CAUTIOUS | "Price data stale — can't confirm bias, trade cautiously"` (rule 5 firing).

> Note on rule 4: the stance uses `btc_atr_pct` (BTC's percentile) as the market-volatility proxy for BOTH assets ([brain.py:476-498](../src/engine/brain.py#L476)). XAU/PAXG's much higher and noisier ATR percentile never directly drives the stance — see Tuning.

---

### 2.11 Session quality — base + downgrade pipeline (exact order)

`get_session_state(...)` ([session.py:137-236](../src/engine/session.py#L137)) looks up the window base quality from `SESSION_WINDOWS` ([settings.py:38-49](../config/settings.py#L38)), then applies downgrades in this **exact order** ([session.py:163-201](../src/engine/session.py#L163)):

```
level = base_quality   # GREEN=2, YELLOW=1, RED=0   [session.py:41]

1. ATR spike   : if atr_percentile > ATR_SPIKE_PERCENTILE(80) → level = max(0, level-1)   [session.py:171-179]
2. Weekend cap : if Sat/Sun → level = min(level, YELLOW=1)                                  [session.py:182-190]
3. News floor  : if next_tier1_minutes <= SESSION_RED_MINUTES(45) → level = 0 (RED, hard)   [session.py:192-200]
```

Order: **ATR → weekend → news floor**. The news floor is last and authoritative (it can force RED even on an already-RED window, and is recorded as a downgrade only when `level != 0`). Constants: `ATR_SPIKE_PERCENTILE = 80` ([settings.py:79](../config/settings.py#L79)), `SESSION_RED_MINUTES = 45` ([settings.py:57](../config/settings.py#L57)).

**Reason precedence** ([session.py:208-215](../src/engine/session.py#L208)) mirrors authority — news floor > effective ATR drop > effective weekend cap > the window's base description. So the *binding* constraint is named even when several modifiers are present.

The window-tiling table ([settings.py:38-49](../config/settings.py#L38)) uses inclusive-start/exclusive-end (`start <= t < end`), and `NY Close` 23:00–00:00 treats end "00:00" as 1440 ([session.py:83-85](../src/engine/session.py#L83)) so every minute maps to exactly one window.

`get_day_schedule` ([session.py:239-285](../src/engine/session.py#L239)) applies ONLY the weekend cap (no live news/ATR) to produce `display_quality` for the static dashboard timeline.

Live verification: Saturday audit returned `session "London/NY Overlap" YELLOW` (base GREEN → weekend-capped to YELLOW), matching the ground-truth "Weekend - thin crypto liquidity, no green windows" reason.

---

### 2.12 Dedup — Jaccard similarity

`headline_similarity(a_norm, b_norm)` ([scorer.py:232-243](../src/engine/scorer.py#L232)) is Jaccard over normalised token SETS:

```
similarity = |A ∩ B| / |A ∪ B|       (two empty strings → 0.0, never collapse empties)
```

Inputs come from `normalize_headline` ([scorer.py:120-131](../src/engine/scorer.py#L120)): lowercase, punctuation → whitespace (`[^a-z0-9\s]`), split, drop `NEWS_STOPWORDS` ([settings.py:160-165](../config/settings.py#L160)). `is_duplicate(new, recent)` ([scorer.py:246-255](../src/engine/scorer.py#L246)) returns True if similarity to ANY recent headline ≥ `DEDUP_SIMILARITY_THRESHOLD = 0.6` ([settings.py:155](../config/settings.py#L155)). The dedup memory window is `NEWS_DEDUP_TTL_MINUTES = 180` ([settings.py:152](../config/settings.py#L152)).

---

### 2.13 Summary of all tuning constants used in calculations

| Constant | Value | Used by | Source |
|---|---|---|---|
| `ATR_PERIOD` | 14 | ATR | [settings.py:95](../config/settings.py#L95) |
| `KLINE_SEED_LIMIT` | 288 | VWAP/ATR window | [settings.py:94](../config/settings.py#L94) |
| `SPARK_POINTS` | 10 | sparkline | [settings.py:96](../config/settings.py#L96) |
| `STALE_SECONDS` | 30 | staleness | [settings.py:97](../config/settings.py#L97) |
| `BIAS_WEIGHT_VWAP/MOMENTUM/TREND/CVD` | 0.35/0.25/0.25/0.15 | bias | [settings.py:68-71](../config/settings.py#L68) |
| `BIAS_VWAP/MOMENTUM/TREND_FULL_PCT` | 1.0/1.0/3.0 | bias normalisers | [settings.py:73-75](../config/settings.py#L73) |
| `BIAS_NEUTRAL_BAND` | 20 | bias label | [settings.py:76](../config/settings.py#L76) |
| `BIAS_STRONG` | 60 | stance rule 6 | [settings.py:62](../config/settings.py#L62) |
| `STANDDOWN_MINUTES` | 30 | stance/news | [settings.py:55](../config/settings.py#L55) |
| `CAUTION_MINUTES` | 90 | stance/news | [settings.py:56](../config/settings.py#L56) |
| `SESSION_RED_MINUTES` | 45 | session news floor | [settings.py:57](../config/settings.py#L57) |
| `NEWS_MEDIUM_MINUTES` | 240 | news risk | [settings.py:58](../config/settings.py#L58) |
| `ATR_SPIKE_PERCENTILE` | 80 | session/stance | [settings.py:79](../config/settings.py#L79) |
| `ALERT_SCORE_MIN` | 4 | news gate | [settings.py:82](../config/settings.py#L82) |
| `SOURCE_CREDIBILITY_DOCK` | 0.8 | news score | [settings.py:156](../config/settings.py#L156) |
| `DEDUP_SIMILARITY_THRESHOLD` | 0.6 | dedup | [settings.py:155](../config/settings.py#L155) |


## 3. PARAMETERS & THRESHOLDS (BTC vs PAXG)

All tunable constants for ATLAS live in a single file, `config/settings.py`, in
keeping with the §11 "no magic numbers" rule. This section extracts every constant,
maps it to the module(s) that actually read it (verified by grepping `src/`), and
then drills into the project's central tuning question: **which thresholds are
shared between BTCUSDT and PAXGUSDT, and where is that sharing wrong?**

A foundational nuance, verified in code, governs the whole analysis: the per-asset
`atr_pct` field is **not** a raw candle-range percentage — it is a *percentile rank*
(0–100, mean-rank convention) of the current ATR within that asset's own trailing
ATR series ([prices.py:110](../src/collectors/prices.py#L110), consumed at
[prices.py:479](../src/collectors/prices.py#L479)). The live-run values (BTC 0.18,
XAU 3.47) are therefore *percentile positions*, not volatilities, and both assets
were simply sitting at the calm end of their own distributions. This matters because
`ATR_SPIKE_PERCENTILE` is already self-normalising per asset (see the BTC-vs-PAXG
sub-section).

### 3.1 Master constant table

Symbols / timezone:

| Constant | Value | Controls | Read by |
|---|---|---|---|
| `DHAKA_TZ` | `"Asia/Dhaka"` | Display timezone (internal storage stays UTC, §2) | session.py, brain.py, prices.py, calendar.py, news.py, telegram.py, api.py |
| `BTC_SYMBOL` | `"BTCUSDT"` | BTC Binance symbol | prices.py, brain.py, telegram.py, api.py |
| `XAU_SYMBOL` | `"PAXGUSDT"` | XAU proxy symbol (§2) | prices.py, brain.py, telegram.py, api.py |

Session timing:

| Constant | Value | Controls | Read by |
|---|---|---|---|
| `SESSION_WINDOWS` | 10 windows (see §7) | Window name → (start, end, base quality) | [session.py:93](../src/engine/session.py#L93), [session.py:274](../src/engine/session.py#L274) |
| `SESSION_QUALITIES` | `("GREEN","YELLOW","RED")` | Valid quality enum (validation) | *(declared; no `src/` reader found — used in tests only)* |
| `MORNING_BRIEF_HOUR` | `6` | Daily brief cron hour (Dhaka) | [telegram.py:326](../src/outputs/telegram.py#L326), [telegram.py:467](../src/outputs/telegram.py#L467) |
| `MORNING_BRIEF_MINUTE` | `0` | Daily brief cron minute | [telegram.py:326](../src/outputs/telegram.py#L326), [telegram.py:467](../src/outputs/telegram.py#L467) |

News timing windows (minutes):

| Constant | Value | Controls | Read by |
|---|---|---|---|
| `STANDDOWN_MINUTES` | `30` | Tier 1 within → STANDDOWN; also CRITICAL news level; pre-event blackout start | [brain.py:239](../src/engine/brain.py#L239), [brain.py:272](../src/engine/brain.py#L272), [brain.py:392](../src/engine/brain.py#L392), [telegram.py:181](../src/outputs/telegram.py#L181) |
| `CAUTION_MINUTES` | `90` | Tier 1 within → CAUTIOUS; also HIGH news level; alert standdown-time math | [brain.py:241](../src/engine/brain.py#L241), [brain.py:289](../src/engine/brain.py#L289), [brain.py:391](../src/engine/brain.py#L391) |
| `SESSION_RED_MINUTES` | `45` | Tier 1 within → force session quality RED | [session.py:171](../src/engine/session.py#L171), [session.py:193](../src/engine/session.py#L193) |
| `NEWS_MEDIUM_MINUTES` | `240` | Tier 1 within → news_risk_level MEDIUM | [brain.py:243](../src/engine/brain.py#L243) |
| `POST_EVENT_BLACKOUT_MINUTES` | `30` | Blackout extends this long AFTER an event | [telegram.py:182](../src/outputs/telegram.py#L182) |

Bias weights / thresholds:

| Constant | Value | Controls | Read by |
|---|---|---|---|
| `BIAS_STRONG` | `60` | Strength strictly above → actionable/strong lean (drives AGGRESSIVE) | [brain.py:317](../src/engine/brain.py#L317)–[brain.py:337](../src/engine/brain.py#L337) |
| `BIAS_WEIGHT_VWAP` | `0.35` | Weight of VWAP-position signal | [brain.py:153](../src/engine/brain.py#L153), [brain.py:197](../src/engine/brain.py#L197) |
| `BIAS_WEIGHT_MOMENTUM` | `0.25` | Weight of 1h-momentum signal | [brain.py:154](../src/engine/brain.py#L154), [brain.py:202](../src/engine/brain.py#L202) |
| `BIAS_WEIGHT_TREND` | `0.25` | Weight of 24h-trend signal | [brain.py:155](../src/engine/brain.py#L155), [brain.py:206](../src/engine/brain.py#L206) |
| `BIAS_WEIGHT_CVD` | `0.15` | Weight of order-flow (CVD sign) signal | [brain.py:156](../src/engine/brain.py#L156), [brain.py:210](../src/engine/brain.py#L210) |
| `BIAS_VWAP_FULL_PCT` | `1.0` | % away from VWAP that counts as a full ±1 vote | [brain.py:142](../src/engine/brain.py#L142) |
| `BIAS_MOMENTUM_FULL_PCT` | `1.0` | 1h % change that counts as a full ±1 vote | [brain.py:146](../src/engine/brain.py#L146) |
| `BIAS_TREND_FULL_PCT` | `3.0` | 24h % change that counts as a full ±1 vote | [brain.py:148](../src/engine/brain.py#L148) |
| `BIAS_NEUTRAL_BAND` | `20` | Strength strictly below → NEUTRAL | [brain.py:160](../src/engine/brain.py#L160) |

ATR / volatility:

| Constant | Value | Controls | Read by |
|---|---|---|---|
| `ATR_SPIKE_PERCENTILE` | `80` | ATR percentile above → volatility downgrade / CAUTIOUS | [session.py:171](../src/engine/session.py#L171), [brain.py:299](../src/engine/brain.py#L299), [brain.py:404](../src/engine/brain.py#L404) |
| `ATR_PERIOD` | `14` | True-Range ATR lookback (candles) | [prices.py:478](../src/collectors/prices.py#L478)–[prices.py:479](../src/collectors/prices.py#L479) |

News scoring / dedup:

| Constant | Value | Controls | Read by |
|---|---|---|---|
| `ALERT_SCORE_MIN` | `4` | Score ≥ this (of 5) → Telegram + Discord alert | [news.py:261](../src/collectors/news.py#L261) |
| `DEDUP_SIMILARITY_THRESHOLD` | `0.6` | Jaccard ≥ this → same story (one alert) | [scorer.py:253](../src/engine/scorer.py#L253) |
| `SOURCE_CREDIBILITY_DOCK` | `0.8` | Source weight < this docks score one notch | [scorer.py:203](../src/engine/scorer.py#L203) |
| `NEWS_STOPWORDS` | ~45 words | Dropped in dedup normalisation only | [scorer.py:130](../src/engine/scorer.py#L130) |
| `NEWS_KEYWORD_EXCLUSIONS` | 4 trigger→phrases | False-positive guard (strip before tiering) | [scorer.py:141](../src/engine/scorer.py#L141) |
| `TIER_1_KEYWORDS` | 18 keywords | Tier-1 match (substring=calendar, word-boundary=scorer) | [calendar.py:190](../src/collectors/calendar.py#L190), [scorer.py:171](../src/engine/scorer.py#L171) |
| `TIER_2_KEYWORDS` | 9 keywords | Tier-2 match | [calendar.py:192](../src/collectors/calendar.py#L192), [scorer.py:174](../src/engine/scorer.py#L174) |
| `TIER_3_KEYWORDS` | 8 keywords | Tier-3 match | *(declared; no `src/` reader found — scorer.py reads only Tier 1/2)* |

Breaking-news monitor:

| Constant | Value | Controls | Read by |
|---|---|---|---|
| `NEWS_FEEDS` | 10 (name,url,weight) | RSS sources scanned | [news.py:85](../src/collectors/news.py#L85), [news.py:218](../src/collectors/news.py#L218) |
| `NEWS_POLL_SECONDS` | `120` | Monitor loop cadence | [news.py:348](../src/collectors/news.py#L348), [api.py:430](../src/outputs/api.py#L430) |
| `NEWS_DEDUP_TTL_MINUTES` | `180` | Recent-store retention = dedup memory window | [news.py:187](../src/collectors/news.py#L187) |
| `NEWS_MAX_AGE_MINUTES` | `60` | Headlines older than this are seeded, never alerted | [news.py:257](../src/collectors/news.py#L257) |
| `NEWS_FETCH_TIMEOUT` | `10` | httpx per-feed GET timeout (s) | [news.py:147](../src/collectors/news.py#L147) |

Price collector:

| Constant | Value | Controls | Read by |
|---|---|---|---|
| `KLINE_SEED_LIMIT` | `288` | 5m candles seeded via REST = 24h; deque maxlen | [prices.py:254](../src/collectors/prices.py#L254), [prices.py:339](../src/collectors/prices.py#L339), [prices.py:345](../src/collectors/prices.py#L345) |
| `SPARK_POINTS` | `10` | Closes in dashboard sparkline | [prices.py:489](../src/collectors/prices.py#L489) |
| `STALE_SECONDS` | `30` | No message within → snapshot `is_stale` | [prices.py:444](../src/collectors/prices.py#L444), [prices.py:527](../src/collectors/prices.py#L527) |
| `WS_BACKOFF_BASE` | `1.0` | Exponential reconnect backoff base (s) | [prices.py:313](../src/collectors/prices.py#L313) |
| `WS_BACKOFF_MAX` | `60.0` | Reconnect backoff ceiling (s) | [prices.py:313](../src/collectors/prices.py#L313) |
| `KLINE_INTERVAL` | `"5m"` | REST seed + WS stream candle interval | [prices.py:338](../src/collectors/prices.py#L338), [prices.py:361](../src/collectors/prices.py#L361) |
| `BINANCE_WS_BASE` | `wss://stream.binance.com:9443/stream` | Binance combined-stream WS host | [prices.py:362](../src/collectors/prices.py#L362) |
| `BINANCE_REST_KLINES` | `https://api.binance.com/api/v3/klines` | REST seed endpoint | [prices.py:341](../src/collectors/prices.py#L341) |

Calendar:

| Constant | Value | Controls | Read by |
|---|---|---|---|
| `CALENDAR_FEED_URL` | faireconomy `ff_calendar_thisweek.json` | Live calendar source | [calendar.py:343](../src/collectors/calendar.py#L343) |
| `CALENDAR_REFRESH_MINUTES` | `30` | Re-fetch cadence | [calendar.py:473](../src/collectors/calendar.py#L473) |
| `CALENDAR_COUNTRY_FILTER` | `"USD"` | Country filter (US-macro only) | [calendar.py:147](../src/collectors/calendar.py#L147) |
| `CALENDAR_MIN_EVENTS_SANITY` | `3` | Fewer live events → treat feed as failed | [calendar.py:387](../src/collectors/calendar.py#L387) |
| `CALENDAR_FETCH_TIMEOUT` | `10` | httpx GET timeout (s) | [calendar.py:342](../src/collectors/calendar.py#L342) |

API / dashboard / orchestration:

| Constant | Value | Controls | Read by |
|---|---|---|---|
| `API_HOST` | `"127.0.0.1"` | uvicorn bind host | [main.py:55](../src/main.py#L55) |
| `API_PORT` | `8000` | uvicorn bind port | [main.py:56](../src/main.py#L56) |
| `STATE_REBUILD_SECONDS` | `30` | Rebuild+broadcast heartbeat (single writer) | [api.py:410](../src/outputs/api.py#L410) |
| `STARTUP_READY_TIMEOUT` | `20` | Max wait for collector to seed before first build | [api.py:508](../src/outputs/api.py#L508) |
| `NEWS_FEED_WINDOW_MINUTES` | `180` | How far back breaking alerts surface on dashboard feed | [api.py:380](../src/outputs/api.py#L380) |
| `CORS_ORIGINS` | 4 localhost origins | Dev dashboard CORS allow-list | [api.py:571](../src/outputs/api.py#L571) |

Telegram / Discord transport:

| Constant | Value | Controls | Read by |
|---|---|---|---|
| `TELEGRAM_API_BASE` | `https://api.telegram.org` | Bot API host | [telegram.py:402](../src/outputs/telegram.py#L402) |
| `DISCORD_TIMEOUT` | `10` | Webhook POST timeout (s) | [discord.py:109](../src/outputs/discord.py#L109), [discord.py:138](../src/outputs/discord.py#L138) |
| `DISCORD_COLOR_CRITICAL` | `0xEF4444` | Embed colour for 5/5 alert (red) | [discord.py:77](../src/outputs/discord.py#L77) |
| `DISCORD_COLOR_HIGH` | `0xF97316` | Embed colour for 4/5 alert (orange) | [discord.py:77](../src/outputs/discord.py#L77) |

Secrets (`get_secret`, [settings.py:228](../config/settings.py#L228)):

| Constant | Source env | Required? | Read by |
|---|---|---|---|
| `TELEGRAM_BOT_TOKEN` | `TELEGRAM_BOT_TOKEN` | required (warns) | telegram.py (re-fetched live at [telegram.py:396](../src/outputs/telegram.py#L396)) |
| `TELEGRAM_CHAT_ID` | `TELEGRAM_CHAT_ID` | required (warns) | telegram.py [telegram.py:397](../src/outputs/telegram.py#L397) |
| `DISCORD_WEBHOOK_URL` | `DISCORD_WEBHOOK_URL` | required (warns) | discord.py [discord.py:100](../src/outputs/discord.py#L100), [discord.py:130](../src/outputs/discord.py#L130) |
| `FRED_API_KEY` | `FRED_API_KEY` | optional ([settings.py:225](../config/settings.py#L225)) | *(no `src/` reader — us10y enrichment never wired)* |

**Constants declared but unused in `src/`:** `SESSION_QUALITIES`, `TIER_3_KEYWORDS`,
and `FRED_API_KEY` have no runtime reader (the first two appear only in tests; the
third confirms the deferred-enrichment status of `us10y`/`dxy`, which are `null` in
the live run). These are documented in the defects array as low-confidence dead-code /
unwired-feature notes, not breakages.

### 3.2 BTC vs PAXG per-asset analysis (headline)

Every numeric threshold in the price/bias path is applied **identically** to both
`BTCUSDT` and `PAXGUSDT`. The collector instantiates one shared config for both
symbols ([prices.py:278](../src/collectors/prices.py#L278)) and `compute_asset_bias`
takes no asset argument ([brain.py:107](../src/engine/brain.py#L107) onward) — there
is literally no per-asset branch anywhere. Given the live-run divergence (XAU
`atr_pct` 3.47 vs BTC 0.18; XAU CVD ≈3.7 vs BTC ≈73.6; XAU `change_1h` ≈0.02% vs
BTC moving constantly), several of these shared constants are mis-fit for PAXG.

The bias formula both assets share:

```
vwap_sig  = clamp( ((price - vwap)/vwap * 100) / BIAS_VWAP_FULL_PCT )     # full vote at 1.0%
mom_sig   = clamp( change_1h  / BIAS_MOMENTUM_FULL_PCT )                  # full vote at 1.0% (1h)
trend_sig = clamp( change_24h / BIAS_TREND_FULL_PCT )                     # full vote at 3.0% (24h)
flow_sig  = sign(cvd)                                                     # +1 / -1 / 0, ignores magnitude
score     = 0.35*vwap_sig + 0.25*mom_sig + 0.25*trend_sig + 0.15*flow_sig
strength  = round(|score| * 100)        # NEUTRAL if < 20; strong if > 60
```

| Shared constant | Value | Fit for BTC | Fit for PAXG | Verdict |
|---|---|---|---|---|
| `BIAS_MOMENTUM_FULL_PCT` | `1.0` | OK — 1% in 1h is a real move | **Wrong** — PAXG rarely moves 1%/h (live 0.02%); momentum signal stays ~0, structurally muting one of four votes | Per-asset: PAXG ≈ `0.3` |
| `BIAS_VWAP_FULL_PCT` | `1.0` | OK | **Borderline** — PAXG sits closer to VWAP; 1% distance is large for gold, so vwap_sig under-reads | Per-asset: PAXG ≈ `0.4` |
| `BIAS_TREND_FULL_PCT` | `3.0` | OK — 3% daily is normal BTC | **Wrong** — a 3% PAXG day is extreme; trend vote almost never saturates | Per-asset: PAXG ≈ `1.5` |
| `BIAS_WEIGHT_CVD` (sign-only) | `0.15` | OK-ish | **Suspect** — PAXG CVD magnitude ≈20× smaller and noisier; sign flips on thin flow, injecting a flickery ±0.15 | Lower PAXG CVD weight (≈0.05) or require min volume |
| `STALE_SECONDS` | `30` | OK — BTC trades every second | **Wrong** — PAXG can legitimately go >30s between trades; risks false `is_stale`, which desaturates the panel and blocks AGGRESSIVE | Per-asset: PAXG ≈ `120` |
| `ATR_SPIKE_PERCENTILE` | `80` | OK | **OK (self-normalising)** — compares ATR to the asset's *own* trailing series, so it is already per-asset; the raw 19× ATR gap does not break it | Keep shared |
| `KLINE_SEED_LIMIT` | `288` | OK — 24h of 5m bars | **Borderline** — 288 PAXG bars is fine, but thin PAXG candles make VWAP/ATR noisier; longer history would stabilise | Optional: PAXG ≈ `576` (48h) |
| `BIAS_NEUTRAL_BAND` / `BIAS_STRONG` | `20` / `60` | OK | Indirectly hurt — because PAXG's momentum/trend votes are structurally muted, its strength is biased downward (live XAU strength 3 vs BTC 32), so PAXG can almost never reach AGGRESSIVE | Fixed automatically once the FULL_PCTs are per-asset |

**Why this is the headline:** the consequence is systemic, not cosmetic. With shared
`*_FULL_PCT` values calibrated to BTC, three of PAXG's four bias votes
(VWAP, momentum, trend) are chronically near zero, so PAXG bias strength is
structurally compressed toward NEUTRAL — exactly what the live run shows (XAU
NEUTRAL strength 3). PAXG will essentially never trigger an AGGRESSIVE stance, and
the `is_stale` guard is liable to false-positive on PAXG's slower tape, further
desaturating the XAU panel. The `ATR_SPIKE_PERCENTILE` mechanism is the one shared
constant that is genuinely safe to share, precisely because it ranks each asset
against its own history.

The recommended fix pattern is to introduce a per-asset config block (e.g. a small
dict keyed by symbol) so `compute_asset_bias` and the snapshot staleness check can
read asset-specific `*_FULL_PCT`, `STALE_SECONDS`, and CVD handling, while keeping
session/news/calendar/API constants global. Concrete starting values are in the
tuning array.


## 4. INDICATORS

This section enumerates every market indicator ATLAS computes, where each is computed, who consumes it, and — critically — whether it feeds the STANCE/BIAS decision or is DISPLAY-ONLY. It also flags indicators that are computed but never used in decisions, and indicators that drive decisions but are not surfaced.

All raw market indicators are produced inside `PriceCollector.snapshot()` ([prices.py:429](../src/collectors/prices.py#L429)) using the pure Layer-A functions, then assembled into the §5 `AtlasState` by `build_atlas_state()` ([brain.py:448](../src/engine/brain.py#L448)). The per-asset snapshot shape is the §5 `btc`/`xau` dict plus two flagged extensions (`cvd`, `is_stale`) and `last_update`.

### 4.1 Indicator inventory

| Indicator | Where computed | Formula source | Consumed by | Decision role |
|---|---|---|---|---|
| `price` (last trade) | `snapshot()` from `state.last_price` (set on every aggTrade) | [prices.py:467](../src/collectors/prices.py#L467), [prices.py:412](../src/collectors/prices.py#L412) | bias (VWAP signal), `above_vwap`, dashboard, health | DECISION (input to VWAP signal) + DISPLAY |
| `cvd` (Cumulative Volume Delta) | running sum of `compute_cvd_delta` per trade | [prices.py:68](../src/collectors/prices.py#L68), [prices.py:418](../src/collectors/prices.py#L418) | bias signal 4 (SIGN ONLY), MacroStrip (BTC only) | DECISION (sign only) + DISPLAY (BTC only) |
| `atr` (Average True Range) | `compute_atr` over last `ATR_PERIOD` candles | [prices.py:82](../src/collectors/prices.py#L82) | only as input to `atr_pct` | INTERNAL (never surfaced raw) |
| `atr_pct` (ATR **percentile** 0–100) | `compute_atr_percentile(atr, _rolling_atr_series(...))` | [prices.py:110](../src/collectors/prices.py#L110), [prices.py:479](../src/collectors/prices.py#L479) | session downgrade, stance vol check, ATR alert (BTC only) | DECISION (BTC only) + DISPLAY (both) |
| `vwap` (rolling ~24h VWAP) | `compute_vwap` over held window | [prices.py:126](../src/collectors/prices.py#L126) | bias signal 1, `above_vwap`, AssetPanel | DECISION + DISPLAY |
| `above_vwap` (bool) | `current > vwap` | [prices.py:488](../src/collectors/prices.py#L488) | AssetPanel "VWAP POS" + ATR cell tint | DISPLAY-ONLY |
| `change_1h` (%) | `compute_change_pct(current, close 12 bars ago)` | [prices.py:148](../src/collectors/prices.py#L148), [prices.py:470](../src/collectors/prices.py#L470) | bias signal 2 (momentum), AssetPanel | DECISION + DISPLAY |
| `change_24h` (%) | `compute_change_pct(current, OPEN of oldest candle)` | [prices.py:476](../src/collectors/prices.py#L476) | bias signal 3 (trend), AssetPanel | DECISION + DISPLAY |
| `spark` (last `SPARK_POINTS` closes) | `build_sparkline` | [prices.py:158](../src/collectors/prices.py#L158) | AssetPanel mini-chart | DISPLAY-ONLY |
| `is_stale` (bool) | `now - last_message_time > STALE_SECONDS` | [prices.py:442](../src/collectors/prices.py#L442) | stance (blocks AGGRESSIVE), bias reason note, DANGER alert, health, dashboard dimming | DECISION + DISPLAY |
| `btc_bias` / `xau_bias` (+strength, +reason) | `compute_asset_bias` blends 4 signals | [brain.py:111](../src/engine/brain.py#L111) | stance (AGGRESSIVE gate), AssetPanel, SUCCESS alert | DECISION + DISPLAY |
| `news_risk_level` | `compute_news_risk_level(minutes, tier)` | [brain.py:224](../src/engine/brain.py#L224) | MacroStrip, NewsRiskMeter | DISPLAY-ONLY (does NOT feed stance) |
| `session_quality` | `get_session_state` (uses BTC `atr_pct`) | [brain.py:477](../src/engine/brain.py#L477), [session.py:171](../src/engine/session.py#L171) | stance (RED→STANDDOWN, GREEN gate), dashboard | DECISION + DISPLAY |
| `dxy` / `us10y` | not computed — passed as `None` | [brain.py:554](../src/engine/brain.py#L554), [api.py:379](../src/outputs/api.py#L379) | MacroStrip ("—") | NEITHER (never wired) |

### 4.2 How the BIAS is built (the four signals)

`compute_asset_bias` ([brain.py:111](../src/engine/brain.py#L111)) blends four normalised, clamped signals into a net score in [-1, +1]; `strength = round(|score| * 100)`:

```
vwap_sig  = clamp( ((price - vwap) / vwap * 100) / BIAS_VWAP_FULL_PCT )      # weight 0.35
mom_sig   = clamp( change_1h  / BIAS_MOMENTUM_FULL_PCT )                     # weight 0.25
trend_sig = clamp( change_24h / BIAS_TREND_FULL_PCT )                        # weight 0.25
flow_sig  = sign(cvd)            # {-1,0,+1} ONLY — magnitude discarded      # weight 0.15

score    = 0.35*vwap_sig + 0.25*mom_sig + 0.25*trend_sig + 0.15*flow_sig
strength = round(|score| * 100)
bias     = NEUTRAL  if strength < BIAS_NEUTRAL_BAND (20)
           BULLISH  if score > 0  else  BEARISH
```

Constant values ([settings.py:68-76](../config/settings.py#L68)): `BIAS_WEIGHT_VWAP=0.35`, `BIAS_WEIGHT_MOMENTUM=0.25`, `BIAS_WEIGHT_TREND=0.25`, `BIAS_WEIGHT_CVD=0.15`, `BIAS_VWAP_FULL_PCT=1.0`, `BIAS_MOMENTUM_FULL_PCT=1.0`, `BIAS_TREND_FULL_PCT=3.0`, `BIAS_NEUTRAL_BAND=20`.

The bias **boolean** `above_vwap` is NOT what the bias signal uses — the signal uses the *continuous* distance from VWAP. `above_vwap` is purely a dashboard cell.

### 4.3 How the STANCE consumes indicators

`decide_stance` ([brain.py:248](../src/engine/brain.py#L248)) is a first-match-wins ladder. The indicators it actually reads:

| Rule | Indicator consumed | Source value |
|---|---|---|
| 1 STANDDOWN | Tier-1 minutes ≤ `STANDDOWN_MINUTES` (30) | calendar, not a price indicator |
| 2 STANDDOWN | `session_quality == RED` | session (built from BTC `atr_pct`) |
| 3 CAUTIOUS | Tier-1 minutes ≤ `CAUTION_MINUTES` (90) | calendar |
| 4 CAUTIOUS | `atr_percentile > ATR_SPIKE_PERCENTILE` (80) | **BTC `atr_pct` only** ([brain.py:498](../src/engine/brain.py#L498)) |
| 5 CAUTIOUS | `any_stale` (BTC OR XAU `is_stale`) | both `is_stale` |
| 6 AGGRESSIVE | GREEN AND `max(btc_strength, xau_strength) > BIAS_STRONG` (60) | both bias strengths |
| 7 CAUTIOUS | default | — |

Crucially, the stance's volatility check (rule 4) and the session-quality volatility downgrade both use **BTC's `atr_pct` exclusively** as the "market vol" proxy ([brain.py:476-498](../src/engine/brain.py#L476)), an explicit design choice documented in-code ("BTC is the dominant, most-liquid market"). `news_risk_level` is a separate display field and does NOT feed the stance — the stance reads raw Tier-1 minutes directly.

### 4.4 Computed-but-unused-in-decisions

| Indicator | Computed at | Why unused in decisions |
|---|---|---|
| **XAU `atr_pct`** | [prices.py:479](../src/collectors/prices.py#L479) per asset | The session/stance vol logic uses BTC `atr_pct` only ([brain.py:476](../src/engine/brain.py#L476), [brain.py:498](../src/engine/brain.py#L498)). XAU's percentile is fully computed and shipped in the snapshot, rendered in the XAU AssetPanel ATR% cell, but never affects any stance/quality decision — DISPLAY-ONLY for XAU. Per the live capture XAU `atr_pct` was 3.47% vs BTC 0.18%; this asymmetry never reaches the stance. |
| **CVD magnitude (both assets)** | [prices.py:418](../src/collectors/prices.py#L418) | The bias uses `sign(cvd)` only (`flow_sig`), weight 0.15 ([brain.py:150](../src/engine/brain.py#L150)). The numeric CVD magnitude (−73.6 BTC / −3.7 XAU live) is discarded from every decision — an intentional v1 simplification documented at [brain.py:119-122](../src/engine/brain.py#L119) because PAXG and BTC CVD scales differ ~20×. |
| **`atr` (raw)** | [prices.py:478](../src/collectors/prices.py#L478) | Only an intermediate for the percentile; never surfaced or decided on. |
| **`dxy` / `us10y`** | never — hardcoded `None` | §6 "optional enrichment" never implemented; passed `None` end-to-end ([api.py:379](../src/outputs/api.py#L379)). |

### 4.5 Used-but-not-fully-surfaced

| Indicator | Used in | Surfacing gap |
|---|---|---|
| **XAU `cvd`** | bias signal 4 (sign) | Present in the WS/state `xau` dict but the MacroStrip renders **only BTC CVD** ([MacroStrip.jsx:33](../dashboard/src/components/MacroStrip.jsx#L33)); the AssetPanel renders no CVD cell at all. XAU order-flow is consumed by the bias but never shown. |
| **`change_24h`** | bias trend signal | The dashboard labels and shows it as "24H %", but it is computed vs the **OPEN of the oldest held candle** ([prices.py:476](../src/collectors/prices.py#L476)), not a true rolling 24h-ago close — a measurement nuance not surfaced anywhere. |
| **`atr_pct`** | session + stance + alert | Surfaced in AssetPanel as "Nth percentile" and in alert text, but the field name `atr_pct` reads like a percentage (e.g. "0.182%") while the value is actually a 0–100 percentile — the dashboard correctly renders it as "0th"/"Nth" but the raw `/api/state` field name is misleading (see Defects). |

### 4.6 Pure display-only indicators (no decision role)

- **`spark`** — sparkline closes, AssetPanel mini-chart only ([AssetPanel.jsx:120](../dashboard/src/components/AssetPanel.jsx#L120)).
- **`above_vwap`** — bool, AssetPanel "VWAP POS" cell; the bias uses the continuous VWAP distance, not this flag.
- **`news_risk_level`** — MacroStrip + NewsRiskMeter only; the stance reads Tier-1 minutes directly, so this label is purely informational.
- **`last_update` / `last_updated`** — timestamps, footer + per-asset freshness.

### 4.7 BTC-vs-PAXG asymmetry (central tuning concern)

The single most important asymmetry: every shared market-vol decision is driven by **BTC alone**. The live capture shows XAU `atr_pct` ≈ 19× BTC's and XAU CVD magnitude ≈ 20× smaller. Because the session downgrade and stance volatility check ([brain.py:476](../src/engine/brain.py#L476), [brain.py:498](../src/engine/brain.py#L498)) read only BTC `atr_pct`, a genuine volatility spike isolated to PAXG/gold would never downgrade the session or push the stance to CAUTIOUS. Combined with CVD being sign-only with one shared weight (0.15) across two ~20×-different order-flow scales, the PAXG bias leans almost entirely on its VWAP/price-change signals. See the Tuning array for recommended parameterisation.


## 5. CALENDAR EVENT DATA COLLECTION

ATLAS treats the economic calendar as a graceful-degradation problem: it must *never* be without a calendar. The design ([calendar.py:7-12](../src/collectors/calendar.py#L7)) seeds the cache to a hardcoded list at import time, then *overlays* a live weekly feed on top when that feed is reachable and sane. The brain and the morning brief read the cache through the same synchronous interface (`get_events_for_day` / `get_next_tier1_event`) whether the source is live or hardcoded, so nothing downstream changes when the feed goes up or down.

The module is split into two layers (same discipline as Sessions 1-4): **Layer A** is pure, synchronous, network-free parse/enrich/merge functions; **Layer B** is the async fetch + module-level cache + refresh, with the sync reads layered over the cache ([calendar.py:18-25](../src/collectors/calendar.py#L18)).

> WARNING: The naming footgun is handled correctly — the file is `src/collectors/calendar.py` but never shadows the stdlib `calendar`; every date helper comes from `datetime`, all imports are absolute ([calendar.py:27-42](../src/collectors/calendar.py#L27)).

### 5.1 The live feed

| Item | Value | Source |
|---|---|---|
| Feed URL (`CALENDAR_FEED_URL`) | `https://nfs.faireconomy.media/ff_calendar_thisweek.json` | [settings.py:109](../config/settings.py#L109) |
| Refresh cadence (`CALENDAR_REFRESH_MINUTES`) | `30` minutes | [settings.py:110](../config/settings.py#L110) |
| Country filter (`CALENDAR_COUNTRY_FILTER`) | `"USD"` | [settings.py:111](../config/settings.py#L111) |
| Sanity floor (`CALENDAR_MIN_EVENTS_SANITY`) | `3` events | [settings.py:112](../config/settings.py#L112) |
| Fetch timeout (`CALENDAR_FETCH_TIMEOUT`) | `10` seconds | [settings.py:113](../config/settings.py#L113) |

The feed is the Forex Factory weekly JSON (CLAUDE.md §6). It covers only the **current week** — that scoping is what drives the merge rule below. It carries no ATLAS domain knowledge (no tier, no BTC/XAU direction), so every live entry is enriched before it lands in the cache ([calendar.py:14-16](../src/collectors/calendar.py#L14)).

A live fetch of the feed during this audit returned **90 total entries, 31 of them `USD`** — a typical week. The refresh is armed on a 30-minute `IntervalTrigger` via APScheduler ([calendar.py:454-479](../src/collectors/calendar.py#L454)); it only schedules the *periodic* refresh, so the orchestrator must `await refresh_calendar()` once at startup to make the cache live before the first brief ([calendar.py:461-464](../src/collectors/calendar.py#L461)).

### 5.2 The pipeline, function by function

```
fetch_live_calendar()                    [Layer B, async, network boundary]
  └─ httpx GET CALENDAR_FEED_URL (timeout 10s)
       ├─ non-200 / network error / bad JSON / non-list payload → return []  (never raises)
       └─ for each raw entry:
              parse_feed_entry(raw)       [Layer A, pure] → normalized partial dict | None
              enrich_event(normalized)    [Layer A, pure] → full ATLAS event dict
refresh_calendar(now)                     [Layer B, async] decides fallback vs merge
  └─ merge_calendars(live, hardcoded, now)[Layer A, pure] → cache
```

**`parse_feed_entry(raw)`** ([calendar.py:124-171](../src/collectors/calendar.py#L124)) — normalizes one raw entry or returns `None` to skip it. It is None-safe and never raises. Filtering rules:
- not a `dict` → `None`
- `country != "USD"` → `None` (the country filter; see §5.6)
- missing `title` or `date` → `None`
- `date` that won't `datetime.fromisoformat()`, or parses to a **naive** datetime (no offset to anchor the instant) → `None`
- otherwise: parse the ISO date with its offset and convert to Dhaka-aware

It returns a partial dict `{ name, datetime_dhaka (aware), raw_impact, forecast, previous, actual }`.

**`enrich_event(normalized)`** ([calendar.py:241-270](../src/collectors/calendar.py#L241)) — combines the Layer-A pieces into the **exact** `events_2026.py` schema so the brain/brief are source-agnostic:

```
{ event_id, name, datetime_dhaka (ISO +06:00), tier,
  affects (["BTCUSDT","PAXGUSDT"]),
  btc_dir_if_hot, xau_dir_if_hot,
  forecast, previous, actual }
```

`tier` comes from `classify_tier`, `(btc_dir_if_hot, xau_dir_if_hot)` from `derive_directional_bias`, and `event_id` is `{type_code}_{YYYY_MM_DD}` where `type_code` comes from `_event_type_code` ([calendar.py:227-238](../src/collectors/calendar.py#L227), [calendar.py:71-79](../src/collectors/calendar.py#L71)). `actual` is carried additively — the feed populates it post-release; it is reserved for future surprise-aware logic but is **not used by any current logic** (see §5.7).

One bad row never sinks the batch — `enrich_event` is wrapped in a per-entry try/except ([calendar.py:357-364](../src/collectors/calendar.py#L357)).

### 5.3 Tier classification — `classify_tier(title, raw_impact)`

`classify_tier` ([calendar.py:174-194](../src/collectors/calendar.py#L174)) is keyword-FIRST, feed-impact-fallback:

```
text = title.lower()
if any(kw in text for kw in TIER_1_KEYWORDS):  return 1
if any(kw in text for kw in TIER_2_KEYWORDS):  return 2
# fallback to the feed's own impact rating:
return 2 if raw_impact.strip().lower() == "high" else 3   # Medium/Low → 3
```

The curated keyword sets ([settings.py:207-216](../config/settings.py#L207)):

| Set | Keywords |
|---|---|
| `TIER_1_KEYWORDS` | `fomc, cpi, nfp, non-farm, nonfarm, pce, gdp advance, rate decision, interest rate decision, fed funds rate, rate cut, rate hike, etf approval, etf denial, war, attack, invasion, hack, exploit` |
| `TIER_2_KEYWORDS` | `ppi, adp, dot plot, treasury auction, tariff, tariffs, election, powell, fed speak, fomc minutes` |

The matching is **plain substring containment** (`kw in text`), not word-boundary. This contrasts deliberately with `scorer.py`, which tiers headlines on `\b` word boundaries; the calendar uses raw substring because it is operating on structured event titles, not free text.

**Documented edge that IS correct:** an *unrecognized* High-impact event registers as Tier 2, never Tier 1 — only the curated keywords earn a Tier 1 standdown ([calendar.py:185-187](../src/collectors/calendar.py#L185)). Verified live: `Final GDP q/q` (impact High) contains `gdp` but not `gdp advance`, matches no Tier-2 keyword, so it falls back to High → **Tier 2**. This matches CLAUDE.md §8 (only *GDP Advance* is Tier 1; final/revised GDP is not a standdown event).

**Substring-match contamination (see Defects):** because `"fomc"` is a bare substring in `TIER_1_KEYWORDS`, every `"FOMC Member <name> Speaks"` Fed-speak entry — all Low-impact in the live feed — classifies as **Tier 1**. In this week's live data, 6 such Fed-speak entries were promoted to Tier 1 alongside the one genuine Tier-1 Core PCE. Per CLAUDE.md §8, Fed speak / Powell is Tier 2 (`TIER_2_KEYWORDS` even lists `powell`, `fed speak`), so this misroutes governor speeches into the standdown set.

### 5.4 Directional bias — `derive_directional_bias(title)`

This is the §8 encoding the feed lacks. It returns `(btc_dir_if_hot, xau_dir_if_hot)`, each `"bullish" | "bearish" | "mixed"`, where "hot" = a hotter/stronger-than-forecast print ([calendar.py:197-224](../src/collectors/calendar.py#L197)). Order matters — inflation is checked FIRST so the exploitable BTC↓/XAU↑ divergence is never masked:

| Family (keyword tuple) | Keywords | btc_dir_if_hot | xau_dir_if_hot |
|---|---|---|---|
| Inflation (`_INFLATION_KW`) | `cpi, pce, ppi, inflation` | bearish | **bullish** (DIVERGENCE) |
| Rate (`_RATE_KW`) | `federal funds, fomc, interest rate` | bearish | bearish |
| Jobs (`_JOBS_KW`) | `non-farm, nonfarm, payroll, nfp, unemployment, employment` | bearish | mixed |
| Growth (`_GROWTH_KW`) | `gdp, gross domestic` | mixed | mixed |
| anything else | — | mixed | mixed |

The inflation leg `(bearish, bullish)` is the single most exploitable pattern in the system (CLAUDE.md §8) — a hot CPI/PCE drives BTC down while gold rallies as an inflation hedge, simultaneously.

> WARNING: The `_GROWTH_KW` leg returns `("mixed","mixed")` for GDP, but the hardcoded `events_2026.py` encodes GDP Advance as `("bullish","bearish")` (risk-on for BTC, USD-up bearish for gold — [events_2026.py:75](../config/events_2026.py#L75), [events_2026.py:87](../config/events_2026.py#L87)). A GDP Advance sourced LIVE would therefore carry a *weaker* directional signal than the same event from the fallback. See Defects.

> WARNING: The jobs keyword `unemployment`/`employment` also fires on weekly `Unemployment Claims` and `ADP Weekly Employment Change`, which are Tier-3 minor data. Verified live: `Unemployment Claims` → tier 3 but dirs `(bearish, mixed)`. This is harmless given the tier gating, but means a Tier-3 row carries a non-"mixed" BTC lean.

### 5.5 Worked example — Core PCE (live feed, traced end to end)

The live feed this week carried this exact raw entry:

```json
{ "title": "Core PCE Price Index m/m", "country": "USD",
  "date": "2026-06-25T08:30:00-04:00", "impact": "High",
  "forecast": "0.3%", "previous": "0.2%", "actual": null }
```

Tracing it through the pipeline (executed against the running code):

1. **`parse_feed_entry`** — `country == "USD"` (pass), `title`/`date` present, ISO parses with a `-04:00` (EDT) offset → converted to Dhaka: `2026-06-25 18:30 +06:00`. Normalized:
   `{ name: "Core PCE Price Index m/m", datetime_dhaka: 2026-06-25T18:30+06:00, raw_impact: "High", forecast: "0.3%", previous: "0.2%", actual: None }`
2. **`classify_tier("Core PCE Price Index m/m", "High")`** — `"pce"` ∈ `TIER_1_KEYWORDS` → **tier 1** (keyword wins; the High impact rating is never consulted).
3. **`derive_directional_bias("...pce...")`** — `"pce"` ∈ `_INFLATION_KW` (checked first) → **`("bearish", "bullish")`** — the divergence.
4. **`_event_type_code`** — `"pce"` → `"PCE"`; `event_id = "PCE_2026_06_25"`.

Final enriched dict (verified output):

```python
{ 'event_id': 'PCE_2026_06_25',
  'name': 'Core PCE Price Index m/m',
  'datetime_dhaka': '2026-06-25T18:30:00+06:00',
  'tier': 1,
  'affects': ['BTCUSDT', 'PAXGUSDT'],
  'btc_dir_if_hot': 'bearish',
  'xau_dir_if_hot': 'bullish',
  'forecast': '0.3%',
  'previous': '0.2%',
  'actual': None }
```

This is byte-for-byte the same schema the hardcoded `events_2026.py` produces for its own Core PCE row ([events_2026.py:80](../config/events_2026.py#L80)) — only the live version additionally carries real `forecast`/`previous`/`actual` from the feed.

### 5.6 Country filter

`CALENDAR_COUNTRY_FILTER = "USD"` ([settings.py:111](../config/settings.py#L111)) is applied in `parse_feed_entry` — any entry whose `country` is not exactly `"USD"` is dropped to `None` ([calendar.py:147-148](../src/collectors/calendar.py#L147)). ATLAS is US-macro-only because BTC and PAXG both react to US releases (CLAUDE.md §6, §8). In the live week sampled, this trimmed 90 entries to 31 USD entries; EUR/GBP/JPY/etc. and any non-`dict` row are excluded. The comparison is exact-string, so a feed that ever labels US events `"US"` or `"United States"` would silently filter everything to fallback (see Tuning).

### 5.7 The merge rule — `merge_calendars(live, hardcoded, now)`

The rule is **"live owns THIS week, hardcoded is the FUTURE fallback"** ([calendar.py:289-311](../src/collectors/calendar.py#L289)), with no fuzzy per-event matching:

```
week_start, week_end = current_week_range(now)      # Mon 00:00 → Sun 23:59:59 Dhaka
future_hardcoded = [e for e in hardcoded if parse(e.datetime_dhaka) > week_end]
merged = list(live) + future_hardcoded
merged.sort(by datetime ascending)
```

`current_week_range` ([calendar.py:273-286](../src/collectors/calendar.py#L273)) anchors the week containing `now` (Monday 00:00 → Sunday 23:59:59.999999 Dhaka). The dedup logic is structural, not fuzzy: every hardcoded event dated **within or before** the current week is DROPPED, so the only events for this week come from the live feed — no duplicates, no stale past entries. Hardcoded events strictly after `week_end` survive as the future fallback (weeks the this-week feed can't see). Asia/Dhaka has no DST in 2026, so the `.replace()` calls preserve a fixed +06:00 offset.

### 5.8 The fallback and the sanity gate — proof the system never goes blind

The cache is **seeded to the hardcoded list at import time** ([calendar.py:320-321](../src/collectors/calendar.py#L320)):

```python
_HARDCODED_EVENTS = list(events_2026.EVENTS_2026)
_calendar_cache   = list(_HARDCODED_EVENTS)
_calendar_source  = "fallback"   # honest default before any fetch
```

This is the load-bearing guarantee: the sync reads (`get_events_for_day`, `get_next_tier1_event`) work the instant the module imports — before any network call, and forever if the feed never succeeds. The brain's synchronous flow is therefore never blocked on the network.

`refresh_calendar(now)` ([calendar.py:367-402](../src/collectors/calendar.py#L367)) applies the **sanity gate**:

```
live = await fetch_live_calendar()        # [] on ANY failure
if len(live) < CALENDAR_MIN_EVENTS_SANITY (3):
    _calendar_cache  = hardcoded list      # blank/truncated feed never wipes the calendar
    _calendar_source = "fallback"
    return "fallback"
else:
    _calendar_cache  = merge_calendars(live, hardcoded, now)
    _calendar_source = "live"
    return "live"
```

`fetch_live_calendar` is the boundary that guarantees degradation — non-200, network error, bad JSON, or a non-list payload all return `[]` and `refresh_calendar` then falls back ([calendar.py:330-364](../src/collectors/calendar.py#L330)). This was demonstrated live during the audit: a second fetch hit **HTTP 429**, `fetch_live_calendar` returned `[]`, the gate logged `using FALLBACK (live feed returned 0 events, need >= 3)`, and the cache held at the **31 hardcoded events** — the calendar never went blank.

`get_calendar_source()` ([calendar.py:405-412](../src/collectors/calendar.py#L405)) is the Session-7 operational-truth seam surfaced on `GET /api/health`, so a calendar on the safety net is visible, not silent.

**What `events_2026.py` covers as the fallback** ([events_2026.py:78-123](../config/events_2026.py#L78)): a 31-event hand-built calendar for the remainder of 2026 (build date 2026-06-25), pattern-based per CLAUDE.md §8 — CPI mid-month (T1), NFP first Friday (T1), PCE last Friday (T1), FOMC 8×/yr (T1), GDP Advance (T1), PPI ~1 day before CPI as the inflation preview (T2). All times are stored as ISO `+06:00` strings with correct US DST handling: 8:30 AM ET → 18:30 Dhaka under EDT (Jul-Oct) and 19:30 Dhaka under EST (Nov-Dec); the 2:00 PM ET FOMC decision → 00:00 Dhaka (next day) under EDT and 01:00 Dhaka under EST ([events_2026.py:14-23](../config/events_2026.py#L14)). Dec PCE is shifted off the Christmas holiday ([events_2026.py:122](../config/events_2026.py#L122)).

**Active source NOW (ground truth, 2026-06-27 Saturday ~16:50 Dhaka):** `GET /api/health` reports `calendar_source: "live"` — the feed was reachable and sane at the last 30-minute refresh, so the merged cache (this-week live + future-hardcoded) is in effect. `next_event` is `US Non-Farm Payrolls (Jun)`, tier 1, ~8,739 min out — that NFP comes from the **hardcoded future fallback** ([events_2026.py:83](../config/events_2026.py#L83)), since the live feed only covers the current week, which (being a weekend) has no remaining future events (`today_events: []`).

### 5.9 Known gaps

- **`forecast` / `previous` / `actual` are carried but unused.** `enrich_event` faithfully threads them through ([calendar.py:267-269](../src/collectors/calendar.py#L267)), and `actual` is documented as reserved for future surprise-aware logic ([calendar.py:251-252](../src/collectors/calendar.py#L251)), but no current code reads them. `derive_directional_bias` is direction-only — there is no surprise-MAGNITUDE weighting (conviction scaled by how far actual beats forecast), explicitly deferred ([calendar.py:60-63](../src/collectors/calendar.py#L60), [calendar.py:211-213](../src/collectors/calendar.py#L211)).
- **Event types not covered by the keyword sets** fall to `classify_tier`'s impact fallback (High→2, else→3) and to `derive_directional_bias`'s `("mixed","mixed")` catch-all. This includes PMI, JOLTS, retail sales, jobless claims, ADP (ADP is Tier 2 by keyword but `("mixed","mixed")` directionally — no jobs keyword match), Treasury auctions, tariffs, elections — i.e. all of `TIER_3_KEYWORDS` ([settings.py:217-220](../config/settings.py#L217)) and the §8 Tier-2 set get no curated direction. They are honestly marked `("mixed","mixed")` rather than guessing.
- **No live ETF / war / hack events.** The `TIER_1_KEYWORDS` set includes `war, attack, invasion, hack, exploit, etf approval/denial`, but those are *unscheduled* events the Forex Factory calendar never carries — they are the domain of the breaking-news scorer (Session 6), not this module.


## 6. CONNECTIVITY & DATA SOURCES

ATLAS runs as a single asyncio FastAPI process ([api.py:1-32](../src/outputs/api.py#L1)) that owns every outbound connection. There are no inbound dependencies other than the dashboard's own browser. This section enumerates every external connection, its protocol/timeout/failure handling, and confirms (against the code) the "never raises / degrades gracefully" claims module by module. All ground-truth values are from the live run captured 2026-06-27 (a Saturday) plus a fresh `/api/health` + `/api/state` pull during this audit.

### 6.1 Connection inventory

| # | Connection | Module | Protocol / lib | Endpoint (from settings) | Timeout | Cadence | Live status (audit) |
|---|---|---|---|---|---|---|---|
| 1 | Binance combined WS (BTC + PAXG, aggTrade + kline_5m) | prices.py | WebSocket (`websockets`) | `wss://stream.binance.com:9443/stream` ([settings.py:102](../config/settings.py#L102)) | ping 20s/20s | real-time | btc 60561 / xau 4080 flowing |
| 2 | Binance REST kline seed + reseed-on-reconnect | prices.py | HTTPS GET (`httpx`) | `https://api.binance.com/api/v3/klines` ([settings.py:103](../config/settings.py#L103)) | 10.0s (hard-coded) | on seed + each reconnect | OK |
| 3 | Economic calendar (Forex Factory weekly JSON) | calendar.py | HTTPS GET (`httpx`) | `https://nfs.faireconomy.media/ff_calendar_thisweek.json` ([settings.py:109](../config/settings.py#L109)) | `CALENDAR_FETCH_TIMEOUT=10` ([settings.py:113](../config/settings.py#L113)) | `CALENDAR_REFRESH_MINUTES=30` ([settings.py:110](../config/settings.py#L110)) | `calendar_source:"live"` |
| 4 | 10 RSS news feeds | news.py | HTTPS GET (`httpx`) → `feedparser` | `NEWS_FEEDS` ([settings.py:119-150](../config/settings.py#L119)) | `NEWS_FETCH_TIMEOUT=10` ([settings.py:154](../config/settings.py#L154)) | `NEWS_POLL_SECONDS=120` ([settings.py:151](../config/settings.py#L151)) | 9 ok, 1 down (see 6.5) |
| 5 | Telegram Bot API (sendMessage) | telegram.py | HTTPS POST (`httpx`) | `https://api.telegram.org/bot<token>/sendMessage` ([settings.py:89](../config/settings.py#L89)) | 15.0s (hard-coded) | 06:00 brief + breaking | creds present |
| 6 | Discord webhook | discord.py | HTTPS POST (`httpx`) | `DISCORD_WEBHOOK_URL` (secret) | `DISCORD_TIMEOUT=10` ([settings.py:179](../config/settings.py#L179)) | breaking only | creds present |
| 7 | FRED (US10Y) — optional | (none) | — | not wired | — | — | never connected |
| 8 | Yahoo Finance (DXY) — optional | (none) | — | not wired | — | — | never connected |

### 6.2 Binance — price WebSocket + REST seed (prices.py)

ONE combined stream carries both symbols and both channels. `_stream_url` builds `<sym>@aggTrade/<sym>@kline_5m` for each of BTCUSDT and PAXGUSDT ([prices.py:355-362](../src/collectors/prices.py#L355)), opened with `ping_interval=20, ping_timeout=20` ([prices.py:374](../src/collectors/prices.py#L374)). aggTrade ticks drive `last_price` + running CVD ([prices.py:412-418](../src/collectors/prices.py#L412)); kline_5m ticks upsert the rolling ~24h candle deque ([prices.py:420-426](../src/collectors/prices.py#L420)).

**REST seed + reseed:** before every WS open, `_seed_all` REST-fetches `KLINE_SEED_LIMIT=288` 5m candles (24h) per symbol ([prices.py:319-352](../src/collectors/prices.py#L319), [settings.py:94](../config/settings.py#L94)). The seed client timeout is `10.0` **hard-coded** ([prices.py:328](../src/collectors/prices.py#L328)) — the one Binance timeout NOT pulled from settings. Per the docstrings, the seed runs again at the top of every reconnect so a stream gap never leaves a corrupt rolling window ([prices.py:294-316](../src/collectors/prices.py#L294)).

**Retry / backoff:** `run()` wraps seed+consume in `try/except Exception` ([prices.py:301-316](../src/collectors/prices.py#L301)) — `CancelledError` re-raised, everything else logged WARNING and retried. Delay = `retry_delay(attempt, WS_BACKOFF_BASE=1.0, WS_BACKOFF_MAX=60.0)` = `min(60, 1.0·2^attempt)` ([prices.py:168-174](../src/collectors/prices.py#L168), [settings.py:99-100](../config/settings.py#L99)):

```
attempt 0→1s  1→2s  2→4s  3→8s  4→16s  5→32s  6+→60s (capped)
```

The attempt counter resets to 0 after the first message of a fresh connection ([prices.py:379-381](../src/collectors/prices.py#L379)), so a healthy link always restarts backoff from 1s.

**Degradation path:** per-asset staleness guard. `snapshot()` flags `is_stale=True` if `last_message_time is None` or older than `STALE_SECONDS=30` ([prices.py:442-445](../src/collectors/prices.py#L442), [settings.py:97](../config/settings.py#L97)). Any handled message (trade OR kline) refreshes `last_message_time` ([prices.py:407-408](../src/collectors/prices.py#L407)), so quiet PAXG periods stay live as long as klines arrive. A failed seed for one symbol degrades only that symbol ([prices.py:329-333](../src/collectors/prices.py#L329)); a malformed frame is logged and dropped without killing the consume loop ([prices.py:385-410](../src/collectors/prices.py#L385)). With no klines at all, `snapshot()` returns a well-formed degraded dict with `is_stale=True` ([prices.py:452-465](../src/collectors/prices.py#L452)).

> **WARNING (BTC vs PAXG behavior — central tuning issue):** the staleness guard, the `STALE_SECONDS=30` threshold, and the `STATE_REBUILD_SECONDS=30` heartbeat all use one value for both symbols, but PAXG order flow is far thinner than BTC. The audit caught a live artifact: `/api/health` reported `btc/xau is_stale:true` while a `/api/state` pull seconds later showed both `false`. This is because `/api/health` reads stale flags from the *held* AtlasState (up to 30s old — see 6.7), and on a quiet Saturday the held snapshot's freshness window had lapsed at build time. On thin PAXG sessions the held state can legitimately oscillate stale↔fresh between heartbeats. Routed to tuning.

### 6.3 Calendar feed — faireconomy (calendar.py)

`fetch_live_calendar` GETs `CALENDAR_FEED_URL` with `timeout=CALENDAR_FETCH_TIMEOUT` ([calendar.py:330-364](../src/collectors/calendar.py#L330)).

**"Never raises" — CONFIRMED.** The fetch + `resp.json()` sit inside `try/except Exception` returning `[]` ([calendar.py:341-350](../src/collectors/calendar.py#L341)); a non-200 returns `[]` ([calendar.py:344-346](../src/collectors/calendar.py#L344)); a non-list payload returns `[]` ([calendar.py:352-354](../src/collectors/calendar.py#L352)); each row's parse/enrich is independently `try/except`-guarded so one bad row never sinks the batch ([calendar.py:357-363](../src/collectors/calendar.py#L357)). `refresh_calendar` itself never raises and always returns a source string ([calendar.py:367-402](../src/collectors/calendar.py#L367)).

**Degradation path (the strongest in the system):** the cache is seeded to the hardcoded `events_2026.py` list at import time ([calendar.py:320-321](../src/collectors/calendar.py#L320)), so the sync reads (`get_events_for_day`, `get_next_tier1_event`) work before any fetch and forever if the feed never succeeds. A SANITY GATE downgrades to fallback when the feed returns fewer than `CALENDAR_MIN_EVENTS_SANITY=3` events ([calendar.py:387-394](../src/collectors/calendar.py#L387), [settings.py:112](../config/settings.py#L112)). On success it merges with `merge_calendars` — **live owns this week, hardcoded covers future weeks** ([calendar.py:289-311](../src/collectors/calendar.py#L289)). `get_calendar_source()` exposes `"live"`/`"fallback"` to the health endpoint ([calendar.py:405-412](../src/collectors/calendar.py#L405)). Live status: `"live"`.

> **WARNING (spec divergence):** CLAUDE.md §3/§6 names the calendar source "Forex Factory (scrape)". The implementation does NOT scrape Forex Factory HTML — it GETs the `faireconomy.media` weekly JSON mirror ([settings.py:109](../config/settings.py#L109)). Functionally equivalent and arguably better (structured JSON), but the spec wording is stale.

### 6.4 RSS news feeds (news.py) — 10 feeds, not the spec's 3

`fetch_feed` GETs raw bytes via `httpx` (with `follow_redirects=True` and a polite UA to dodge 403s — [news.py:146-151](../src/collectors/news.py#L146)), then hands them to `feedparser`.

**"Never raises" — CONFIRMED.** The entire fetch+parse is inside `try/except Exception` returning `[]` ([news.py:142-160](../src/collectors/news.py#L142)); a non-200 returns `[]` and marks the feed `"down"` ([news.py:152-155](../src/collectors/news.py#L152)); each entry is independently guarded ([news.py:166-178](../src/collectors/news.py#L166)). At the poll level, `asyncio.gather(..., return_exceptions=True)` plus a per-result `isinstance(res, Exception)` check means even an exceptional task can't sink the batch ([news.py:217-226](../src/collectors/news.py#L217)).

**Degradation path:** one dead feed yields `[]`; the other nine keep flowing. `_feed_status` records each feed's last outcome (`"ok"`/`"down"`/`"unknown"`) and `get_feed_status()` exposes it to health ([news.py:80-85, 375-382](../src/collectors/news.py#L80)). Silent-seeding (`first_pass=True`) records the backlog without alerting ([news.py:259-260](../src/collectors/news.py#L259)); the age guard seeds-not-alerts anything older than `NEWS_MAX_AGE_MINUTES=60` ([news.py:256-258](../src/collectors/news.py#L256)); dedup against the in-memory recent-store (TTL `NEWS_DEDUP_TTL_MINUTES=180`) collapses reworded repeats ([news.py:236](../src/collectors/news.py#L236)).

**Per-feed status table (current — Reuters historical 404 RESOLVED):**

| Feed | Credibility | Audit status | Role |
|---|---|---|---|
| CNBC | 0.95 | ok | macro/markets/geopolitics (replaced retired Reuters agency feed) |
| CNBC-Econ | 0.95 | ok | macro / Fed |
| MarketWatch | 0.9 | ok | markets / geopolitics |
| Reuters (reutersbest republisher) | 0.9 | ok | breadth; lags days → mostly seeds |
| Investing | 0.9 | ok | real-time markets breadth |
| Fed (federalreserve.gov) | 0.95 | ok | authoritative FOMC primary source |
| ForexLive (investinglive.com) | 0.9 | ok | forex |
| FXStreet | 0.9 | ok | forex + commodities (only free XAU/gold eyes) |
| CoinDesk | 0.85 | ok | crypto |
| Cointelegraph | 0.8 | **down (this audit)** | crypto breadth |

The provided ground truth listed all 10 "ok"; my live `/api/health` pull during this audit showed **Cointelegraph "down"** (transient, by design degrades to `[]`). Either way the health endpoint honestly reports `status:"degraded"` whenever any single feed is down.

> **WARNING (spec divergence, intentional):** CLAUDE.md §6 specifies three RSS sources (CoinDesk, ForexLive, Reuters). The build expanded to 10 feeds ([settings.py:119-150](../config/settings.py#L119)) and the single Reuters agency URL (which 404'd) was replaced with CNBC/CNBC-Econ + a Reuters republisher. This is a deliberate, well-commented improvement, not a defect.

### 6.5 Telegram (telegram.py) and Discord (discord.py)

**Telegram — `send_telegram_message` never raises — CONFIRMED.** Token/chat-id are read at call time; if either is missing it logs WARNING and returns `False` (no-op) ([telegram.py:396-400](../src/outputs/telegram.py#L396)). The POST is inside `try/except Exception` returning `False` ([telegram.py:409-423](../src/outputs/telegram.py#L409)); a non-200 logs the status + truncated body and returns `False`. Client timeout `15.0` is hard-coded ([telegram.py:412](../src/outputs/telegram.py#L412)). Telegram is primary; the morning brief fires via APScheduler cron at `MORNING_BRIEF_HOUR=6 / MINUTE=0` Dhaka ([telegram.py:447-475](../src/outputs/telegram.py#L447), [settings.py:85-86](../config/settings.py#L85)).

**Discord — `send_discord_alert` + `send_discord_message` never raise — CONFIRMED.** Missing `DISCORD_WEBHOOK_URL` → log + `False` no-op ([discord.py:100-103, 130-133](../src/outputs/discord.py#L100)); POST inside `try/except Exception` → `False` ([discord.py:106-120, 135-148](../src/outputs/discord.py#L106)); only `2xx` returns `True`. Discord is the mirror channel for breaking news (rich embed colored red at 5/5, orange at 4/5 — [discord.py:62-90](../src/outputs/discord.py#L62)).

**Dispatch isolation:** breaking alerts go to both channels via `asyncio.gather(..., return_exceptions=True)` ([news.py:280-284](../src/collectors/news.py#L280)), so one channel failing never affects the other or the monitor.

**Credential status:** all four secrets — `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `DISCORD_WEBHOOK_URL`, `FRED_API_KEY` — are present in `.env` (verified by key-name inspection, values not read). `get_secret` treats only `FRED_API_KEY` as optional ([settings.py:225-237](../config/settings.py#L225)); the other three warn on absence and the send path no-ops gracefully if any go missing. Per MEMORY, the old Telegram 403 ("bot blocked") is resolved — the bot has been unblocked/`/start`-ed.

### 6.6 DXY and US10Y — optional enrichment NEVER wired

CLAUDE.md §6 lists DXY (Yahoo `DX-Y.NYB`) and US10Y (FRED `DGS10`) as optional enrichment. **Neither is implemented as a live connection.** The rebuild loop passes them hard-coded `None`: `build_atlas_state(now, btc_snap, xau_snap, dxy=None, us10y=None)` ([api.py:379](../src/outputs/api.py#L379)). `FRED_API_KEY` is loaded into settings ([settings.py:243](../config/settings.py#L243)) but never read by any collector. There is no Yahoo Finance import anywhere. Live `/api/state` confirms `dxy: null, us10y: null`.

This is spec-compliant (§6 marks both as optional, "system must work without them") and the dashboard renders them as honest placeholders. NOTE: the "DXY" arrows appearing in scorer/news/discord ([scorer.py:210-226](../src/engine/scorer.py#L210), [news.py:330](../src/collectors/news.py#L330), [discord.py:86](../src/outputs/discord.py#L86)) are *inferred direction* from §8 keyword themes — they are NOT a live DXY price reading.

### 6.7 Orchestration & current health summary

The lifespan starts connections in a strict order ([api.py:461-538](../src/outputs/api.py#L461)): collector → `wait_for_collector_ready` (`STARTUP_READY_TIMEOUT=20s`, [settings.py:190](../config/settings.py#L190)) → `await refresh_calendar` → silent news seed → first synchronous state build → one shared `AsyncIOScheduler` (calendar refresh + morning brief) → news + rebuild loops. The rebuild loop is the **only writer** of AtlasState, swapping a complete new dict every `STATE_REBUILD_SECONDS=30` and broadcasting to WS clients, wrapped in `try/except` so one bad cycle never kills the heartbeat ([api.py:397-418](../src/outputs/api.py#L397)).

`assemble_health` returns `"degraded"` if any price is stale OR calendar is on fallback OR any feed is down ([api.py:178-236](../src/outputs/api.py#L178)).

**Current health (audit):** `status:"degraded"`, uptime ~5h, `calendar_source:"live"`, 9/10 feeds ok (Cointelegraph down), 1 dashboard client. The degraded status traces to the single down feed (and the held-state stale flag — see below), not to any price/calendar outage. What needs nothing: Binance, calendar, Telegram, Discord (all live/credentialed). What is intentionally absent: DXY, US10Y/FRED.

> **NOTE (health vs state freshness skew):** `/api/health` derives `prices.*.is_stale` from `holder.get()` — the *held* AtlasState, up to 30s old ([api.py:619-621](../src/outputs/api.py#L619)) — not a fresh `collector.snapshot()`. So on thin-flow Saturdays the health endpoint can report prices stale while a direct `/api/state` rebuild shows them fresh. Routed to defects (low severity) as a freshness-source inconsistency.


## 7. DASHBOARD

The dashboard is a dependency-light React 18 + Vite app (`react`, `react-dom`, `vite` only — no Tailwind, no Recharts; inline styles and a hand-rolled SVG sparkline per CLAUDE.md §3). It is a pure read-only consumer of the Session-7 backend: it owns one WebSocket to `/ws`, renders the live §5 `AtlasState`, and is engineered around a single discipline — **a frozen or disconnected feed must never read as live**. The entry point is [App.jsx](../dashboard/src/App.jsx), state/sync lives in [useAtlasState.js](../dashboard/src/hooks/useAtlasState.js), connection/staleness tuning in [config.js](../dashboard/src/config.js), and design tokens + placeholder-safe formatters in [theme.js](../dashboard/src/theme.js).

### 7.1 Component → AtlasState field map

`App` destructures `{ state, status, isStale, secondsSinceUpdate }` from the hook ([App.jsx:25](../dashboard/src/App.jsx#L25)) and fans the live §5 fields out to eight presentational components. Every panel reads snake_case fields directly off the §5 state (verified against the running server's `/api/state` shape).

| Component | File | §5 AtlasState field(s) consumed | Notes |
|---|---|---|---|
| **ConnectionStatus** | [ConnectionStatus.jsx](../dashboard/src/components/ConnectionStatus.jsx) | none from state — `status`, `isStale`, `secondsSinceUpdate` (hook-derived) | Always-visible honesty pill; rendered in header ([App.jsx:91](../dashboard/src/App.jsx#L91)) and again in the pre-first-state placeholder ([App.jsx:129](../dashboard/src/App.jsx#L129)). |
| **MacroStrip** | [MacroStrip.jsx](../dashboard/src/components/MacroStrip.jsx) | `dxy`, `us10y`, `btc.cvd`, `session_quality`, `news_risk_level` + `status`/`isStale` | Six cells: DXY, US10Y, BTC CVD, SESSION, NEWS RISK, CONNECTION ([App.jsx:102](../dashboard/src/App.jsx#L102)). |
| **StanceBar** | [StanceBar.jsx](../dashboard/src/components/StanceBar.jsx) | `stance`, `stance_reason`, `session_name`, `session_quality`, `next_event_name`, `next_event_minutes` | The primary readout; `stance` → STANCE_CFG color/glow/label ([App.jsx:134](../dashboard/src/App.jsx#L134)). |
| **AssetPanel (BTC)** | [AssetPanel.jsx](../dashboard/src/components/AssetPanel.jsx) | `btc.{price,change_1h,change_24h,spark,vwap,above_vwap,atr_pct,is_stale}`, `btc_bias`, `btc_bias_strength`, `btc_bias_reason` | accent `C.blue`, label "BTC / USDT · BINANCE" ([App.jsx:145](../dashboard/src/App.jsx#L145)). |
| **AssetPanel (XAU)** | [AssetPanel.jsx](../dashboard/src/components/AssetPanel.jsx) | `xau.{…}`, `xau_bias`, `xau_bias_strength`, `xau_bias_reason` | accent `C.gold`, label "XAU / USD · via PAXG" — honest about the PAXG proxy ([App.jsx:154-155](../dashboard/src/App.jsx#L154)). |
| **NewsRiskMeter** | [NewsRiskMeter.jsx](../dashboard/src/components/NewsRiskMeter.jsx) | `news_risk_level`, `next_event_name`, `next_event_minutes` | Arc gauge + standdown rule rows ([App.jsx:164](../dashboard/src/App.jsx#L164)). |
| **SessionTimeline** | [SessionTimeline.jsx](../dashboard/src/components/SessionTimeline.jsx) | `day_schedule[].{name,start,end,display_quality,status}` | 10 Dhaka windows; color from `display_quality`, "NOW"/✓ from `status` ([App.jsx:175](../dashboard/src/App.jsx#L175)). |
| **EventTimeline** | [EventTimeline.jsx](../dashboard/src/components/EventTimeline.jsx) | `today_events[].{name,time,tier,btc_dir,xau_dir,status}` + `next_event_minutes` | §8 direction arrows; "next"/"done" emphasis ([App.jsx:178](../dashboard/src/App.jsx#L178)). |
| **AlertFeed** | [AlertFeed.jsx](../dashboard/src/components/AlertFeed.jsx) | `active_alerts[].{type,time,msg}` | Icon derived from `type` (live alerts carry no icon field) ([App.jsx:181](../dashboard/src/App.jsx#L181)). |

`day_schedule` and `today_events` are the Step-1 dashboard enrichment fields attached by the api.py rebuild loop (not produced by brain.py); both confirmed present on the live `/api/state`.

### 7.2 The WebSocket sync model (`useAtlasState.js`)

The hook is the heart of Session 8. It exposes `{ state, status, isStale, secondsSinceUpdate, lastUpdate }` and manages exactly one socket inside a single `useEffect` keyed on `wsUrl` ([useAtlasState.js:45](../dashboard/src/hooks/useAtlasState.js#L45)).

**Socket event handling:**

| Event | Handler behaviour | Reference |
|---|---|---|
| `onopen` | Reset `attemptRef` to 0 (recovered → reset backoff), `setStatus("live")` | [useAtlasState.js:73](../dashboard/src/hooks/useAtlasState.js#L73) |
| `onmessage` | `JSON.parse(ev.data)` → `setState`, stamp `lastMessageTimeRef = Date.now()`, `setSecondsSinceUpdate(0)`, `setStatus("live")`. A malformed frame is swallowed in `catch` — last good state is kept | [useAtlasState.js:79](../dashboard/src/hooks/useAtlasState.js#L79) |
| `onerror` | Defensively `ws.close()` so the reconnect path (via `onclose`) runs exactly once | [useAtlasState.js:92](../dashboard/src/hooks/useAtlasState.js#L92) |
| `onclose` | If not unmounted → `scheduleReconnect()` | [useAtlasState.js:102](../dashboard/src/hooks/useAtlasState.js#L102) |

**Capped exponential backoff** ([useAtlasState.js:51-60](../dashboard/src/hooks/useAtlasState.js#L51)):

```
attempt  = attemptRef.current
status   = attempt >= RECONNECT_MAX_ATTEMPTS ? "disconnected" : "reconnecting"
backoff  = min(RECONNECT_MAX_MS, RECONNECT_BASE_MS * 2 ** attempt)
attemptRef.current = attempt + 1
setTimeout(connect, backoff)
```

With the config constants `RECONNECT_BASE_MS = 1000`, `RECONNECT_MAX_MS = 15000`, `RECONNECT_MAX_ATTEMPTS = 6` ([config.js:25-27](../dashboard/src/config.js#L25)) the delay sequence is **1s, 2s, 4s, 8s, 15s (capped from 16s), 15s, 15s…**. After the 6th attempt the pill flips to "disconnected" but the loop **keeps retrying at the 15s cap**, so a backend that returns is picked up automatically. A constructor throw (`new WebSocket` failure) also routes into `scheduleReconnect()` ([useAtlasState.js:67](../dashboard/src/hooks/useAtlasState.js#L67)).

**Connection-honesty states.** The hook produces four `status` values; ConnectionStatus and MacroStrip combine them with `isStale` into five user-facing meanings, ranked so a dropped/dead socket outranks staleness which outranks healthy:

| Pill state | Condition | Color | ConnectionStatus copy |
|---|---|---|---|
| Connecting | `status === "connecting"` (never connected; hollow dot) | muted | "Connecting to ATLAS…" |
| LIVE | `status === "live"` and not stale | green | "LIVE · updated Ns ago" |
| STALE | `status === "live"` and `isStale` | amber | "STALE · no update in Ns — data may be out of date" |
| RECONNECTING | `status === "reconnecting"` (pulsing dot) | amber | "RECONNECTING… last update Ns ago" |
| DISCONNECTED | `status === "disconnected"` (pulsing dot) | red | "DISCONNECTED · backend unreachable — start the ATLAS service" |

(See [ConnectionStatus.jsx:18-37](../dashboard/src/components/ConnectionStatus.jsx#L18); MacroStrip mirrors the same ladder at [MacroStrip.jsx:13-26](../dashboard/src/components/MacroStrip.jsx#L13).)

**The 1s ticker → `secondsSinceUpdate` → `isStale` (catching a silently dead socket).** A `setInterval` independent of socket events runs every 1000ms ([useAtlasState.js:112-115](../dashboard/src/hooks/useAtlasState.js#L112)):

```
if (lastMessageTimeRef.current == null) return;       // before first message
setSecondsSinceUpdate(floor((Date.now() - lastMessageTimeRef.current) / 1000));
```

`isStale` is then derived purely from elapsed time, NOT from socket events ([useAtlasState.js:132](../dashboard/src/hooks/useAtlasState.js#L132)):

```
isStale = secondsSinceUpdate != null && secondsSinceUpdate > STALE_THRESHOLD_S   // 65s
```

This is the key safety property: if the TCP socket stays `OPEN` but the server stops pushing (a silently dead-but-open connection), no `onclose`/`onerror` ever fires, yet `secondsSinceUpdate` keeps climbing and crosses `STALE_THRESHOLD_S = 65` ([config.js:28](../dashboard/src/config.js#L28)) — flipping the pill to STALE and desaturating the panels. The threshold is documented as ≈2× the 30s heartbeat: one missed beat is tolerated, two means the data is stale. `lastUpdate` formats the last-message timestamp in Asia/Dhaka per CLAUDE.md §2 ([useAtlasState.js:133-139](../dashboard/src/hooks/useAtlasState.js#L133)).

**Cleanup / StrictMode safety.** The effect's teardown sets `unmountedRef = true`, clears the stale interval and any pending reconnect timer, then **nulls `ws.onclose` before calling `ws.close()`** so the intentional teardown does not trigger a reconnect ([useAtlasState.js:117-129](../dashboard/src/hooks/useAtlasState.js#L117)). Every callback guards on `unmountedRef.current` first, so React 18 StrictMode's dev mount/unmount/remount leaves no zombie socket.

### 7.3 Staleness end-to-end (server heartbeat → desaturation → badges)

The full chain, with the server side anchored on `STATE_REBUILD_SECONDS = 30` ([settings.py:189](../config/settings.py#L189)):

1. **Server** rebuilds the AtlasState and broadcasts it over `/ws` every ~30s (the single-writer heartbeat; live-verified BTC moving between two pulls).
2. **WS push → hook**: `onmessage` stamps `lastMessageTimeRef`, zeroes `secondsSinceUpdate`, sets `status="live"`.
3. **Client ticker** increments `secondsSinceUpdate` every second; under a healthy 30s beat it oscillates 0→~30→0 and stays well under 65, so `isStale` is `false`.
4. **Global desaturation**: `App` computes `dimmed = status !== "live" || isStale` ([App.jsx:44](../dashboard/src/App.jsx#L44)) and passes it to both AssetPanels. When dimmed (or the asset's own `is_stale`), the panel renders at `opacity: 0.62` and `filter: saturate(0.55)` ([AssetPanel.jsx:49,68-69](../dashboard/src/components/AssetPanel.jsx#L49)). Numbers stay visible (last-known is useful) but are visibly not-current.
5. **Per-asset `is_stale` badging (Session 2 guard carried to UI)**: independent of connection health, each AssetPanel reads its snapshot's own `is_stale`. If `true` it draws an amber border (`${C.amber}55`) and a "STALE" pill next to the label ([AssetPanel.jsx:48-49,63,89-102](../dashboard/src/components/AssetPanel.jsx#L89)). So even on a fully live socket, a frozen BTC or PAXG price is badged stale on just that panel — the live run showed both `is_stale: false`, so neither was badged.

### 7.4 Honesty audit (no mock, honest placeholders)

- **No MOCK_STATE remains.** A repo-wide search for `MOCK_STATE`/`mockState`/`MOCK` across `dashboard/` returns no matches; only design-lineage comments referencing the original mock survive (e.g. [theme.js:2](../dashboard/src/theme.js#L2), [AssetPanel.jsx:40](../dashboard/src/components/AssetPanel.jsx#L40), [MacroStrip.jsx:2-9](../dashboard/src/components/MacroStrip.jsx#L2)). The MacroStrip comment documents that the mock's invented BTC dominance, Fear & Greed, and funding rate were deliberately removed and replaced with real backend fields.
- **DXY / US10Y honest "—".** `dxy` and `us10y` are `null` on the live state (deferred enrichment, never wired). The MacroStrip renders them via a `typeof === "number"` guard: a non-number yields the `PLACEHOLDER = "—"` in the dim color, never a fabricated value ([MacroStrip.jsx:31-32](../dashboard/src/components/MacroStrip.jsx#L31); `fmt` guard at [theme.js:60-63](../dashboard/src/theme.js#L60)). All formatters (`fmt`, `fmtMin`, `fmtSigned`) return "—" for missing/non-finite input.
- **No fabricated news score.** NewsRiskMeter maps `news_risk_level` to an arc fraction via `RISK_ARC = { LOW:0.16, MEDIUM:0.5, HIGH:0.8, CRITICAL:0.97 }` ([theme.js:45](../dashboard/src/theme.js#L45)) — a display mapping, explicitly not a numeric score; the gauge centre shows the one real number, minutes-to-event (or "—"/"NO EVENT").
- **Spark draws nothing fabricated** when fewer than 2 points exist — it keeps the slot but renders an empty SVG ([AssetPanel.jsx:5-8](../dashboard/src/components/AssetPanel.jsx#L5)).

### 7.5 Serving model (StaticFiles mount + WS_URL derivation)

**Backend mount** (in [api.py](../src/outputs/api.py)): `_DIST_DIR = <repo>/dashboard/dist` and `_DIST_INDEX = _DIST_DIR/index.html` are resolved at import ([api.py:80-81](../src/outputs/api.py#L80)). Routes are registered explicitly first, then the static catch-all is mounted **last and guarded on `_DIST_DIR.is_dir()`** ([api.py:666-668](../src/outputs/api.py#L666)):

```python
if _DIST_DIR.is_dir():
    app.mount("/", StaticFiles(directory=str(_DIST_DIR), html=True), name="dashboard")
```

- `GET /` returns `FileResponse(index.html)` when a build exists, else the advisory JSON index ([api.py:591-605](../src/outputs/api.py#L591)).
- Because `/`, `/api/*`, and `/ws` are declared before the mount, they take precedence; the `StaticFiles` catch-all only serves built assets (`/assets/...`), with `html=True` giving SPA-style index fallback for unknown sub-paths.
- In dev with no `dist/`, the mount is simply skipped and the API serves JSON only — Vite's dev server on `:5173` hosts the UI separately. The live run confirmed the dashboard served from `dist` at `GET /`.

**WS_URL derivation** ([config.js:10-19](../dashboard/src/config.js#L10)) is origin-aware so the same build works on localhost and over the LAN:

```
if no window            -> ws://127.0.0.1:8000/ws            (SSR / non-browser default)
if port is 5173 or 3000 -> ws://127.0.0.1:8000/ws            (Vite/CRA dev → talk to FastAPI :8000)
otherwise               -> {ws|wss}://{hostname[:port]}/ws   (same-origin: FastAPI one-command serve)
```

The protocol upgrades to `wss:` when the page is served over `https:`. In the one-command mode (`python -m src.main` serving the built dashboard same-origin on :8000), the WS resolves to the same host:port `/ws`, so it works from a phone on the LAN without reconfiguration.


## 8. PERFORMANCE

ATLAS runs as ONE Python process, ONE asyncio event loop. `python -m src.main` configures logging then hands the import string `"src.outputs.api:app"` to uvicorn, which owns the loop and drives the FastAPI lifespan ([main.py:53](../src/main.py#L53), [main.py:49-58](../src/main.py#L49)). Everything else — the Binance price WebSocket, the breaking-news poll, the calendar refresh, the 06:00 morning brief, and the state-rebuild heartbeat — runs as cooperatively-scheduled coroutines on that single loop. There is no thread pool, no multiprocessing, no external queue/broker.

### 8.1 Async architecture: the single-writer model

The correctness backbone is **single-writer state ownership** ([api.py:9-17](../src/outputs/api.py#L9)):

- The `PriceCollector` is the only writer of its per-asset `AssetState` ([prices.py:263](../src/collectors/prices.py#L263)).
- The news monitor is the only writer of the in-memory `_recent_store` ([news.py:78](../src/collectors/news.py#L78)).
- ONE `_rebuild_loop` is the only writer of the shared `AtlasState` ([api.py:397-418](../src/outputs/api.py#L397)). It READS the collectors via their sync interfaces, builds a COMPLETE new dict, and swaps it into `StateHolder` by a single reference assignment ([api.py:120-123](../src/outputs/api.py#L120), [api.py:412](../src/outputs/api.py#L412)). The held dict is never mutated in place, so any reader (HTTP `GET /api/state`, WS broadcast) always observes a whole, self-consistent state. Under a single-threaded event loop a reference read/write is atomic, so this is safe without locks.

### 8.2 Background tasks and startup ordering

The lifespan ([api.py:461-554](../src/outputs/api.py#L461)) executes a strict ordered startup BEFORE the server accepts connections — the order IS the correctness:

| Step | Action | Code |
|---|---|---|
| 1-2 | Create `PriceCollector`, launch `collector.run()` task | [api.py:503-505](../src/outputs/api.py#L503) |
| 3 | `wait_for_collector_ready` (both symbols live, or `STARTUP_READY_TIMEOUT`) | [api.py:508](../src/outputs/api.py#L508) |
| 4 | `await refresh_calendar(now)` — one fetch so events are live | [api.py:512](../src/outputs/api.py#L512) |
| 5 | `await poll_once(first_pass=True)` — silent-seed the news store | [api.py:517](../src/outputs/api.py#L517) |
| 6 | Build the FIRST `AtlasState` synchronously → holder never serves `None` | [api.py:521](../src/outputs/api.py#L521) |
| 7 | ONE shared `AsyncIOScheduler` for calendar refresh + 06:00 brief | [api.py:525-528](../src/outputs/api.py#L525) |
| 8 | Launch `_news_monitor_loop` + `_rebuild_loop` background tasks | [api.py:532-537](../src/outputs/api.py#L532) |

So there are exactly **three long-lived `asyncio.create_task` coroutines** (price collector, news monitor, rebuild heartbeat) plus one APScheduler driving two cron/interval jobs. Live run ground truth confirms `/api/state` is served immediately and never 503s once up.

On shutdown ([api.py:542-554](../src/outputs/api.py#L542)): collector `stop()`, every task `cancel()`, scheduler `shutdown(wait=False)`, then `asyncio.gather(..., return_exceptions=True)` swallows `CancelledError` — "no tasks left dangling".

A `testing` flag short-circuits the entire live startup ([api.py:494-500](../src/outputs/api.py#L494)) so the offline `TestClient` runs with a pre-seeded synthetic state — no network in tests.

### 8.3 The ~30s heartbeat

`_rebuild_loop` sleeps `STATE_REBUILD_SECONDS` FIRST, then rebuilds and broadcasts ([api.py:408-413](../src/outputs/api.py#L408)). Because the first state is built synchronously at startup, the next update lands one interval later — exactly the cadence the dashboard expects.

```python
# config/settings.py
STATE_REBUILD_SECONDS = 30   # rebuild loop cadence — the single-writer heartbeat
NEWS_POLL_SECONDS      = 120  # news monitor loop cadence
CALENDAR_REFRESH_MINUTES = 30 # APScheduler calendar re-fetch
STARTUP_READY_TIMEOUT  = 20   # max wait for collector to seed/go live
NEWS_FEED_WINDOW_MINUTES = 180 # breaking alerts surfaced on the dashboard feed
```
([settings.py:189-193](../config/settings.py#L189)). Live: BTC moved 60411 → 60383 between two WS pulls ~30s apart — heartbeat confirmed live.

Each cycle is wrapped in `try/except` that re-raises `CancelledError` but logs-and-continues on anything else ([api.py:414-417](../src/outputs/api.py#L414)) — one bad rebuild never kills the heartbeat. The news loop mirrors this ([api.py:434-437](../src/outputs/api.py#L434)).

### 8.4 Resource profile

**One rebuild cycle is CPU-only over in-memory data — NO NETWORK in the hot path.** `_build_current_state` ([api.py:366-394](../src/outputs/api.py#L366)) calls:

- `collector.snapshot(BTC/XAU)` — pure recompute over the in-memory deque ([prices.py:429](../src/collectors/prices.py#L429)). Each snapshot does, over ≤288 klines: `compute_atr` (O(n)), `_rolling_atr_series` + `compute_atr_percentile` (**O(n·period)** — the heaviest piece: ~288×14 ≈ 4k float ops), `compute_vwap` (O(n)), `build_sparkline` (O(n)). Two assets → a few thousand float ops per cycle. Negligible at a 30s cadence.
- `build_atlas_state` — pure functions only; `get_next_tier1_event` reads the in-memory calendar cache, `get_session_state` is a dict lookup ([brain.py:448](../src/engine/brain.py#L448)).
- `get_recent_alerts` / `merge_breaking_alerts` — in-memory list filters ([news.py:359](../src/collectors/news.py#L359), [api.py:259](../src/outputs/api.py#L259)).
- `get_day_schedule` / `build_today_events` over the cached calendar — in-memory ([api.py:390-393](../src/outputs/api.py#L390)).

Confirmed against live `/api/health`: `seconds_since_state_update` = 2 on a fresh pull, `status: "ok"`, uptime ~18k s — the loop keeps pace effortlessly.

**WS broadcast cost** ([api.py:161-176](../src/outputs/api.py#L161)): iterates a *copy* of the client list, sends `send_json(state)` to each in isolation inside `try/except`, collects failures, and prunes them AFTER the loop. Cost is O(clients × serialize). One broken client never blocks delivery to the healthy ones. Live: 1 dashboard client.

**Memory — bounded by design:**

- **Kline deques ARE bounded.** `AssetState.klines` is `deque(maxlen=KLINE_SEED_LIMIT)` (288) ([prices.py:254](../src/collectors/prices.py#L254)); the REST re-seed also rebuilds it with `maxlen=KLINE_SEED_LIMIT` ([prices.py:344-346](../src/collectors/prices.py#L344)). `_upsert_kline` relies on `maxlen` to drop the oldest candle ([prices.py:235-246](../src/collectors/prices.py#L235)). So memory is fixed at ~288 small dicts × 2 assets regardless of uptime.
- **News store IS pruned.** `_prune_store(now)` runs at the top of every `poll_once`, dropping items whose `seen_at` is older than `NEWS_DEDUP_TTL_MINUTES` (180) ([news.py:185-188](../src/collectors/news.py#L185), [news.py:215](../src/collectors/news.py#L215)). Bounded by feed volume in a 180-minute window.
- **`ConnectionManager` prunes dead clients** during broadcast ([api.py:174-175](../src/outputs/api.py#L174)) and on WS disconnect/error ([api.py:654-657](../src/outputs/api.py#L654)).

**No unbounded growth anywhere** in the audited modules. `app.state.background_tasks` is a fixed-length list (3 entries).

### 8.5 Blocking calls and bottlenecks

- **No sync/blocking I/O on the hot path.** Network is confined to startup and the periodic loops: REST seed + WS via lazily-imported `httpx`/`websockets` ([prices.py:326](../src/collectors/prices.py#L326), [prices.py:371](../src/collectors/prices.py#L371)), news fetch via `httpx` then `feedparser.parse` ([news.py:143-156](../src/collectors/news.py#L143)). All are `await`ed; the rebuild loop touches none of them.
- **One CPU-bound-but-tiny note:** `feedparser.parse(resp.content)` ([news.py:156](../src/collectors/news.py#L156)) is a synchronous parse on the event loop, but it runs only every `NEWS_POLL_SECONDS` (120s) and over small RSS payloads, so it is not a practical stall.
- **WS keep-alive:** the `/ws` endpoint blocks on `receive_text()` purely to detect disconnect; incoming frames are ignored (read-only dashboard) ([api.py:651-653](../src/outputs/api.py#L651)). Binance WS uses `ping_interval=20, ping_timeout=20` ([prices.py:374](../src/collectors/prices.py#L374)).
- **Resilience:** collector reconnects with exponential backoff `min(cap, base·2^attempt)` and RE-SEEDS on every reconnect so a gap never leaves a stale window ([prices.py:294-316](../src/collectors/prices.py#L294), [prices.py:168-174](../src/collectors/prices.py#L168)). Staleness is guarded per-asset on `last_message_time` vs `STALE_SECONDS` (30) ([prices.py:442-445](../src/collectors/prices.py#L442)).
- A Windows-specific loop exception handler swallows benign `ConnectionResetError` (WinError 10054) from transport teardown, delegating everything else to the default handler ([api.py:440-458](../src/outputs/api.py#L440)).

### 8.6 Test suite

`python -m pytest -q` → **257 passed in ~1.6s, 0 failed** (one non-fatal `pytest_asyncio` deprecation warning about an unset fixture loop scope). The suite is fast precisely because it never touches the network — async paths are driven through `asyncio.run` on monkeypatched fetch/dispatch, and routes through FastAPI's offline `TestClient`.

| Test file | Count | Covers |
|---|---|---|
| test_config.py | 15 | settings/secret loading, fallback calendar |
| test_session.py | 38 | session window lookup, downgrade pipeline, tz |
| test_prices.py | 28 | Layer-A pure funcs (CVD rule, ATR, VWAP, percentile, sparkline, backoff) |
| test_brain.py | 48 | bias, news-risk boundaries, every stance rule + priority, alerts, full assembly |
| test_calendar.py | 33 | parse/tier/bias, enrich, week-range, merge, fetch-[]-on-error, fallback parity |
| test_scorer.py | 34 | normalize/tiering/scoring/direction/dedup |
| test_news.py | 9 | silent seed, dedup, age-guard, gate, get_recent_alerts, Type-C format |
| test_api.py | 24 | StateHolder swap, ConnectionManager prune, assemble_health, merge, readiness, routes + WS via TestClient |
| test_telegram.py | 28 | Layer-A formatting + missing-secret no-op |

**WARNING:** CLAUDE.md's Progress Log (Session 8) claims **254** tests green; the suite now actually reports **257**. The count drifted (test_api.py grew to 24 vs the "21" cited in the Session 7 log) but the Progress Log was not updated. Functionally healthy — only the documented number is stale.

**What IS covered:** every pure (Layer A) function in every module; the FastAPI routes and WS handshake in-process via `TestClient`; `ConnectionManager.broadcast` pruning a broken client ([test_api.py:136](../tests/test_api.py#L136)); `wait_for_collector_ready` both-live/never-live ([test_api.py:264](../tests/test_api.py#L264)); the news poll pipeline against monkeypatched feeds ([test_news.py:79](../tests/test_news.py#L79)).

**What is NOT covered (by design):** real network I/O (no live Binance WS, no real `httpx`/`feedparser` fetch — `fetch_feed` and `dispatch_breaking_alert` are monkeypatched); the live `PriceCollector.run()` reconnect/re-seed loop and `_consume`/`_handle_message` routing (only the pure helpers are unit-tested, not the async streaming body); the real `_rebuild_loop`/`_news_monitor_loop` background coroutines (the rebuild logic is exercised only via `_build_current_state`/`build_atlas_state`, never the sleeping loop); multi-cycle WS heartbeat beyond a single TestClient send; and all visual/dashboard React behavior. These are validated by the manual live demos (`python -m src.<module>`) rather than the automated suite.


---

## 9. SUMMARY — Strengths, Limitations, Tuning, Defects

This closing section synthesizes the eight analyses above. The **Tuning** and
**Defects** lists are recommendations only — no code has been changed. Each item
notes its location and a one-line proposed action for review.

### ✅ STRENGTHS — what is robust and proven

- **Single-writer state model.** Exactly one rebuild loop writes `AtlasState` via an
  atomic reference swap ([api.py:397](../src/outputs/api.py#L397)); readers (HTTP/WS)
  only ever read a whole, self-consistent dict. No in-place mutation, no lock needed.
- **Layered purity discipline, end to end.** Every module splits a pure, network-free,
  clock-free Layer A (hammered by tests) from a thin async Layer B. This is why the
  brain, scorer, session, and calendar logic are deterministically unit-testable —
  **257 tests pass** with no network.
- **Graceful degradation is real, not aspirational.** Verified in code: the price
  collector re-seeds on every reconnect with exponential backoff; the calendar falls
  back to a 31-event hardcoded calendar behind a sanity gate (cache seeded to hardcoded
  at import, so it is *never* blind); each RSS feed degrades to `[]` independently;
  Telegram/Discord senders never raise. The live `/api/health` honestly reports
  `degraded` when any leg is down.
- **Staleness honesty.** A frozen price is never shown as live — the per-asset
  `is_stale` guard ([prices.py:442](../src/collectors/prices.py#L442)) propagates to
  the stance (blocks AGGRESSIVE) and to the dashboard (panel desaturation + STALE badge).
- **Honest placeholders.** No fabricated data: DXY/US10Y render `—`, the sparkline
  draws nothing when empty, and `MOCK_STATE` is fully removed from the dashboard.
- **The §2 hard rule is encoded once and correctly.** `is_buyer_maker=True → negative
  CVD` lives in a single function ([prices.py:68](../src/collectors/prices.py#L68)).
- **The §8 CPI/PCE divergence is implemented** (BTC↓ / XAU↑ checked first) in both the
  calendar enrichment and the alert feed.
- **Self-normalizing volatility.** `ATR_SPIKE_PERCENTILE` ranks each asset's ATR against
  *its own* trailing distribution, so the one shared threshold is appropriate for both
  BTC and PAXG despite their ~19× raw-volatility gap (see Tuning note T-ATR).

### ⚠️ KNOWN LIMITATIONS — already-documented v1 tradeoffs (not defects)

These are explicitly acknowledged in the code/spec and are listed so they are not
mistaken for bugs:

- **CVD is sign-only in bias.** Magnitude is discarded; the order-flow vote is a fixed
  ±0.15 ([brain.py:119-122](../src/engine/brain.py#L119)). Bounded impact: a sign flip
  moves strength ≤15, below the NEUTRAL band (20).
- **News scoring uses keyword severity, not surprise magnitude.** `forecast`/`previous`/
  `actual` are captured but not yet used to scale conviction ([scorer.py:183](../src/engine/scorer.py#L183), [calendar.py:267](../src/collectors/calendar.py#L267)).
- **VWAP is rolling ~24h-anchored, not session-anchored** ([prices.py:126](../src/collectors/prices.py#L126)).
- **ATR is a simple mean of True Ranges, not Wilder's smoothing** ([prices.py:82](../src/collectors/prices.py#L82)).
- **BTC ATR is the desk-wide volatility proxy** for both the session downgrade and the
  stance ATR rule; XAU's ATR percentile is computed but not consumed in decisions
  ([brain.py:473-498](../src/engine/brain.py#L473)).
- **News risk surfaces Tier 1 only** this session; Tier 2/3 do not scale the level
  ([brain.py:233](../src/engine/brain.py#L233)).
- **DXY / US10Y enrichment is deferred** — passed `None` end-to-end ([api.py:379](../src/outputs/api.py#L379)).
- **Telegram/Discord delivery depends on `.env` secrets** — the send path no-ops
  gracefully when absent (creds are present and working per the live environment).

### 🔧 TUNING RECOMMENDATIONS — prioritized (BTC vs PAXG focus)

The central finding: **the bias engine is volatility-calibrated for BTC and applies the
same normalization to PAXG, which systematically suppresses gold's conviction.** Live
proof: on a +0.77% 24h move XAU read `NEUTRAL 3`, while BTC read `BULLISH 32` on +1.76%.
Gold's percentage moves are ~3–5× smaller than BTC's, so BTC-tuned "full-vote" thresholds
keep PAXG pinned near NEUTRAL. The highest-value fixes give PAXG its own scale.

> Implementation shape for all per-asset items: add a `symbol` argument to
> `compute_asset_bias` (and per-symbol constants in `settings.py`), then normalize each
> signal against that asset's own scale. None of these are bugs — they are calibration.

**HIGH priority**

- **T1 — Per-asset bias full-vote percentages.** `BIAS_VWAP_FULL_PCT=1.0`,
  `BIAS_MOMENTUM_FULL_PCT=1.0`, `BIAS_TREND_FULL_PCT=3.0` are shared
  ([settings.py:73-75](../config/settings.py#L73)). Suggested PAXG values: VWAP ≈ 0.4,
  momentum ≈ 0.3, trend ≈ 1.5 (keep BTC as-is). *Rationale:* a 1%/1h or 3%/24h move is
  routine for BTC but extreme for gold; the shared scale mutes 3 of PAXG's 4 bias signals.
  This is the single most impactful BTC-vs-PAXG change.

**MEDIUM priority**

- **T2 — Magnitude-aware / per-asset CVD.** `BIAS_WEIGHT_CVD=0.15` on sign-only is
  identical for both assets ([brain.py:150](../src/engine/brain.py#L150)); PAXG CVD
  (~3.7) is ~20× smaller than BTC's (~73.6), so a single thin print flips gold's flow
  vote with full authority. Either normalize CVD by each asset's rolling distribution or
  lower the PAXG CVD weight (~0.05) / add a min-magnitude gate.
- **T3 — Widen the staleness margin (not per-asset).** `STALE_SECONDS=30` equals
  `STATE_REBUILD_SECONDS=30` ([settings.py:97](../config/settings.py#L97)), leaving zero
  margin: a quiet symbol can flip `is_stale` right at a rebuild boundary and flap. Raise
  `STALE_SECONDS` to ~45–60. *Note:* a *per-asset* threshold would **not** help — both
  symbols ride one combined WebSocket and go stale together (the live run confirmed
  this); the issue is margin, not trade frequency.
- **T4 — Surprise-magnitude weighting.** Use captured `forecast`/`actual` to scale
  bias conviction once populated post-release ([calendar.py:267](../src/collectors/calendar.py#L267))
  — especially valuable for PAXG, which reacts sharply to data shocks.
- **T5 — Per-asset volatility coverage (optional enhancement).** Feed
  `max(btc_atr_pct, xau_atr_pct)` (or an XAU-specific gate) into `get_session_state` /
  `decide_stance` so a gold-only volatility spike can throttle the desk
  ([brain.py:476-498](../src/engine/brain.py#L476)). Currently a documented BTC-proxy
  design; revisit only if gold-specific events should move the stance.

**LOW priority**

- **T6 — Longer PAXG seed window.** `KLINE_SEED_LIMIT=288` (24h) shared; consider ~576
  (48h) for PAXG to stabilize its noisier thin-candle ATR/VWAP ([settings.py:94](../config/settings.py#L94)).
- **T7 — Activate or document the credibility dock.** `SOURCE_CREDIBILITY_DOCK=0.8` but
  the lowest feed weight is already 0.8, so the dock never fires ([settings.py:156](../config/settings.py#L156)). Lower a weak crypto feed below 0.8 or document it as forward-looking.
- **T8 — Harden the calendar country filter.** `CALENDAR_COUNTRY_FILTER="USD"` is an
  exact-string match ([settings.py:111](../config/settings.py#L111)); accept a set
  (`{"USD","US","United States"}`, case-insensitive) so a feed relabel can't silently
  force permanent fallback.
- **T9 — Lift remaining magic-number timeouts into settings.** The Binance REST seed
  (`timeout=10.0`, [prices.py:328](../src/collectors/prices.py#L328)) and the Telegram
  send timeout are the two hard-coded stragglers vs the §11 rule.
- **T10 — Document the dashboard↔server cadence coupling.** `STALE_THRESHOLD_S=65` is
  ~2× the 30s heartbeat; note the dependency so a future heartbeat change re-derives it.

**Explicitly NOT recommended (verified safe to leave):**

- **T-ATR — Keep `ATR_SPIKE_PERCENTILE=80` shared** and the dashboard `atr_pct < 75`
  color cut shared. Because `atr_pct` is a *percentile rank against each asset's own
  history*, it already self-normalizes the ~19× raw-ATR gap. (Several candidate findings
  assumed `atr_pct` was a raw percentage; that is incorrect — see §0/§2/§3.)

### ❌ DEFECTS — verified, prioritized

Each survived adversarial verification against the actual code.

| # | Severity | Defect | Location | Proposed one-line fix |
|---|---|---|---|---|
| D1 | **Major** | Bare `"fomc"` substring in `TIER_1_KEYWORDS` makes Fed-speak / minutes / projections resolve to **Tier 1**, triggering false standdowns in FOMC weeks. `classify_tier` checks Tier 1 before Tier 2 by substring, so "FOMC Member Speaks" and "FOMC Meeting Minutes" (explicitly Tier 2 per §8) match first. | [calendar.py:190](../src/collectors/calendar.py#L190); keyword at [settings.py:208](../config/settings.py#L208) | Replace bare `"fomc"` with specific phrases (`"fomc statement"`, `"fomc press conference"`) so the real decision stays Tier 1 while minutes/speeches fall through to the Tier-2 set. *(Care: bare "fomc" currently also catches the genuine FOMC statement — don't lose that.)* |
| D2 | Minor | Live-sourced **GDP Advance loses its directional bias**: `derive_directional_bias` returns `("mixed","mixed")` for all GDP, but the hardcoded fallback encodes GDP Advance as `("bullish","bearish")`. Since live owns the current week, the same event silently loses its §8 edge depending on source. | [calendar.py:222](../src/collectors/calendar.py#L222) | Return `("bullish","bearish")` when a GDP title also contains `"advance"`. |
| D3 | Minor | **`/api/health` reads staleness from the held state** (up to `STATE_REBUILD_SECONDS=30s` old), not a live snapshot — so freshness can lag reality by ~30s, contradicting the endpoint's "operational truth" purpose. | [api.py:619-621](../src/outputs/api.py#L619) | Source `btc`/`xau` from `collector.snapshot(...)` (as the rebuild loop does) when the collector is present, falling back to held state. |
| D4 | Cosmetic | **Doc drift:** CLAUDE.md §3/§6 say the calendar is "Forex Factory (scrape)", but the code GETs the faireconomy JSON mirror via `resp.json()` (no scraping). | [settings.py:109](../config/settings.py#L109) vs [CLAUDE.md §6](../CLAUDE.md) | Update §3/§6 to "faireconomy weekly JSON feed (Forex Factory data)". |
| D5 | Cosmetic | **Doc drift:** CLAUDE.md §6 lists 3 RSS feeds (CoinDesk/ForexLive/Reuters); the code ships **10** and replaced the dead Reuters agency URL. | [settings.py:119-150](../config/settings.py#L119) vs [CLAUDE.md §6](../CLAUDE.md) | Update the §6 breaking-news row to list the 10 feeds actually shipped. |
| D6 | Cosmetic | **Doc drift:** Progress Log claims "full suite 254" / Session 7 "21 passing"; actual is **257** total and **24** in `test_api.py`. | [CLAUDE.md §13](../CLAUDE.md) | Update Session 8 to "257" and Session 7 to "24 passing". |
| D7 | Cosmetic | `SESSION_QUALITIES` is declared but **not read anywhere in `src/`** (only in tests as a validation oracle). | [settings.py:52](../config/settings.py#L52) | Leave as-is (it is the test oracle), or have `session.py` assert against it. No runtime change. |

**Non-defects worth recording** (raised during the audit, refuted on verification): the
`atr_pct` "percentile vs percent" concern (consistent everywhere — it is a percentile);
the dashboard ATR `"th"` rendering and shared color threshold (correct for a percentile);
the PAXG STALE_SECONDS "trades-less → false-stale" theory (refuted — kline messages keep
liveness and both symbols stale together on one stream); XAU CVD "invisible to user"
(it is surfaced via the bias reason line); `TIER_3_KEYWORDS` unused (intentional Tier-3
catch-all fallback). These are documented in §2–§7 for completeness.

---

*End of report. Recommendations are advisory; no code was modified. Action items from
the 🔧 Tuning and ❌ Defects lists are left for review and selection.*
