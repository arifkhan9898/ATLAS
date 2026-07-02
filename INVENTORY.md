# ATLAS — Code Inventory (transcription, not interpretation)

> Produced by reading every source file. This documents **what the code does**, not
> what module names or CLAUDE.md claim it does. Where the two disagree, the divergence
> is called out in §8. Line numbers are as of this read; re-verify if code moves.

---

## 1. Modules / files and their single responsibility

### Config
| File | Responsibility (as coded) |
|---|---|
| [config/settings.py](config/settings.py) | Single constants store + `.env` loader. Defines symbols, session windows, every threshold/weight, feed URLs, keyword tier lists, and `get_secret()` (warns on missing non-optional secret, returns None). Reads `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `DISCORD_WEBHOOK_URL`, `FRED_API_KEY` at import. |
| [config/events_2026.py](config/events_2026.py) | Hardcoded fallback US-macro calendar for the rest of 2026 (31 events: PCE/NFP/PPI/CPI/FOMC/GDP). Each event is a dict with `event_id`, `datetime_dhaka` (ISO +06:00 string), `tier`, `affects`, `btc_dir_if_hot`, `xau_dir_if_hot`, `forecast`, `previous`. Also exposes `get_events_for_day` / `get_next_tier1_event` over its own list (largely superseded — see §8). |

### Collectors
| File | Responsibility (as coded) |
|---|---|
| [src/collectors/prices.py](src/collectors/prices.py) | Binance price collector for BTCUSDT + PAXGUSDT. Layer A: pure math (`compute_cvd_delta`, `compute_kline_cvd`, `compute_atr`, `compute_atr_percentile`, `compute_vwap`, `compute_change_pct`, `build_sparkline`, `retry_delay`, `_seed_limit`, `_rolling_atr_series`). Layer B: async `PriceCollector` — REST-seeds klines, opens ONE combined WS (`aggTrade`+`kline_5m` for both symbols), reconnects with backoff + re-seed, self-heals cold symbols, exposes sync `snapshot(symbol)`. |
| [src/collectors/calendar.py](src/collectors/calendar.py) | Live economic calendar (faireconomy weekly JSON) with the hardcoded list as fallback. Layer A: `parse_feed_entry`, `classify_tier`, `derive_directional_bias`, `enrich_event`, `current_week_range`, `merge_calendars`. Layer B: module-level `_calendar_cache` (seeded to hardcoded at import), async `fetch_live_calendar`/`refresh_calendar`, sync reads `get_events_for_day`/`get_next_tier1_event`/`get_recent_released_events`, `get_calendar_source`, `schedule_calendar_refresh`. |
| [src/collectors/news.py](src/collectors/news.py) | Breaking-news monitor (Layer B of the news system). Async `fetch_feed` (httpx→feedparser, never raises), `poll_once` (silent-seed, dedup, age-guard, gate, dispatch), `dispatch_breaking_alert` (Telegram+Discord+alert log), `run_monitor` loop, `format_breaking_telegram` (Type C HTML), `get_recent_alerts`, `get_feed_status`. Holds the in-memory `_recent_store` and `_feed_status`. |

### Engine
| File | Responsibility (as coded) |
|---|---|
| [src/engine/session.py](src/engine/session.py) | Pure Dhaka session clock. `get_session_state` (window lookup + ATR→weekend→news downgrade pipeline + binding reason), `current_window_name`, `current_window_open` (CVD anchor), `get_day_schedule` (10 windows with done/active/upcoming + weekend-capped display quality). Fetches nothing. |
| [src/engine/scorer.py](src/engine/scorer.py) | Pure breaking-news brain (Layer A). `normalize_headline`, `match_tier_keywords` (word-boundary, exclusion-stripped), `score_headline` (1–5 + noise gates), `infer_news_direction` (theme→BTC/XAU/DXY), `headline_similarity`/`is_duplicate` (Jaccard dedup). |
| [src/engine/brain.py](src/engine/brain.py) | The synthesizer. Layer A pure: `compute_asset_bias`, `compute_news_risk_level`, `decide_stance`, `build_active_alerts`, `_desk_volatility`. Layer B: `build_atlas_state` orchestrates calendar+session+bias+news+stance+alerts into the §5 dict. Imports only config + calendar + session; no network. |
| [src/engine/surprise.py](src/engine/surprise.py) | Pure surprise-magnitude ("T4") layer. `parse_econ_value`, `classify_family`, `compute_event_surprise` (measure actual−forecast → conviction level + SIGNED direction). Reads nothing live; wired in by api.py. brain.py does NOT call it. |

### Outputs
| File | Responsibility (as coded) |
|---|---|
| [src/outputs/telegram.py](src/outputs/telegram.py) | Morning Brief (Type A) + Pre-Event Warning (Type B). Layer A pure formatters (`html_escape`, `derive_day_posture`, `compute_blackout_window`, `format_event_line`, `format_session_plan`, `format_bias_line`, `format_morning_brief`, `format_pre_event_warning`, `should_send_pre_event`). Layer B: `send_telegram_message` (httpx, never raises), `generate_and_send_brief` (→ Telegram + Discord mirror + alert log), `check_and_send_pre_event`, `schedule_morning_brief`. |
| [src/outputs/discord.py](src/outputs/discord.py) | Discord webhook mirror. `build_breaking_embed` (Type C embed), `send_discord_alert` (embed), `send_discord_message` (plain content). Both senders never raise, no-op on missing URL. Imports only config (no cycle with news.py). |
| [src/outputs/alert_log.py](src/outputs/alert_log.py) | Append-only JSONL alert history (`data/alerts_log.jsonl`). `record_alert` (Dhaka-stamped, NEVER raises), `read_alerts`, `alert_log_summary`. Observational only — not on any decision path. |
| [src/outputs/api.py](src/outputs/api.py) | FastAPI + WebSocket server + orchestration. Layer A: `StateHolder`, `ConnectionManager`, `assemble_health`, `merge_breaking_alerts`, `merge_event_reactions`, `build_today_events`, `event_reaction_to_alert`, `wait_for_collector_ready`. Layer B: `lifespan` (startup ordering + shutdown), `_rebuild_loop` (single writer heartbeat), `_news_monitor_loop`, routes (`/`, `/api/state`, `/api/health`, `/ws`), static dashboard mount. |
| [src/main.py](src/main.py) | Thin launcher. Configures UTF-8 stdout/stderr + logging, quiets httpx, runs `uvicorn.run("src.outputs.api:app", host, port)`. All lifecycle is in api.py's lifespan. |

### Dashboard (React / Vite)
| File | Responsibility (as coded) |
|---|---|
| [dashboard/src/main.jsx](dashboard/src/main.jsx) | React entry; renders `<App>` in `<StrictMode>`. |
| [dashboard/src/App.jsx](dashboard/src/App.jsx) | Layout + live Dhaka clock; consumes `useAtlasState`, computes `dimmed = status !== "live" || isStale`, wires all panels. |
| [dashboard/src/hooks/useAtlasState.js](dashboard/src/hooks/useAtlasState.js) | THE WS hook — owns the socket, reconnect backoff, and the 1s staleness ticker. Returns `{state, status, isStale, secondsSinceUpdate, lastUpdate}`. |
| [dashboard/src/config.js](dashboard/src/config.js) | WS URL derivation (dev :5173/:3000 → :8000; else same-origin), reconnect + `STALE_THRESHOLD_S=65`, `STANDDOWN_MINUTES=30`/`CAUTION_MINUTES=90`. |
| [dashboard/src/theme.js](dashboard/src/theme.js) | Design tokens + colour maps + placeholder-safe formatters (`fmt`, `fmtMin`, `fmtSigned` — non-numeric → `—`). |
| [dashboard/src/components/ConnectionStatus.jsx](dashboard/src/components/ConnectionStatus.jsx) | Always-visible honesty pill: connecting/live/stale/reconnecting/disconnected. |
| [dashboard/src/components/MacroStrip.jsx](dashboard/src/components/MacroStrip.jsx) | Top strip: DXY, US10Y, BTC CVD, XAU CVD, session quality, news risk, connection. |
| [dashboard/src/components/StanceBar.jsx](dashboard/src/components/StanceBar.jsx) | The stance banner (AGGRESSIVE/CAUTIOUS/STANDDOWN + reason + session + next event). |
| [dashboard/src/components/AssetPanel.jsx](dashboard/src/components/AssetPanel.jsx) | Per-asset price/spark/bias/VWAP/ATR panel; badges per-asset `is_stale`. |
| [dashboard/src/components/NewsRiskMeter.jsx](dashboard/src/components/NewsRiskMeter.jsx) | Arc gauge (risk level→arc position; centre = minutes-to-event) + standdown-rule dots. |
| [dashboard/src/components/SessionTimeline.jsx](dashboard/src/components/SessionTimeline.jsx) | 10 windows from `day_schedule`, coloured by `display_quality`. |
| [dashboard/src/components/EventTimeline.jsx](dashboard/src/components/EventTimeline.jsx) | Today's events from `today_events` with tier + §8 arrows + done/next status. |
| [dashboard/src/components/AlertFeed.jsx](dashboard/src/components/AlertFeed.jsx) | `active_alerts` feed; icon derived from `type`. |

---

## 2. The exact synthesis logic in the "brain"

Entry point: [`build_atlas_state(now, btc_snapshot, xau_snapshot, dxy=None, us10y=None)`](src/engine/brain.py#L502). Steps in order:

**Step 0 — time.** `dhaka_now = _ensure_aware_dhaka(now)` (naive→localize Dhaka; aware→convert) — [brain.py:522](src/engine/brain.py#L522).

**Step 1 — next Tier-1 event.** `event, minutes = get_next_tier1_event(dhaka_now)` from the calendar cache — [brain.py:525](src/engine/brain.py#L525). Returns `(None, None)` if no future Tier-1 remains. **Only Tier-1 events are ever returned** (calendar filters `tier == 1`).

**Step 2 — desk volatility proxy + session slice.**
- `vol_proxy = _desk_volatility(btc_atr_pct, xau_atr_pct)` — [brain.py:532](src/engine/brain.py#L532). Logic ([brain.py:125-142](src/engine/brain.py#L125)): start with `btc_atr_pct`; replace with `xau_atr_pct` only if `xau_atr_pct >= ATR_SPIKE_PERCENTILE_XAU (85)` AND it exceeds the BTC value (or BTC is None). Returns the binding (max) value or None.
- `sess = get_session_state(dhaka_now, next_tier1_minutes=minutes, atr_percentile=vol_proxy)` — [brain.py:533](src/engine/brain.py#L533).

  **Session downgrade pipeline** ([session.py:159-215](src/engine/session.py#L159)), applied in this fixed order on the base quality of the window covering the minute-of-day:
  1. **ATR spike** — if `atr_percentile is not None and > ATR_SPIKE_PERCENTILE (80)`: drop ONE level (GREEN→YELLOW, YELLOW→RED, RED floor).
  2. **Weekend cap** — if Sat/Sun (`weekday() >= 5`): cap at YELLOW (GREEN→YELLOW).
  3. **News floor** — if `next_tier1_minutes is not None and <= SESSION_RED_MINUTES (45)`: force RED (hard, authoritative).
  - Reason precedence for the headline: news_floored → ATR-dropped → weekend-capped → base window reason.

**Step 3 — per-asset bias.** `compute_asset_bias(btc_snapshot, symbol=BTC_SYMBOL)` and `(xau_snapshot, symbol=XAU_SYMBOL)` — [brain.py:540-541](src/engine/brain.py#L540). Full logic ([brain.py:148-218](src/engine/brain.py#L148)):
- Read `price, vwap, change_1h, change_24h, cvd` via `_num` (present-but-None → 0.0), and `is_stale`.
- Per-asset full-vote denominators from `BIAS_FULL_PCT_BY_SYMBOL` (XAU: vwap 0.4, momentum 0.3, trend 1.5; BTC uses the base scalars).
- 4 signals, each clamped to [−1,+1]:
  - `vwap_sig = clamp(((price-vwap)/vwap*100) / vwap_full)` — 0.0 if vwap falsy.
  - `mom_sig = clamp(change_1h / mom_full)`.
  - `trend_sig = clamp(change_24h / trend_full)`.
  - `flow_sig = sign(cvd)` if `abs(cvd) >= CVD_MIN_MAGNITUDE_BY_SYMBOL.get(symbol,0)` else 0 (XAU floor = 1.0). **Sign only — CVD magnitude is discarded.**
- `score = 0.35·vwap + 0.25·mom + 0.25·trend + 0.15·flow`; `strength = round(|score|·100)`.
- Label: `strength < BIAS_NEUTRAL_BAND (20)` → NEUTRAL; else `score>0` → BULLISH, `<0` → BEARISH.
- Reason names top-3 non-flat signals by weighted contribution; NEUTRAL appends "— no clear lean"; stale appends "(last known — data stale)" LAST.

**Step 4 — news risk level.** `compute_news_risk_level(minutes, event_tier)` where `event_tier = event["tier"] if event else None` — [brain.py:544-545](src/engine/brain.py#L544). Logic ([brain.py:269-290](src/engine/brain.py#L269)):
- `minutes is None OR tier != 1` → **LOW**
- `minutes <= 30` → **CRITICAL** · `<= 90` → **HIGH** · `<= 240` → **MEDIUM** · else **LOW**.
- (Because the calendar seam only yields Tier-1 events, the `tier != 1` branch is effectively unreachable in the assembled state — see §8.)

**Step 5 — the single stance.** `any_stale = btc.is_stale OR xau.is_stale`; then `decide_stance(...)` — [brain.py:548-556](src/engine/brain.py#L548). **Exact ladder, first match wins** ([brain.py:293-386](src/engine/brain.py#L293)):

| # | Condition | Result |
|---|---|---|
| 1 | `next_tier1_minutes is not None and <= STANDDOWN_MINUTES (30)` | **STANDDOWN** ("news imminent") |
| 2 | `session_quality == "RED"` | **STANDDOWN** ("dead/forced-red") |
| 3 | `next_tier1_minutes is not None and <= CAUTION_MINUTES (90)` | **CAUTIOUS** ("news approaching") |
| 4 | `atr_percentile is not None and > ATR_SPIKE_PERCENTILE (80)` | **CAUTIOUS** ("volatility spike") |
| 5 | `any_stale` | **CAUTIOUS** ("can't confirm bias") |
| 6 | `session_quality == "GREEN" and max(btc_strength, xau_strength) > BIAS_STRONG (60)` | **AGGRESSIVE** (names strong asset(s)) |
| 7 | else | **CAUTIOUS** (GREEN-but-weak, or moderate session) |

  Notes on the ladder:
  - `atr_percentile` passed into rule 4 is `vol_proxy` (the desk proxy), same value fed to the session.
  - Rule 5 (stale) blocks AGGRESSIVE but **never escalates to STANDDOWN alone**.
  - Interaction: a Tier-1 at 31–45 min does NOT trip rule 1 (>30) but DOES force session RED via the news floor (≤45), so rule 2 fires → STANDDOWN. Effective news-driven standdown boundary is therefore **45 min** (via session), while rule 1 gives the more specific "≤30m" reason inside 30.

**Step 6 — alert feed.** `build_active_alerts({...})` — [brain.py:560-572](src/engine/brain.py#L560). Emits only currently-true alerts, ordered DANGER → WARNING → SUCCESS, with an INFO fallback if none fired ([brain.py:389-496](src/engine/brain.py#L389)):
- **DANGER** per stale asset ("BTC/PAXG price data stale").
- **WARNING** Tier-1 within `CAUTION_MINUTES` (with standdown time; appends the §8 hot-CPI/PCE divergence note if name contains "cpi"/"pce").
- **WARNING** if `btc atr_pct > ATR_SPIKE_PERCENTILE (80)` (uses **raw BTC snapshot atr**, not vol_proxy).
- **WARNING** if `xau atr_pct > ATR_SPIKE_PERCENTILE_XAU (85)` (raw XAU atr).
- **SUCCESS** if `stance == "AGGRESSIVE"` (both same non-NEUTRAL bias, or the stronger asset).
- **INFO** fallback ("clean price structure") only when the feed would otherwise be empty.

**Step 7 — assemble the §5 dict.** `standdown_active = stance == "STANDDOWN"`; `standdown_reason = stance_reason if standdown_active else None`. Logs WARNING on STANDDOWN or any WARNING/DANGER alert, else INFO. Returns the full §5 shape ([brain.py:585-621](src/engine/brain.py#L585)) — session, news risk, per-asset bias, raw `btc`/`xau` snapshots, `dxy`/`us10y` pass-through (None), stance, `active_alerts`, `last_updated` (ISO).

**Post-brain merges (in api.py, NOT brain.py)** — [`_build_current_state`](src/outputs/api.py#L402):
- `state["active_alerts"] = merge_breaking_alerts(state["active_alerts"], get_recent_alerts(now, 180))` — dispatched breaking items → §5 alerts (score 5→DANGER else WARNING), de-duped by msg.
- `state["day_schedule"] = get_day_schedule(now)`.
- `state["today_events"] = build_today_events(get_events_for_day(now), now, next_event_name)`.
- Surprise reactions: `compute_event_surprise` over `get_recent_released_events(now, 120)`, dropping `level == "INLINE"`; merged onto alerts (`SHOCK`→DANGER else WARNING) and surfaced as `state["event_reaction"]` (last = most recent).

---

## 3. The two economic-calendar sources

### Source A — hardcoded ([config/events_2026.py](config/events_2026.py))
- A Python list `EVENTS_2026` of 31 dicts (only releases still upcoming as of build date 2026-06-25). Each built by `_event(...)` ([events_2026.py:41-67](config/events_2026.py#L41)): `event_id = {TYPE}_{YYYY}_{MM}_{DD}`, `name`, `datetime_dhaka` (ISO string with **+06:00**), `tier` (hand-assigned 1 or 2), `affects=["BTCUSDT","PAXGUSDT"]`, `btc_dir_if_hot`, `xau_dir_if_hot`, `forecast`, `previous`. **No `actual` field.** DST handled by hand (EDT 8:30 ET → 18:30 Dhaka; EST → 19:30; FOMC 2 PM ET → 00:00/01:00 Dhaka next day).

### Source B — live faireconomy JSON ([src/collectors/calendar.py](src/collectors/calendar.py))
- `fetch_live_calendar()` httpx-GETs `CALENDAR_FEED_URL = https://nfs.faireconomy.media/ff_calendar_thisweek.json` ([settings.py:177](config/settings.py#L177)). It is a **JSON feed, not a scrape**. Returns `[]` on any failure.
- Each raw entry → `parse_feed_entry` (USD-country filter via `CALENDAR_COUNTRY_LABELS`; drops missing/naive/unparseable dates; converts offset→Dhaka) → `enrich_event` (adds ATLAS `tier` via `classify_tier`, `btc_dir_if_hot`/`xau_dir_if_hot` via `derive_directional_bias`, synthesized `event_id`, carries `forecast`/`previous`/`actual`). The feed's `actual` is preserved additively (populated ~30 min post-release).

### Which is authoritative when they disagree — and reconciliation
- The cache `_calendar_cache` is **seeded to the hardcoded list at import** ([calendar.py:358-359](src/collectors/calendar.py#L358)); `_calendar_source = "fallback"`.
- `refresh_calendar(now)` ([calendar.py:407-442](src/collectors/calendar.py#L407)):
  - Fetch live. **Sanity gate:** `if len(live) < CALENDAR_MIN_EVENTS_SANITY (3)` → cache = hardcoded only, source = "fallback".
  - Else cache = `merge_calendars(live, hardcoded, now)`, source = "live".
- **`merge_calendars`** ([calendar.py:319-349](src/collectors/calendar.py#L319)) — the ONLY reconciliation logic, week-split, **no per-event field matching**:
  - Take **ALL** live events (live is authoritative for the week it covers).
  - Take hardcoded events dated **strictly after** the current week's end (`_parse(e) > week_end`).
  - **Drop** every hardcoded event within or before the current week — so for the current week, **live wins outright**; hardcoded contributes only future weeks.
  - De-dup by `event_id` (fallback key `name@datetime`), **last occurrence wins**.
  - Return sorted ascending by datetime.
- **Net:** live is authoritative for the current week; hardcoded fills future weeks; if the live feed is down/thin (<3 events) the system silently runs entirely on hardcoded. There is **no field-level reconciliation** (no merging of a live forecast into a hardcoded event, etc.) — it is all-or-nothing by week.

---

## 4. Every threshold / weight used in stance derivation (file:line)

All in [config/settings.py](config/settings.py) unless noted.

| Constant | Value | Line | Used by |
|---|---|---|---|
| `STANDDOWN_MINUTES` | 30 | [57](config/settings.py#L57) | stance rule 1; news CRITICAL; blackout pre-side; pre-event standdown time |
| `CAUTION_MINUTES` | 90 | [58](config/settings.py#L58) | stance rule 3; news HIGH; alert WARNING window |
| `SESSION_RED_MINUTES` | 45 | [59](config/settings.py#L59) | session news floor (force RED) |
| `NEWS_MEDIUM_MINUTES` | 240 | [60](config/settings.py#L60) | news MEDIUM boundary |
| `PRE_EVENT_WARNING_MINUTES` | 45 | [62](config/settings.py#L62) | Type B pre-event trigger window |
| `BIAS_STRONG` | 60 | [66](config/settings.py#L66) | stance rule 6 (AGGRESSIVE gate) |
| `BIAS_WEIGHT_VWAP` | 0.35 | [72](config/settings.py#L72) | bias score |
| `BIAS_WEIGHT_MOMENTUM` | 0.25 | [73](config/settings.py#L73) | bias score |
| `BIAS_WEIGHT_TREND` | 0.25 | [74](config/settings.py#L74) | bias score |
| `BIAS_WEIGHT_CVD` | 0.15 | [75](config/settings.py#L75) | bias score (sign-only vote) |
| `BIAS_VWAP_FULL_PCT` | 1.0 | [77](config/settings.py#L77) | VWAP signal normaliser (BTC) |
| `BIAS_MOMENTUM_FULL_PCT` | 1.0 | [78](config/settings.py#L78) | 1h momentum normaliser (BTC) |
| `BIAS_TREND_FULL_PCT` | 3.0 | [79](config/settings.py#L79) | 24h trend normaliser (BTC) |
| `BIAS_NEUTRAL_BAND` | 20 | [80](config/settings.py#L80) | NEUTRAL cutoff |
| `BIAS_FULL_PCT_BY_SYMBOL[PAXG]` | vwap 0.4 / momentum 0.3 / trend 1.5 | [85-87](config/settings.py#L85) | XAU bias normalisers |
| `CVD_MIN_MAGNITUDE_BY_SYMBOL[PAXG]` | 1.0 | [90](config/settings.py#L90) | XAU CVD vote floor |
| `ATR_SPIKE_PERCENTILE` | 80 | [93](config/settings.py#L93) | session ATR drop; stance rule 4; BTC ATR alert |
| `ATR_SPIKE_PERCENTILE_XAU` | 85 | [94](config/settings.py#L94) | desk-vol gold gate; XAU ATR alert |
| `SURPRISE_DEADBAND_BY_FAMILY` | inflation/unemp 0.10, rate 0.01, nfp 0.08, gdp_advance 0.10 | [104-107](config/settings.py#L104) | surprise conviction scale |
| `SURPRISE_CONVICTION_TIERS` | ≤1 INLINE×1.0, ≤2 BEAT×1.3, ≤4 STRONG×1.6, else SHOCK×2.0 | [110-112](config/settings.py#L110) | surprise level |
| `ALERT_SCORE_MIN` | 4 | [117](config/settings.py#L117) | news alert gate; US-relevance/commentary demotion target |
| `BIAS quality ladder` | RED0/YELLOW1/GREEN2 | [session.py:41-43](src/engine/session.py#L41) | downgrade math |

**Note on stale gating:** `STALE_SECONDS = 45` ([settings.py:137](config/settings.py#L137)) determines each snapshot's `is_stale`, which feeds `any_stale` → stance rule 5.

---

## 5. All data sources and refresh cadence

| Source | Endpoint / mechanism | Cadence | Code |
|---|---|---|---|
| BTCUSDT + PAXGUSDT trades | Binance combined WS `<sym>@aggTrade` | real-time (updates `last_price`) | [prices.py:488-561](src/collectors/prices.py#L488) |
| BTCUSDT + PAXGUSDT klines | Binance combined WS `<sym>@kline_5m` | per-tick update / on close | [prices.py:555-561](src/collectors/prices.py#L555) |
| Kline REST seed | `data-api.binance.vision` then `api.binance.com` `/api/v3/klines` (288 bars BTC / 576 PAXG) | on startup + on every WS reconnect | [prices.py:427-485](src/collectors/prices.py#L427) |
| Seed self-heal | REST re-seed of any cold symbol | every `SEED_REPAIR_INTERVAL = 60s` | [prices.py:388-424](src/collectors/prices.py#L388) |
| Economic calendar | faireconomy weekly JSON (`ff_calendar_thisweek.json`) | prime at startup + every `CALENDAR_REFRESH_MINUTES = 30` | [calendar.py:407](src/collectors/calendar.py#L407), [settings.py:178](config/settings.py#L178) |
| Calendar fallback | hardcoded `EVENTS_2026` | static (import-time) | [events_2026.py:78](config/events_2026.py#L78) |
| Breaking news RSS | **10 feeds** (see below) | silent-seed once + poll every `NEWS_POLL_SECONDS = 120s` | [news.py:366-384](src/collectors/news.py#L366), [settings.py:189-220](config/settings.py#L189) |
| State rebuild + WS broadcast | in-process | every `STATE_REBUILD_SECONDS = 30s` | [api.py:447-471](src/outputs/api.py#L447) |
| Morning brief (Type A) | APScheduler cron | daily 06:00 Dhaka | [telegram.py:546-574](src/outputs/telegram.py#L546) |
| Pre-event warning (Type B) | checked in rebuild loop | every 30s (fires once per event ≤45m) | [api.py:466](src/outputs/api.py#L466), [telegram.py:517](src/outputs/telegram.py#L517) |
| DXY | — | **NOT fetched** (schema/env only) | see §8 |
| US10Y / FRED | — | **NOT fetched** (schema/env only) | see §8 |

**The 10 RSS feeds** ([settings.py:189-220](config/settings.py#L189)), each `(name, url, credibility_weight)`:
CNBC (0.95), CNBC-Econ (0.95), MarketWatch (0.9), Reuters via reutersbest.com (0.9), Investing.com (0.9), Federal Reserve (0.95), ForexLive→investinglive.com (0.9), Investing-Comm — Investing.com commodities desk (0.9; replaced FXStreet 2026-07-02, which 403-blocks datacenter IPs and sat permanently down on EC2), CoinDesk (0.85), Cointelegraph (0.75). (Cointelegraph's 0.75 < `SOURCE_CREDIBILITY_DOCK` 0.8 → its scores are docked one notch.)

CoinDesk and ForexLive are only 2 of the 10.

---

## 6. The full delivery path

### 6a. Brain → Telegram (Morning Brief, Type A)
1. Scheduler fires `generate_and_send_brief(collector)` at 06:00 Dhaka ([telegram.py:445](src/outputs/telegram.py#L445)).
2. Reads live snapshots → `build_atlas_state(now, btc, xau)` → `get_day_schedule(now)` + `get_events_for_day(now)`.
3. `format_morning_brief(state, day_schedule, todays_events)` builds the HTML message ([telegram.py:321](src/outputs/telegram.py#L321)): title/date → posture → today's events (`format_event_line`) → session plan (`format_session_plan`) → opening bias (`format_bias_line`, stale-flagged) → bottom line.
4. `send_telegram_message(text, label="Morning Brief")` → httpx POST to `{TELEGRAM_API_BASE}/bot{token}/sendMessage` with `parse_mode=HTML` ([telegram.py:393-432](src/outputs/telegram.py#L393)). Reads token+chat_id via `get_secret` at call time; missing → no-op False; any HTTP/network error → WARNING + False. **Never raises.**
5. Mirror: `send_discord_message(_html_to_plain(text))` (tags stripped, entities unescaped).
6. `record_alert({type:"MORNING_BRIEF", delivered, channels})` to JSONL.

### 6b. Breaking news → Telegram + Discord (Type C)
`poll_once(first_pass=False)` → for each fresh, un-duplicated, non-stale headline with `score >= 4` AND a non-mixed BTC or XAU direction → `dispatch_breaking_alert(item)` ([news.py:280-315](src/collectors/news.py#L280)): `format_breaking_telegram` → `send_telegram_message` + `send_discord_alert(build_breaking_embed)` gathered concurrently; `item["dispatched"] = (tg OR dc)`; `record_alert`.

### 6c. Pre-event warning → Telegram + Discord (Type B)
Rebuild loop calls `check_and_send_pre_event(app.state.sent_pre_event_ids)` ([telegram.py:517](src/outputs/telegram.py#L517)). If the next Tier-1 is within `[0, 45]` min and its `event_id` not yet warned → `format_pre_event_warning` (directions from `derive_directional_bias`) → Telegram (`html_escape`d) + Discord plain; add id to the set; `record_alert`.

### 6d. Brain → FastAPI → React dashboard
1. `_rebuild_loop` every 30s builds a complete state via `_build_current_state(app)` (brain + all api-side merges/enrichments), `holder.set(state)` (single atomic reference swap), then `manager.broadcast(state)` to all WS clients ([api.py:447-471](src/outputs/api.py#L447)).
2. First state is built **synchronously** in the lifespan before the server accepts connections, so `/api/state` and `/ws` never see None once up ([api.py:601-603](src/outputs/api.py#L601)).
3. Routes: `GET /api/state` returns held state (503 `warming_up` only if None) ([api.py:683](src/outputs/api.py#L683)); `GET /api/health` builds `assemble_health` from a **live** collector snapshot (not the held state) ([api.py:691-720](src/outputs/api.py#L691)); `WS /ws` sends current state on connect (before registering for broadcast), then broadcasts each heartbeat ([api.py:722-752](src/outputs/api.py#L722)).
4. Dashboard: `useAtlasState` opens the WS, on message `JSON.parse → setState → stamp time → status "live"` ([useAtlasState.js:79-90](dashboard/src/hooks/useAtlasState.js#L79)). A 1s ticker computes `secondsSinceUpdate`; `isStale = secondsSinceUpdate > 65`. On close/error → capped backoff reconnect (1s·2^n ≤ 15s, 6 attempts → "disconnected", keeps retrying). Components read §5 snake_case fields; `App` desaturates price/bias panels when `status !== "live" || isStale`; `AssetPanel` also badges each asset's own `is_stale`.

---

## 7. Session clock definitions

Windows (Dhaka UTC+6) from `SESSION_WINDOWS` ([settings.py:38-49](config/settings.py#L38)), inclusive start / exclusive end; `00:00` as an END means 1440 (midnight wrap) ([session.py:83-85](src/engine/session.py#L83)):

| Window | Dhaka | Base quality |
|---|---|---|
| Dead Zone | 00:00–06:00 | RED |
| Asia Open | 06:00–09:00 | YELLOW |
| Asia Momentum | 09:00–11:00 | GREEN |
| Asia Close | 11:00–13:00 | YELLOW |
| Pre-London | 13:00–15:00 | YELLOW |
| London Open | 15:00–17:30 | GREEN |
| London Core | 17:30–19:30 | GREEN |
| London/NY Overlap | 19:30–21:30 | GREEN |
| NY Core | 21:30–23:00 | YELLOW |
| NY Close | 23:00–00:00 | RED |

- These are labelled Asia/London/NY windows but are **pure Dhaka clock-time slices** — there is no exchange-holiday or DST awareness in the session clock itself (session.py fetches nothing). The only DST handling anywhere is hand-coded into the hardcoded calendar's stored Dhaka times.
- **Timezone handling:** every module coerces inputs with `_ensure_aware_dhaka` (naive → `pytz.timezone("Asia/Dhaka").localize`; aware → `.astimezone(Dhaka)`) — duplicated in session, brain, calendar, events_2026, news, api. `minute_of_day = hour*60 + minute` after coercion ([session.py:156](src/engine/session.py#L156)).
- **Where the 06:00-Dhaka conversion happens for the brief:** the APScheduler `CronTrigger(hour=6, minute=0, timezone=pytz.timezone("Asia/Dhaka"))` in `schedule_morning_brief` ([telegram.py:560-567](src/outputs/telegram.py#L560)) — the fire time is Dhaka-tz regardless of host clock. `MORNING_BRIEF_HOUR=6`/`MINUTE=0` ([settings.py:120-121](config/settings.py#L120)).
- `current_window_open` ([session.py:254-268](src/engine/session.py#L254)) returns the Dhaka datetime at which the current window opened; prices.py uses it to session-anchor the kline-derived CVD (sum candles with `open_time >= window_open_ms`).

---

## 8. Duplicated / dead / contradictory

### Contradictions vs CLAUDE.md
1. **DXY / US10Y are declared but never fetched.** CLAUDE.md §6 lists "DXY from Yahoo `DX-Y.NYB`" and "US10Y from FRED `DGS10`". No Yahoo/FRED HTTP call exists anywhere. `dxy`/`us10y` are pass-through params defaulting to None in `build_atlas_state` ([brain.py:610-611](src/engine/brain.py#L610)) and hard-coded `dxy=None, us10y=None` in `_build_current_state` ([api.py:415](src/outputs/api.py#L415)). The dashboard MacroStrip renders them as `—` always. **They are inert schema fields.** `FRED_API_KEY` is read but unused.
2. **`python-telegram-bot==21.9` is pinned but unused.** All Telegram delivery is raw httpx to the Bot API ([telegram.py:411-422](src/outputs/telegram.py#L411)). CLAUDE.md §3 allows either; the library is dead weight in requirements.
3. **CLAUDE.md domain-invariant #8 (invalid `TELEGRAM_CHAT_ID`) vs auto-memory `atlas-alert-creds-live`.** The code cannot be the arbiter — `.env` is git-ignored and was not read here. Flagged as undeterminable (see open questions).
4. **`compute_news_risk_level`'s `tier != 1` branch is effectively dead** in the assembled state: the only caller passes `event["tier"]` from `get_next_tier1_event`, which filters `tier == 1`. So `event_tier` is always 1 (or `event` is None → `minutes` None → LOW). The branch is exercised only by unit tests.

### Superseded / retained-but-unused code
5. **`compute_cvd_delta` no longer drives live CVD.** Live CVD is `compute_kline_cvd` (Option C, from kline taker-buy volume) ([prices.py:97-116](src/collectors/prices.py#L97)). `compute_cvd_delta` ([prices.py:83-94](src/collectors/prices.py#L83)) is retained as the canonical sign reference and is tested, but `_on_trade` only updates `last_price` ([prices.py:546-553](src/collectors/prices.py#L546)) — no per-trade accumulation remains.
6. **`events_2026.get_events_for_day` / `get_next_tier1_event` are largely superseded** by `calendar.py`'s cache-based versions with identical signatures. Live code (brain, telegram, api) imports the calendar versions; only `EVENTS_2026` (the list) is consumed from events_2026 ([calendar.py:358](src/collectors/calendar.py#L358)). The events_2026 read functions survive for its own demo/tests.
7. **`SESSION_QUALITIES`** ([settings.py:54](config/settings.py#L54)) is intentionally unreferenced in `src/` (validation vocabulary / test oracle only — documented as such).
8. **`BINANCE_REST_KLINES`** ([settings.py:160](config/settings.py#L160)) is a back-compat alias to the first host URL; the collector uses `BINANCE_REST_KLINES_URLS`.

### Duplicated helpers (same logic copy-pasted)
9. **`_dhaka_tz()` / `_ensure_aware_dhaka()` / `_now_dhaka()` / `_parse()`** are re-defined independently in session.py, brain.py, calendar.py, events_2026.py, news.py, api.py, telegram.py, prices.py, alert_log.py, surprise.py. No shared time util module.
10. **Divergence + direction-arrow helpers duplicated:** `_is_divergence` in [news.py:318](src/collectors/news.py#L318) and [discord.py:51](src/outputs/discord.py#L51) and (as `_is_divergence_event`) [telegram.py:106](src/outputs/telegram.py#L106); `_DIR_ARROW_WORD` map in both news.py and discord.py; `_event_hhmm` in news.py, discord.py, telegram.py.
11. **CVD sign convention encoded twice** (consistently): `compute_cvd_delta` (per-trade) and `compute_kline_cvd` (`2·taker_buy − volume`) — same sign, two functions.
12. **STALE coupling is manual:** `STALE_SECONDS=45` (server, [settings.py:137](config/settings.py#L137)), `STATE_REBUILD_SECONDS=30` (server), and `STALE_THRESHOLD_S=65` (dashboard, [config.js:33](dashboard/src/config.js#L33)) are three separately-hand-tuned values documented to be kept in sync (T10). Not derived programmatically.

### Behavioural subtleties worth noting (not bugs, but easy to misread)
13. **Two different volatility inputs in one build:** session downgrade and stance rule 4 use `vol_proxy` (desk max, gold gated at 85), but `build_active_alerts` uses each asset's **raw** `atr_pct` (BTC>80, XAU>85) for its warnings. A build can therefore, in principle, show a gold ATR warning without gold having moved the stance (if gold's raw atr is 82: >... no; if 86: it moves both). The two are consistent only because the gold gate (85) matches the gold alert threshold.
14. **Type B pre-event dedup set** (`sent_pre_event_ids`) lives on `app.state` and is only reset on process restart — a warned event stays warned for the process lifetime.
15. **News in-memory store is not persistent** — a restart can re-alert the last few items once (documented caveat, [news.py:27-31](src/collectors/news.py#L27)). The JSONL alert log persists, but is observational and not consulted for dedup.

---

## Open questions (undeterminable from the code)

1. **Is `TELEGRAM_CHAT_ID` valid?** `.env` is git-ignored and was not read. CLAUDE.md invariant #8 asserts it is 75 chars (invalid); auto-memory `atlas-alert-creds-live` asserts creds work. The delivery path no-ops silently either way, so runtime behaviour can't be inferred from source alone.
2. **Does the live faireconomy feed actually populate `actual`?** The surprise layer (`get_recent_released_events` + `compute_event_surprise`) only produces output when a live event carries a non-empty `actual`. Whether the feed provides it, and how promptly, is a live-data question. On the hardcoded fallback it is `[]` by construction (no `actual` key).
3. **Is `dashboard/dist` built?** The `/` route and static mount are guarded on `dashboard/dist/index.html` existing ([api.py:83-84, 667, 759](src/outputs/api.py#L83)). Whether one-command serving is active depends on whether `npm run build` was run — not visible from source.
4. **Real DST correctness of the hardcoded 2026 dates** relies on hand-computed Dhaka times; there is no code assertion tying them to actual US DST transitions, so a wrong hand entry would be silent.
5. **Actual test count / pass state.** CLAUDE.md claims 438 passing; the test files exist ([tests/](tests/)) but were not executed in this read.
6. **Whether the live service is currently running** (and thus whether the news store is seeded, calendar is "live" vs "fallback") is runtime state, not derivable from source.
