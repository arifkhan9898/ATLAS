# CLAUDE.md — ATLAS Trading Intelligence System

> This file is the single source of truth for the ATLAS project.
> Claude Code reads this at the start of every session. Do not delete or rename it.
> Keep it updated as the project evolves.

---

## 1. What ATLAS Is

ATLAS is a personal trading intelligence layer for **manual** discretionary trading.
It does NOT place trades. It does NOT auto-execute. It tells the trader (Arif):

1. **When** to trade — which session window is good/bad right now
2. **What bias** to hold — is BTC / XAUUSD bullish, bearish, or neutral, and why
3. **When to stand down** — is a high-impact news event near, suppress trading

The output is a single unified market-state object surfaced two ways:
- A **local React dashboard** (visual cockpit, refreshes every 30s)
- **Telegram + Discord alerts** (scheduled briefs + real-time warnings)

The core problem ATLAS solves is **indecision** — giving one clear stance
(AGGRESSIVE / CAUTIOUS / STANDDOWN) instead of scattered raw signals.

---

## 2. Non-Negotiable Rules (read before writing any code)

1. **ATLAS never executes trades.** No order placement, ever. Reference/advisory only.
2. **All times are Asia/Dhaka (UTC+6).** Store internally as UTC, display as Dhaka.
   Always use timezone-aware datetimes. Never use naive `datetime.now()`.
3. **XAUUSD = PAXGUSDT from Binance.** We do NOT use MT5. PAXG is gold-backed and
   tracks spot gold closely. All "XAU" / "gold" references resolve to PAXGUSDT data.
4. **Binance `is_buyer_maker=True` means the SELLER was aggressive** → negative CVD delta.
   This is a hard rule across all of Arif's systems. Never invert it.
5. **No paid APIs in v1.** Every data source must have a free tier. Listed in §6.
6. **Develop locally on Windows first.** AWS deployment is Session 9 only.
   Do not add cloud-specific code paths until then.
7. **Alerts must be strategy-specific and detailed**, never generic. Each alert states
   the event, the BTC impact, the XAU impact, and the suggested action.
8. **Build one module per session.** Do not build ahead. Respect the build order in §10.

---

## DOMAIN INVARIANTS — NEVER VIOLATE

> These are the load-bearing truths of ATLAS. Every one below was verified against
> the codebase on **2026-07-01** and re-checked **2026-12-15** (test baseline **856
> passing**, see item 7). A
> `✅ CONFIRMED` invariant is currently true and must stay true. A `⚠️ DRIFTED` /
> `⚠️ PARTIAL` invariant is where the stated rule and the code have diverged — treat
> those as open findings, not settled fact. Re-verify (with fresh `file:line` cites)
> whenever you touch the cited code.

1. **Assets — BTCUSDT (direct) + XAUUSD via PAXGUSDT proxy.** ✅ CONFIRMED.
   `BTC_SYMBOL = "BTCUSDT"`, `XAU_SYMBOL = "PAXGUSDT"` at
   [config/settings.py:30-32](config/settings.py#L30-L32). No MT5 path anywhere.
   All "XAU"/"gold" state resolves to PAXG (collector docstring
   [src/collectors/prices.py:6-7](src/collectors/prices.py#L6-L7)).

2. **Output — ONE stance per cycle: AGGRESSIVE / CAUTIOUS / STANDDOWN.** ✅ CONFIRMED
   as the single overall verdict. Produced by `decide_stance`
   ([src/engine/brain.py:293-386](src/engine/brain.py#L293-L386)) and written to the
   sole `stance` field of AtlasState
   ([src/engine/brain.py:613-615](src/engine/brain.py#L613-L615)).
   **No competing overall verdict is published.** The other directional fields are
   *complementary, not conflicting*: `btc_bias` / `xau_bias` are per-asset directional
   leans (a *what-direction*, not a *should-I-trade* verdict), and `event_reaction`
   (T4, appended in the api rebuild loop) is a graded advisory alert — neither is a
   second stance. Everything derives from one `build_atlas_state` dict, so nothing can
   contradict `stance` by construction. **Invariant to hold: never expose a second
   trade/no-trade verdict outside `stance`.**

3. **Inputs synthesized into the stance** — economic calendar, session clock, Binance
   WS prices, RSS breaking news. ✅ CONFIRMED present, with two clarifications:
   - Calendar = hardcoded baseline (`config/events_2026.py` + `config/events_2027.py`,
     both seeded into `calendar._HARDCODED_EVENTS`) **+** live *faireconomy
     weekly JSON feed* (Forex Factory data) at
     [config/settings.py:177](config/settings.py#L177). ⚠️ It is a **JSON feed, not a
     scrape** — do not describe it as scraping.
   - RSS monitor = **10 feeds, not 2.** CoinDesk + ForexLive are only two of them;
     the full set (CNBC, CNBC-Econ, MarketWatch, Reuters, Investing, Fed, ForexLive,
     Investing-Comm, CoinDesk, Cointelegraph) is in `NEWS_FEEDS`
     ([config/settings.py](config/settings.py)). ⚠️ DRIFTED wording:
     any spec that names only "CoinDesk, ForexLive" understates live coverage.
     (2026-07-02: FXStreet → Investing-Comm — fxstreet.com 403-blocks datacenter
     IPs, so it was permanently down on the EC2 deploy; the Investing commodities
     desk keeps the gold/precious-metals coverage.)
   - Session clock: [src/engine/session.py](src/engine/session.py). Binance WS
     collector: [src/collectors/prices.py](src/collectors/prices.py). All four feed
     `build_atlas_state` ([src/engine/brain.py:502](src/engine/brain.py#L502)).

4. **Delivery — Telegram morning brief at 06:00 Dhaka daily + dashboard with HONEST
   connection states.** ✅ CONFIRMED.
   - `schedule_morning_brief` uses an APScheduler `CronTrigger(hour=6, minute=0,
     timezone="Asia/Dhaka")`
     ([src/outputs/telegram.py:546-566](src/outputs/telegram.py#L546-L566);
     constants `MORNING_BRIEF_HOUR=6` / `MINUTE=0` at
     [config/settings.py:120-121](config/settings.py#L120-L121)).
   - Honest connection states: the dashboard hook flips `isStale` when
     `secondsSinceUpdate > STALE_THRESHOLD_S` **even on a silently-dead-but-open
     socket** (independent 1s ticker), and surfaces per-asset `is_stale`
     ([dashboard/src/hooks/useAtlasState.js:110-132](dashboard/src/hooks/useAtlasState.js#L110-L132)).
     A frozen price is never rendered as current. **This is the single most important
     UI invariant — see the audit-severity rule below.**

5. **XAUUSD spread widens outside London — the clock/stance must not treat all hours as
   equal liquidity.** ✅ CONFIRMED (resolved 2026-12-15; was PARTIAL).
   - The session clock penalizes non-London hours for both assets (Dead Zone/NY Close →
     RED, Asia/Pre-London → YELLOW, London windows → GREEN,
     [config/settings.py](config/settings.py) `SESSION_WINDOWS`).
   - **Gold-specific spread awareness now exists.** The collector subscribes
     `paxgusdt@bookTicker` (gold only, `SPREAD_SYMBOLS`) and the snapshot carries
     `spread_bps` via pure `compute_spread_bps`
     ([src/collectors/prices.py:188](src/collectors/prices.py#L188)) — None when there is
     no quote or the quote is older than `SPREAD_STALE_SECONDS` (never a fabricated tight
     spread). The api seam `assess_xau_liquidity` → `state["xau_liquidity"]`
     (NORMAL/THIN/UNKNOWN + `in_london`) and `clamp_stance_for_xau_spread`
     ([src/outputs/api.py:497-560](src/outputs/api.py#L497)) add a WARNING on a THIN book
     and cap an XAU-driven AGGRESSIVE at CAUTIOUS (escalate-only, brain.py untouched).
   - **Tuning still open:** `XAU_SPREAD_WIDE_BPS = 8.0` is a first cut — calibrate it from
     live `spread_bps` readings on the EC2 box.

6. **CVD / taker-flow sign convention — `is_buyer_maker=True` ⇒ SELLER aggressive ⇒
   NEGATIVE delta.** ✅ CONFIRMED, canonical and un-inverted.
   `compute_cvd_delta` returns `-quantity if is_buyer_maker else quantity`
   ([src/collectors/prices.py:83-94](src/collectors/prices.py#L83-L94)). The live CVD is
   kline-derived via `compute_kline_cvd` (`2*taker_buy_base - volume`, same sign
   convention, gap-proof across reconnect)
   ([src/collectors/prices.py:97-116](src/collectors/prices.py#L97-L116)). Never invert.

7. **Test baseline.** The suite stands at **856 passed, 1 skipped**
   (`python -m pytest -q`, run 2026-12-15). Record any regression against **856**. The
   one skip is `test_live_env_chat_id_is_deliverable`, which skips only when there is
   no `.env` and no Telegram secret at all (fresh clone / CI); on a box with a `.env`
   it runs and must pass. (History: 254 at Session 7, 438 at 2026-07-01, 686 at the
   2026-07-03 brief-retry fix, 777 after accuracy #5, 787 after #4, 796 after #6, 802 after #8, 807 after #11, 812 after #12, 819 after #10, 825 after #9, 832 after #2, 841 after the delivery-message redesign, 856 after the trade journal.)

8. **`TELEGRAM_CHAT_ID` deliverability — ✅ RESOLVED & GUARDED (was flagged OPEN).**
   Re-measured 2026-07-01 (CRITICAL-tier fix pass): the earlier "75 characters" was a
   **measurement artifact**. The raw `.env` line carries an inline `# comment`;
   `python-dotenv` strips it, so the value the app actually POSTs
   (`settings.get_secret("TELEGRAM_CHAT_ID")`) is a valid **10-digit** integer
   (`is_valid_telegram_chat_id → True`). This matches the `atlas-alert-creds-live`
   memory. The invisible silent-no-op is now impossible: pure validators
   (`is_valid_telegram_chat_id` / `validate_telegram_config` /
   `assert_valid_telegram_chat_id` / `check_telegram_config_loud`,
   [src/outputs/telegram.py:78-170](src/outputs/telegram.py#L78-L170)) run as **step 0
   of the api lifespan** ([src/outputs/api.py:587-592](src/outputs/api.py#L587-L592),
   cached on `app.state.telegram_ok`) — a bad id screams a multi-line ERROR banner at
   startup (loud but non-fatal per §2/§11), and `tests/test_telegram_chatid_regression.py`
   (`test_live_env_chat_id_is_deliverable`) fails CI if `.env` ever regresses.
   The former AD6-7 residual is closed: `/api/health` carries `telegram_deliverable`
   (and `discord_configured`), degrading on an explicit False. **One manual step remains:** a real send (`python -m
   src.outputs.telegram`) to confirm the bot is `/start`-ed (shape-valid ≠ delivered).

---

## AUDIT PROTOCOL (every session in this audit)

- **Plan before editing.** No code changes until a plan is stated and approved.
- **Do NOT fix code until explicitly told.** Verification/audit sessions only *find and
  report*; fixes are a separate, authorized step.
- **Write findings to `AUDIT_REPORT.md`** with severity tags: `CRITICAL` / `HIGH` /
  `MEDIUM` / `LOW`.
- **ATLAS-SPECIFIC SEVERITY RULE:** any finding where the system could present
  **stale, missing, or failed data as if it were live/current** is **CRITICAL** —
  regardless of how minor it looks. That failure mode is invisible to the user and
  directly corrupts downstream trading decisions. (This is why item 4's connection-
  honesty and item 8's silent-no-op delivery bug are load-bearing.)

---

## 3. Tech Stack

| Layer | Technology |
|---|---|
| Language | Python 3.11+ |
| Async | asyncio (all collectors run async) |
| WebSocket (Binance) | `websockets` library |
| HTTP | `httpx` (async) |
| Backend API | FastAPI + `uvicorn` |
| Dashboard push | WebSocket (FastAPI native) |
| Frontend | React (JSX) + inline styles (no Tailwind build step) |
| Charts | Recharts (mini sparklines) |
| Telegram | `python-telegram-bot` or raw Bot API via httpx |
| Discord | Webhook via httpx |
| Scheduling | `apscheduler` |
| Config | `.env` via `python-dotenv` |
| Calendar source | faireconomy weekly JSON feed (Forex Factory data) + hardcoded fallback |

---

## 4. Project File Structure

```
atlas/
├── CLAUDE.md                  # this file
├── .env                       # secrets (never commit)
├── .env.example               # template
├── requirements.txt
│
├── config/
│   ├── settings.py            # loads .env, holds all thresholds & constants
│   ├── events_2026.py         # hardcoded FOMC/CPI/NFP/PCE fallback calendar
│   └── events_2027.py         # 2027 fallback (official Fed/BLS/BEA dates)
│
├── src/
│   ├── collectors/
│   │   ├── prices.py          # Module 2 — Binance WS: BTCUSDT + PAXGUSDT
│   │   ├── calendar.py        # Module 1 — Forex Factory + fallback
│   │   ├── news.py            # Module 3 — RSS breaking-news scanner
│   │   ├── macro.py           # optional DXY (Yahoo) + US10Y (FRED) enrichment + DXY trend
│   │   ├── derivatives.py     # BTC perp funding / OI / long-short (Binance fapi)
│   │   ├── gold_ref.py        # PAXG peg check vs COMEX gold futures (Yahoo GC=F)
│   │   ├── bls.py             # CPI / NFP actuals from the BLS API at release time
│   │   └── enrichment.py      # attaches the optional blocks to the price snapshots
│   │
│   ├── engine/
│   │   ├── session.py         # Module 4 — Dhaka session clock + quality
│   │   ├── scorer.py          # news impact scoring (1–5)
│   │   ├── outcomes.py        # pure grading of logged predictions (accuracy)
│   │   ├── news_calibration.py # pure grading of headline scores vs later moves
│   │   ├── calibrate.py       # walk-forward bias-weight calibration (suggest-only CLI)
│   │   ├── journal.py         # pure trade-journal parsing / maths / report
│   │   ├── structure.py       # 1h/4h trend + key levels (PDH/PDL, Asia range)
│   │   └── brain.py           # Module 5 — synthesizer → AtlasState
│   │
│   ├── outputs/
│   │   ├── telegram.py        # Module 7a — 3 alert types
│   │   ├── discord.py         # Module 7b — webhook alerts
│   │   ├── message_design.py  # shared alert card → Telegram HTML / Discord embed
│   │   ├── journal_log.py     # trade journal store (data/journal) + actions + cards
│   │   ├── telegram_commands.py # Telegram /long /short /close /trades /journal /status
│   │   ├── outcome_log.py     # prediction log (data/outcomes) + /api/outcomes report
│   │   ├── review.py          # 23:40 evening self-review digest (Telegram + Discord)
│   │   ├── news_log.py        # scored-headline log + /api/news-calibration report
│   │   └── api.py             # Module 6 — FastAPI + WebSocket server
│   │
│   └── main.py                # orchestrator — wires everything, runs scheduler
│
├── dashboard/                 # React frontend (Session 8)
│   └── src/
│       ├── App.jsx
│       ├── components/
│       └── hooks/useAtlasState.js
│
├── tests/
│   ├── test_session.py
│   ├── test_scorer.py
│   └── test_brain.py
│
└── deploy/                    # Session 9 — AWS
    ├── atlas.service          # systemd unit
    └── README_AWS.md
```

---

## 5. The AtlasState Object (the heart of the system)

Every module feeds into `brain.py` which produces ONE `AtlasState` dict.
The dashboard and all alerts read from this. Keep this schema stable.

```python
AtlasState = {
    # ── Session ──
    "session_name": "London Core",
    "session_quality": "GREEN",          # GREEN | YELLOW | RED
    "session_quality_reason": str,

    # ── News Risk ──
    "news_risk_level": "MEDIUM",         # LOW | MEDIUM | HIGH | CRITICAL
    "next_event_name": "US CPI",
    "next_event_minutes": 102,
    "next_event_tier": 1,                # 1 | 2 | 3
    "standdown_active": False,
    "standdown_reason": None,

    # ── Asset Bias (per asset) ──
    "btc_bias": "BULLISH",               # BULLISH | BEARISH | NEUTRAL
    "btc_bias_strength": 68,             # 0–100
    "btc_bias_reason": str,
    "xau_bias": "NEUTRAL",
    "xau_bias_strength": 41,
    "xau_bias_reason": str,

    # ── Live prices (for dashboard) ──
    "btc": {price, change_1h, change_24h, atr_pct, vwap, above_vwap, spark[]},
    "xau": {price, change_1h, change_24h, atr_pct, vwap, above_vwap, spark[]},
    "dxy": float,                        # optional, from Yahoo
    "us10y": float,                      # optional, from FRED

    # ── Overall Stance ──
    "stance": "CAUTIOUS",                # AGGRESSIVE | CAUTIOUS | STANDDOWN
    "stance_reason": str,

    # ── Alerts ──
    "active_alerts": [ {type, time, msg} ],

    "last_updated": "2026-06-24T17:23:00+06:00",
}
```

### Stance decision logic (in brain.py)
```
IF news Tier 1 within 30 min        → STANDDOWN
ELIF news Tier 1 within 90 min      → CAUTIOUS (reduce size)
ELIF session_quality == RED         → STANDDOWN
ELIF ATR percentile > 80            → CAUTIOUS (volatility spike)
ELIF session_quality == GREEN
     AND bias_strength > 60
     AND no news headwind           → AGGRESSIVE
ELSE                                → CAUTIOUS
```

---

## 6. Data Sources (all free tier)

| Data | Source | Method | Refresh |
|---|---|---|---|
| BTCUSDT price | Binance WS (`aggTrade`) | websocket | real-time |
| XAUUSD (=PAXGUSDT) | Binance WS (`aggTrade`) | websocket | real-time |
| Klines (ATR/VWAP) | Binance WS (`kline_5m`) | websocket | per bar |
| Economic calendar | faireconomy weekly JSON (Forex Factory data) | httpx fetch | 30 min |
| Calendar fallback | `config/events_2026.py` | hardcoded | static |
| Breaking news | 10 RSS feeds: CNBC, CNBC-Econ, MarketWatch, Reuters, Investing, Fed, ForexLive, Investing-Comm (commodities/gold), CoinDesk, Cointelegraph | poll | 2 min |
| PAXG bid/ask (spread) | Binance WS (`bookTicker`, gold only) | websocket | real-time |
| BTC funding / OI / L-S (optional) | Binance USDⓈ-M `fapi.binance.com` | httpx (`src/collectors/derivatives.py`) | 5 min |
| Gold futures GC=F (PAXG peg check, optional) | Yahoo Finance `GC=F` | httpx (`src/collectors/gold_ref.py`) | 5 min |
| CPI / NFP actuals (optional, faster) | BLS public API v2 (optional free `BLS_API_KEY`) | httpx (`src/collectors/bls.py`) | 2 min, only in a release window |
| DXY (optional) | Yahoo Finance `DX-Y.NYB` | httpx (`src/collectors/macro.py`) | 5 min |
| US10Y (optional) | FRED API (`DGS10`, needs free `FRED_API_KEY`) | httpx (`src/collectors/macro.py`) | 15 min |

DXY and US10Y are **optional enrichment** — system must work without them.

---

## 7. Session Windows (Dhaka UTC+6)

Defined in `session.py`. Base quality before news/volatility adjustments:

| Window | Dhaka Time | Base Quality |
|---|---|---|
| Dead Zone | 00:00–06:00 | 🔴 RED |
| Asia Open | 06:00–09:00 | 🟡 YELLOW |
| Asia Momentum | 09:00–11:00 | 🟢 GREEN |
| Asia Close | 11:00–13:00 | 🟡 YELLOW |
| Pre-London | 13:00–15:00 | 🟡 YELLOW |
| London Open | 15:00–17:30 | 🟢 GREEN |
| London Core | 17:30–19:30 | 🟢 GREEN |
| London/NY Overlap | 19:30–21:30 | 🟢 GREEN |
| NY Core | 21:30–23:00 | 🟡 YELLOW |
| NY Close | 23:00–00:00 | 🔴 RED |

**Quality downgrades (applied on top of base):**
- Tier 1 news within 45 min → force RED
- ATR percentile > 80 → drop one level
- Weekend (Sat/Sun) → all GREEN become YELLOW (thin crypto liquidity)
- Spot gold shut (Fri 17:00 → Sun 18:00 ET, daily 17–18 ET break, `SPOT_GOLD_HOLIDAYS`) →
  XAU bias published NEUTRAL/0 (`session.spot_gold_status`; raw read kept in `xau_bias_raw`)
- DST: US releases shift 1h earlier in Dhaka Mar 8 – Nov 1 (EDT). Handle in calendar.

---

## 8. News Impact Framework (domain knowledge for scorer.py)

### Event tiers
- **Tier 1 (RED):** FOMC, CPI, NFP, PCE, GDP Advance, ETF approval/denial, war/attack, major hack
- **Tier 2 (ORANGE):** PPI, ADP, dot plot detail, Treasury auctions, tariffs, elections
- **Tier 3 (YELLOW):** PMI, JOLTS, consumer confidence, minor data

### Directional impact rules (the key divergence)
| Event outcome | BTC | XAUUSD (PAXG) |
|---|---|---|
| CPI/PCE hotter than forecast | 📉 bearish | 📈 bullish (inflation hedge) |
| CPI/PCE cooler than forecast | 📈 bullish | 📉 mild bearish |
| Fed rate CUT | 📈 bullish | 📈 bullish (USD weak) |
| Fed rate HIKE | 📉 bearish | 📉 then recovers |
| Hawkish dot plot (fewer cuts) | 📉 bearish | 📉 USD strength |
| Strong jobs + hot wages | 📉 bearish | mixed |
| Weak jobs + rising unemployment | 📈 bullish | 📈 safe haven |
| War / geopolitical escalation | risk-off | 📈📈 safe haven surge |
| ETF approval | 📈📈 | unaffected |
| Exchange hack | 📉 | 📈 flight to safety |

**CRITICAL divergence:** Hot CPI/PCE → BTC DOWN while XAU UP **simultaneously.**
This is the single most exploitable pattern. Alerts must flag it explicitly.

### Trading rules baked into alerts
- Never trade the first 1–2 candles post-release (retail noise). 3rd candle = direction.
- FOMC has TWO reversal points: 2:00 PM ET statement + 2:30 PM ET press conference.
- Stagflation (weak GDP + hot PCE) = worst case for BTC, no fade, directional dump.
- Forward chain: PPI (preview) → CPI (confirm) → PCE (final word) → FOMC (action).

### News scoring (scorer.py output: 1–5)
Score by: keyword tier × surprise magnitude × asset relevance.
Score ≥ 4 → immediate Telegram + Discord alert. Score < 2 → log only, no alert.

---

## 9. Alert Specifications (outputs/telegram.py + discord.py)

Three alert types. All must be detailed and strategy-specific.

**Type A — Morning Brief** (scheduled 06:00 Dhaka daily)
Contents: today's scheduled events w/ impact + Dhaka times, session windows w/
blackout periods, BTC & XAU bias one-liners, overall stance.

**Type B — Pre-Event Warning** (45 min before any Tier 1 event)
Contents: event name, minutes until, impact tier, BTC/XAU expected direction,
the divergence note if CPI/PCE, explicit standdown time.

**Type C — Breaking News** (real-time, score ≥ 4)
Contents: headline, source, timestamp, impact score (1–5), event type,
BTC direction, XAU direction, DXY direction, suggested action (wait for 3rd candle).

Discord mirrors all three via webhook. Telegram is primary.

---

## 10. Build Order (one module per session)

| Session | Build | Done When |
|---|---|---|
| 0 | Scaffold + settings.py + events_2026.py + .env | Folders exist, config loads |
| 1 | session.py | Prints correct session + quality for any Dhaka time |
| 2 | prices.py (BTC + PAXG WS) | Live prices + ATR% + VWAP streaming |
| 3 | brain.py v1 | Produces valid AtlasState from session + prices |
| 4 | telegram.py (Morning Brief) | Real brief lands in Telegram at 06:00 |
| 5 | calendar.py (Forex Factory + fallback) | Live events replace hardcoded |
| 6 | news.py + scorer.py + discord.py | Breaking news → scored → alerted |
| 7 | api.py (FastAPI + WebSocket) | Backend serves AtlasState over WS |
| 8 | dashboard integration | JSX shows live data from WS |
| 9 | AWS deploy | systemd service runs 24/7 on EC2 |

**Each session is self-contained.** Start fresh, this CLAUDE.md provides context.
At the end of each session, update the "Progress Log" below.

---

## 11. Coding Conventions

- Async-first: all collectors are `async def`, run under one event loop in main.py.
- Type hints on all function signatures.
- No magic numbers — all thresholds live in `config/settings.py` (ATR cutoff,
  news windows, bias thresholds, session times).
- Each module exposes a clean interface; brain.py imports from collectors/engine only.
- Logging via Python `logging` (not print) — INFO for normal, WARNING for alerts fired.
- Graceful degradation: if a data source fails, log it and continue with what's available.
- Keep functions small and testable. brain.py logic must be unit-testable without network.
- Dashboard uses inline styles (no build step) so it runs with a single static serve.

---

## 12. Claude Code Workflow Notes (for Arif)

- **Default mode:** type a request, Claude Code plans + edits files, you approve diffs.
- **Approve `pip install`** and running scripts when prompted (needed for testing modules).
- **One module per session** — paste that session's prompt, let it build + test, verify.
- After each session works, tell Claude Code to **update the Progress Log in CLAUDE.md**.
- For dashboard visual tweaks, describe what you see; bigger redesigns go back to chat.
- Keep `.env` out of git. Commit `.env.example` only.

---

## 13. Progress Log (update after each session)

| Session | Status | Notes |
|---|---|---|
| 0 — Scaffold | ✅ done | Folder tree + `__init__.py` + `.gitignore`; pinned `requirements.txt`; `.env.example`; `settings.py` (all constants + `get_secret`); `events_2026.py` (31-event fallback calendar, DST-correct Dhaka times, `get_events_for_day` / `get_next_tier1_event`); `tests/test_config.py` → 15 passing. Adversarial spec review: 0 confirmed defects. |
| 1 — session.py | ✅ done | Pure/sync `get_session_state` (window lookup w/ inclusive-start/exclusive-end + midnight wrap, deterministic ATR→weekend→news downgrade pipeline, binding-constraint reason) + `get_day_schedule` (10 windows, done/active/upcoming, weekend-capped display_quality). Reads `SESSION_WINDOWS`/thresholds from settings; fetches nothing. tz coercion mirrors events_2026 (naive=Dhaka-local, aware→Dhaka). `tests/test_session.py` → 38 passing (midpoints, boundaries, full 24h coverage, all downgrades, reason precedence, tz). Demo: `python -m src.engine.session`. |
| 2 — prices.py | ✅ done | Two-layer split: PURE funcs (`compute_cvd_delta` enforcing the §2 rule — `is_buyer_maker=True`→NEGATIVE delta, `compute_atr` simple-mean TR, `compute_atr_percentile` mean-rank 0–100, `compute_vwap` rolling ~24h-anchored, `compute_change_pct` ÷0-guarded, `build_sparkline`, `retry_delay` exp-backoff) + async `PriceCollector`/`AssetState`. Seeds both symbols via REST (288×5m=24h) then one COMBINED WS (aggTrade+kline_5m for BTC & PAXG); resilient: backoff + **RE-SEED on every reconnect**, per-asset staleness guard on `last_message_time` (any msg proves liveness). `snapshot()` = §5 shape + 2 flagged extensions (`cvd`, `is_stale`) + Dhaka-aware `last_update`; lazy ATR/VWAP recompute. Added 9 constants to settings.py. `tests/test_prices.py` → 28 passing (Layer A); full suite 81. Live demo: real BTC + **PAXG (XAU proxy) live**, cvd moves with trades, staleness flips True on forced gap. |
| 3 — brain.py | ✅ done | Two-layer split mirroring S1–2. LAYER A pure: `compute_asset_bias` (4 weighted signals — VWAP pos / 1h mom / 24h trend / CVD **sign-only** in v1 — clamped to [-1,1], weights total 1.0 → strength=round(\|score\|·100), NEUTRAL band 20; reason names the 2–3 driving signals ranked by weighted contribution, appends stale note LAST), `compute_news_risk_level` (Tier-1-only this session → LOW/MEDIUM/HIGH/CRITICAL on 240/90/30 boundaries), `decide_stance` (§5 ladder EXACT priority 1–7, first-match-wins, binding-rule reason; AGGRESSIVE names the strong asset; stale blocks AGGRESSIVE but never standdowns alone), `build_active_alerts` (DANGER/WARNING/SUCCESS/INFO feed, CPI/PCE §8 divergence note, INFO fallback only when nothing else fired — never empty, never noisy). LAYER B `build_atlas_state` orchestrates calendar→session (uses BTC atr_pct as market-vol proxy)→bias→news→stance→alerts into the full §5 dict; None-safe when no Tier 1 remains; dxy/us10y passthrough. Added 9 constants to settings.py. `tests/test_brain.py` → 48 passing (bias extremes/flat/stale/cancellation, news boundaries, every stance rule in isolation + priority, alert types, full assembly + None-safe + standdown⇔STANDDOWN); full suite **129** green. **First end-to-end run** (`python -m src.engine.brain`): live BTC+PAXG → coherent AtlasState (Pre-London YELLOW, BTC BULLISH 45 / XAU BEARISH 35 w/ readable reasons, news LOW, one CAUTIOUS stance, clean-window INFO alert) — the whole stack now runs together and reads like the dashboard mock. |
| 4 — telegram.py | ✅ done | Two-layer split (S1–3 discipline). LAYER A pure: `html_escape` (&,<,> — ampersand first, no double-escape), `derive_day_posture` (event-count → CLEAR/NORMAL/CAUTIOUS/HIGH-ALERT + calm directive; CAUTIOUS names the event, time & blackout), `compute_blackout_window` ([−STANDDOWN, +POST_EVENT_BLACKOUT_MINUTES], same-day clamped so near-midnight never wraps), `format_event_line` (tier→🔴🟠🟡, ↑/↓/↔ "if hot" note, §8 "(divergence)" tag only for CPI/PCE-family with opposed legs, blackout line Tier 1 only), `format_session_plan` (greens led w/ times, yellows compact, dead RED zones omitted, labeled 🔴 BLACKOUT overlay per Tier 1, uses weekend-capped `display_quality`), `format_bias_line` (bias→🟢🔴➡️, conviction number for directional only, reason trimmed to first clause + lower-cased lead, "· data stale" append), `format_morning_brief` (full §9 Type A assembly, HTML parse mode, honesty caption "06:00 — will evolve", None-safe "None scheduled" path). LAYER B: `send_telegram_message` (httpx POST, parse_mode HTML, **never raises** — missing-secret/HTTP/network all → WARNING + False), `generate_and_send_brief` (live snapshots → build_atlas_state → brief → send; stale-safe), `schedule_morning_brief` (APScheduler cron 06:00 Asia/Dhaka). Added 4 constants to settings.py. `tests/test_telegram.py` → 25 passing (Layer A + forced missing-secret no-op); full suite **154** green. Live demo (`python -m src.outputs.telegram`): seeds real BTC+PAXG → renders a clean, scannable brief from live state; scheduler proven armed (`cron[hour='6',minute='0']`, next fire 2026-06-26 06:00 +06:00). The morning brief now renders end-to-end and the 06:00 trigger fires — **it lands in Telegram once `.env` carries TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID** (not present yet; send path verified to no-op gracefully until then). |
| 5 — calendar.py | ✅ done | Two-layer split (S1–4 discipline). LAYER A pure: `parse_feed_entry` (USD-only country filter, ISO+offset→Dhaka-aware, None-safe on missing/naive/unparseable date or non-dict), `classify_tier` (curated TIER_1/TIER_2 keyword match → else raw_impact: High→2, Med/Low→3; documented edge: unrecognized High = Tier 2, not the curated standdown set — so "Final GDP" correctly stays T2 while only "GDP Advance" earns T1), `derive_directional_bias` (the §8 encoding the feed lacks — inflation→BTC↓/XAU↑ **divergence** checked FIRST, rate→↓/↓, jobs→↓/mixed, growth/unknown→mixed/mixed), `enrich_event` (full events_2026 schema incl. synthesized `event_id` + additive `actual`), `current_week_range` (Mon00:00→Sun23:59 Dhaka), `merge_calendars` (week-split: **live owns this week, hardcoded = future fallback**, no dupes, sorted). LAYER B: module cache **seeded to hardcoded on import** so sync reads work before any fetch; `fetch_live_calendar` (httpx GET, returns [] on ANY failure — never raises), `refresh_calendar` (sanity gate < `CALENDAR_MIN_EVENTS_SANITY`→`"fallback"`/cache=hardcoded, else merge→`"live"`), sync `get_events_for_day` / `get_next_tier1_event` over the cache (identical signatures to events_2026), `schedule_calendar_refresh` (APScheduler interval 30m; `await refresh_calendar()` primes at startup). Added 5 `CALENDAR_*` constants to settings.py. **Import migration**: brain.py + telegram.py now read the calendar from `src.collectors.calendar` (cache defaults to hardcoded → no behavior change, no existing test patched the old path). `tests/test_calendar.py` → 33 passing (Layer A fixtures: USD/EUR/malformed parse, tier/bias tables, enrich schema, week-range, merge cases; Layer B: fetch []-on-error, refresh fallback/live, sync-before-fetch parity with events_2026); **full suite 187** green. Live demo (`python -m src.collectors.calendar`): real feed → **LIVE active, 30 live + 30 future hardcoded = 60**, next Tier 1 = Core PCE today 18:30 with BTC↓/XAU↑; bad-URL re-run → **FALLBACK, 31 hardcoded events, sane next Tier 1**. The brain/brief now read the live calendar, with the hardcoded list as an always-on safety net. |
| 6 — news.py | ✅ done | Two-layer split (S1–5 discipline) across THREE files. LAYER A pure `engine/scorer.py`: `normalize_headline` (lowercase/strip-punct/collapse/stopword-drop → dedup token string), `match_tier_keywords` (TEXT-ONLY tiering — no feed raw_impact, unlike calendar.py — on WORD BOUNDARIES `\b`, exclusion-phrases stripped FIRST so "war" in "price war" can't fire while "trade war" survives), `score_headline` (deterministic 1–5: tier base 4/3/1; ≥2 distinct Tier-1 → 5; sub-0.8-cred source docked one notch; severity-by-keyword — surprise-MAGNITUDE needs a forecast anchor, deferred), `infer_news_direction` (the §8 free-text encoding; 9 themes, FIRST-match precedence — tariffs & ceasefire ranked ABOVE generic war so "trade war"→tariffs and "ceasefire in the war"→ceasefire; hot-inflation = BTC↓/XAU↑ divergence), `headline_similarity` (Jaccard token-set) + `is_duplicate` (≥ `DEDUP_SIMILARITY_THRESHOLD`). LAYER B `collectors/news.py`: async `fetch_feed` (httpx bytes → feedparser, **[]-on-ANY-failure, never raises**), `poll_once` (gather all feeds, oldest→newest: **SILENT-SEED** on first pass; dedup vs in-memory recent-store TTL=180m; **AGE-GUARD** >60m = seeded-not-alerted; gate score≥`ALERT_SCORE_MIN` → `dispatch_breaking_alert` to BOTH channels), `run_monitor` (seed then loop every 120s), `get_recent_alerts` (sync dashboard seam — Session 7/8), `format_breaking_telegram` (§9 Type C HTML — impact bar █/░, divergence tag when BTC/XAU oppose). OUTPUT `outputs/discord.py`: `send_discord_alert` (rich embed, critical-red/high-orange by score, **never raises**, missing-URL no-op), `send_discord_message` (plain fallback for later Type A/B mirrors). Added 11 `NEWS_*`/`DISCORD_*` constants + 2 breaking-news triggers (rate cut/hike) to settings; `feedparser==6.0.11` pinned. `tests/test_scorer.py` (34) + `tests/test_news.py` (9) → **full suite 230** green. Live demo (`python -m src.collectors.news`): real CoinDesk + ForexLive feeds (**Reuters 404 → degraded gracefully, others continued**), silent-seed fired **0 alerts on 49 headlines**, two poll cycles re-dispatched **0** (dedup held), only score≥4 flagged; synthetic 5/5 → **Discord mirror LANDED (real embed)**, Telegram returned **403 "bot was blocked by the user"** (sender no-raised gracefully — bot needs an unblock + `/start` to deliver). Known v1 noise (acknowledged, not a defect): metaphorical "proxy war" scores as geopolitical. |
| 7 — api.py | ✅ done | Two-layer split (S1–6 discipline). **The six modules now run as ONE asyncio process.** LAYER A pure/in-process: `StateHolder` (single-writer reference swap — set/get/last_set_at, never mutates in place), `ConnectionManager` (connect/disconnect/client_count + `broadcast` that isolates each send and **prunes a broken client** without starving the healthy ones), `assemble_health` (operational truth → "degraded" if any price stale OR calendar on fallback OR any feed down; uptime/seconds-since math from passed-in datetimes), `merge_breaking_alerts` (converts dispatched breaking-news store items → §5 `{type,time,msg}`, score≥5→DANGER else WARNING, **appends onto brain's feed de-duped by msg** — brain.py untouched), `wait_for_collector_ready` (monotonic-clock poll until BOTH symbols live, else proceed). LAYER B FastAPI + **lifespan orchestration** (no module globals — singletons on app.state; `testing` flag short-circuits live startup for offline TestClient): STARTUP ORDER = collector.run() → wait_for_collector_ready → `await refresh_calendar` → `poll_once(first_pass=True)` silent-seed → **first AtlasState built synchronously** (server never serves None) → ONE shared AsyncIOScheduler (calendar refresh + 06:00 brief both on it) → background loops; the **rebuild+broadcast heartbeat is the ONLY writer** of AtlasState (every STATE_REBUILD_SECONDS: build complete new dict → merge breaking alerts → holder.set → broadcast; try/except-continue so one bad cycle never kills it); CLEAN SHUTDOWN cancels every task, stops scheduler, stops collector, awaits cancellations, swallows CancelledError. Routes: `GET /api/state` (503 warming_up only pre-first-build), `GET /api/health`, `GET /` (advisory-only index), `WS /ws` (state on connect + every heartbeat; one client's drop never affects others). `src/main.py` = thin uvicorn launcher (`python -m src.main` → "service starting on http://127.0.0.1:8000"). **Light wiring (signature-only, no behavior change):** `schedule_morning_brief(collector, scheduler=None)` now accepts the shared scheduler (mirrors `schedule_calendar_refresh`); added operational-truth seams `news.get_feed_status()` + `calendar.get_calendar_source()` for the health panel (additive, like S6's `get_recent_alerts`). Added 6 constants to settings.py. `tests/test_api.py` → 24 passing (Layer A units + routes/WS via offline TestClient in `testing` mode with pre-seeded synthetic state); **full suite 254** green (was 230). **Live run** (`python -m src.main` + in-process uvicorn driver): startup order executed in sequence (collector seeded→ready→calendar LIVE 60 events→news silent-seed 0 alerts→first state→scheduler→loops→serving); `/api/state` advanced across two ~30s pulls (single-writer proof); `/api/health` honestly **"degraded"** (Reuters 404 down — the known S6 issue — prices fresh, calendar live); WS delivered state on connect + a second full AtlasState ~30s later (the heartbeat the dashboard will consume); graceful shutdown clean — "no tasks left dangling", zero traceback. Ready for the Session 8 dashboard to consume `/ws` + `/api/state`. |
| 8 — dashboard | ✅ done | React cockpit LIVE on the Session 7 WebSocket — connection/stale honesty proven; one-command serving from FastAPI. **Step 1 backend enrichment** (api.py rebuild loop only — brain.py untouched, mirrors merge_breaking_alerts): pure `build_today_events` (calendar events → `{name, time HH:MM, tier, btc_dir, xau_dir, status}`; status done/next/upcoming vs `now`, soonest name-matched Tier 1 = "next") + `state["day_schedule"]`/`state["today_events"]` attached as flagged additive dashboard fields; +3 tests → full suite **254** green. **Vite + React app** (`dashboard/`, deps = react/react-dom/vite only, inline styles, hand-rolled SVG spark kept — no Tailwind/Recharts): mock `atlas-dashboard.jsx` restructured into §4 layout (App + theme + config + `hooks/useAtlasState.js` + 8 components) preserving the exact visual design. **THE WS HOOK** owns the socket + health: open→"live"/reset attempts; message→parse/setState/stamp/"live"; close/error→capped backoff reconnect (1s·2^n ≤15s, 6 attempts → "disconnected", keeps retrying); a 1s ticker computes `secondsSinceUpdate` so a SILENTLY dead-but-open socket flips `isStale` at >65s (≈2× the 30s beat); full cleanup, StrictMode-safe (no zombie sockets). **Connection honesty** (`ConnectionStatus` pill, always visible): connecting/LIVE/STALE/RECONNECTING/DISCONNECTED with directive copy; not-live OR stale desaturates the price+bias panels; per-asset `is_stale` (Session 2 guard) badges that panel "STALE" even when the connection is live — a frozen price is never shown as current. **Honest placeholders**: DXY/US10Y `??` "—", real BTC CVD shown, mock's invented dominance/Fear&Greed/funding cells replaced (CVD, session quality, news risk, connection); news gauge = `news_risk_level`→arc position (no fabricated score), centre = minutes-to-event. **Mock→live mapping**: every component reads §5 snake_case (SessionTimeline←day_schedule, EventTimeline←today_events, AlertFeed icon derived from type, XAU labelled "via PAXG"). **One-command serving**: `npm run build`→`dist/`; api.py mounts `StaticFiles` at "/" guarded on dist existence (root serves index.html when built, JSON index in dev; /api/* + /ws keep precedence), WS_URL derives from `window.location` in prod / defaults :8000 in dev. **Live-verified**: built clean (42 modules), full suite 257 green with mount active; `python -m src.main` alone served the dashboard at `/` (HTML + /assets/), `/api/state` + `/ws` both carried `day_schedule`(10)/`today_events`(11) alongside live BTC/PAXG + negative CVD, stance advanced CAUTIOUS→STANDDOWN across heartbeats as Core PCE crossed 30m, `/api/health` honestly "degraded" (Reuters 404). `dashboard/README.md` documents dev + one-command flows. |
| 9 — AWS deploy | ✅ done | Deployment artifacts — zero local behavior change. **Bind override**: `API_HOST`/`API_PORT` now env-overridable (`ATLAS_API_HOST`/`ATLAS_API_PORT`, settings.py) — defaults stay `127.0.0.1:8000` so dev is byte-identical; without this an SG port-8000 rule reaches a loopback-only uvicorn and nothing answers. **`deploy/atlas.service`**: systemd unit (`Restart=always` + `RestartSec=5`, `TimeoutStopSec=30` for the graceful lifespan shutdown, `After=network-online.target` since startup immediately seeds Binance, sets `ATLAS_API_HOST=0.0.0.0`); deliberately **NO `EnvironmentFile=.env`** — systemd keeps inline `# comments` in values, which would resurrect the invariant-#8 TELEGRAM_CHAT_ID 75-char artifact; secrets load via python-dotenv only, guarded by `test_unit_file_never_uses_environmentfile`. **`deploy/README_AWS.md`** runbook: **region is a hard dependency** — Binance 451-blocks US IPs (all `us-*` regions) and the WS stream has NO vision-mirror fallback → non-US region required (ap-southeast-1 recommended), `curl api/v3/ping` verification is step 0; SG spec (inbound 8000 source = **My IP** — the API has no auth), host clock stays UTC (app renders Dhaka itself), smoke test → systemd install → reboot proof, day-2 ops (update / restart / `force_standdown` kill-switch / journalctl), troubleshooting (port triage, degraded-health honesty, Telegram 403, 451). **`dashboard/dist/` now committed** so a plain `git clone` deploys without Node on the server. `tests/test_deploy.py` (7): default-bind guard, env-override reload proof, unit-file coherence (entry point / bind / restart / EnvironmentFile ban), runbook region tripwire. **Full suite 657 → 664 passed, 0 failures.** Remaining manual steps (on AWS): launch a non-US instance, copy `.env`, follow the runbook. |
| T4 v1 — surprise-magnitude | ✅ done | Branch `feat/t4-surprise` from [`docs/T4_IMPLEMENTATION_PLAN.md`](docs/T4_IMPLEMENTATION_PLAN.md). New pure `src/engine/surprise.py` (the §8 conviction layer): `parse_econ_value` (% → points, K/M/B → multipliers, never raises), `classify_family`, `compute_event_surprise` — measures `actual − forecast`, scales conviction by a per-family deadband (INLINE/BEAT/STRONG/SHOCK), and SIGNS the reaction: HOT confirms `*_dir_if_hot`, COLD flips both legs, **unemployment inverts** (lower = stronger labor), mixed stays mixed; same-class `%` guard. New calendar reader `get_recent_released_events` (no-ops on the actual-less fallback). Surfaced via the api rebuild merge (`_build_current_state`, mirroring `merge_breaking_alerts`) — graded alert appended + flagged `state["event_reaction"]`; **brain.py untouched (stays pure)**. Constants added to settings. CAVEAT: confirmation layer, not a real-time trigger (`actual` lands ~30 min post-release). Verified in an isolated worktree, landed as 3 gated commits; **full suite 275 → 345** (+70), 0 failures. Live proof: injected hot CPI → `event_reaction` "HOT +0.4pp beat → high conviction — BTC bearish / XAU bullish · divergence"; normal day → no-op. Deferred (not in v1): dashboard marker, Telegram/Discord push. |
| Tuning follow-ups (post-audit) | ✅ done | Branch `tune/audit-followups`. **T6** — per-symbol kline window (`KLINE_SEED_LIMIT_BY_SYMBOL`, gold = 576 = 48h vs BTC 288 = 24h) via a pure `_seed_limit`, driving both the REST seed limit and the rolling deque maxlen; stabilises gold's noisy thin-tape ATR/VWAP. **T5** — gold volatility can now throttle the desk: pure `_desk_volatility(btc, xau)` (BTC drives it at `ATR_SPIKE_PERCENTILE`; gold counts only above the higher `ATR_SPIKE_PERCENTILE_XAU`=85, since one illiquid PAXG bar can spike a percentile) feeds the session downgrade + stance vol rule, with a named XAU volatility alert. BTC-only behavior unchanged. **T10** — documented the dashboard `STALE_THRESHOLD_S` ↔ server `STATE_REBUILD_SECONDS` coupling in both files. Verified per-commit; **full suite 269 → 275** green, 0 failures. Live proof: gold-only spike turns a would-be-AGGRESSIVE clean window CAUTIOUS; BTC/PAXG deques sized 288/576. |
| Audit fixes (post-S8) | ✅ done | Branch `fix/audit-actions` from the [`docs/SYSTEM_ANALYSIS.md`](docs/SYSTEM_ANALYSIS.md) audit + [`docs/IMPLEMENTATION_PLAN.md`](docs/IMPLEMENTATION_PLAN.md). **Defects:** D1 — fed-speak no longer mis-classified Tier 1 (calendar-side guard, scorer's shared keyword list untouched); D8 — genuine FOMC "Federal Funds Rate" decision now correctly Tier 1 (was silently Tier 2 — "fed funds rate" keyword wasn't a substring of the real title; fixed additively); D2 — GDP Advance gains BTC-bullish/XAU-bearish direction; D3 — `/api/health` reads live snapshot, not up-to-30s-old held state; D4/D5/D6 — this doc synced (calendar = faireconomy JSON not "scrape", 10 RSS feeds, test counts). **Tuning:** T1 — per-asset bias full-vote normalisation so PAXG isn't pinned near NEUTRAL (BTC behavior byte-identical); T2 — per-asset CVD magnitude floor; T3 — `STALE_SECONDS` 30→45 (margin over the 30s heartbeat); T7 — credibility dock engaged (Cointelegraph 0.8→0.75); T9 — Binance/Telegram timeouts lifted into settings. Verified in an isolated worktree first (no regressions), then landed as 5 gated commits. **Full suite 257 → 269** green, 0 failures. |
| CVD session-anchor (Option A) | ✅ done | Branch `feat/cvd-session-anchor`. **CVD audit** of the Session-2 collector: the two SUSPECTED bugs were ABSENT — the sign rule is correct (`compute_cvd_delta` un-inverted; Binance `m` arrives as a real JSON bool so `bool(data["m"])` is a no-op, never silently always-true) and CVD is PER-symbol (a `cvd` field on each `AssetState`, not a shared scalar) — confirmed by 4 adversarial verifier agents + the live log. The REAL gap was reset/window: CVD accumulated **unbounded since process start, never session-anchored** (`docs/SYSTEM_ANALYSIS.md` §2.1 documents this as deliberate "never reset in-process"; only VWAP anchoring was ever a planned refinement — no CVD-reset spec existed anywhere). **Option A** session-anchors CVD to the Session-1 §7 windows: new pure `session.current_window_name` (lightweight window-identity primitive behind `get_session_state`); `PriceCollector._maybe_roll_session_cvd` zeroes EVERY symbol's `cvd` on a window change, wired into `_handle_message` **before** the boundary trade is folded in; one-directional `prices → engine.session` import (no cycle). Gated by the new `CVD_SESSION_ANCHOR` flag (False = legacy accumulate-forever). **brain.py UNTOUCHED — stays sign-only** (BTC/PAXG CVD scales still differ ~20×, so magnitude remains discarded downstream). +5 tests (3 `current_window_name`, 2 reset incl. the flag-off no-op); **full suite 350 → 355**, 0 failures. Live proof (5.5-min run, real BTC+PAXG): CVD oscillated both directions (per-trade sign alternated; running CVD rose and fell), `CVD-SESSION-ROLL` zeroed BOTH symbols at the live NY Close→Dead Zone boundary and they re-accumulated from 0; per-symbol independence confirmed. Temporary `CVD-DEBUG` instrumentation removed after verification. |
| Bug-hunt sweep (16 findings) | ✅ done | Same `feat/cvd-session-anchor` branch. Multi-module adversarial bug hunt (9 parallel finders → per-finding red-team verification). **15 of 16 fixed**, each with tests: news Tier-1 keyword coverage for real breaking phrasings ("Fed cuts rates"/"ETF approved"/"hacked"/"attacks") + scoring↔direction vocab reconcile; gold `change_24h` fixed-24h (288-bar) offset (was a 48h change under PAXG's 576-bar deque); score-5 synonym dedup (`_TIER1_EVENT_GROUP`); calendar word-boundary tiering (no "war" in "warehouse"); calendar `merge_calendars` event_id dedup; brain `_num` None-field coalescing (no None-arithmetic crash); news dispatch-honesty (mark `dispatched` only when a channel actually delivered); surprise beat/miss label off the strong side + weak-jobs XAU §8 safe-haven (`_FAMILY_COLD_DIRS`) + relative-family zero-forecast guard; WS on-connect send race (send before `manager.connect`); lifespan startup-leak cleanup (`_shutdown_lifespan` wraps startup); dashboard rule boundary `<`→`<=`. XAU/PAXG CVD cell added to the dashboard macro strip. The 16th (#6 reconnect CVD undercount) had no clean fix under a running sum → resolved by Option C below. Suite grew to **400**, 0 failures; the two concurrency/lifecycle fixes red-team-verified SOUND. |
| CVD kline-derived (Option C) | ✅ done | Same branch — **supersedes Option A's running-sum + reset.** #6 (CVD undercounts across a WS reconnect — aggTrades can't be REST-backfilled) is unsolvable while CVD is a per-trade running sum, so CVD is now **DERIVED from the klines' taker-buy volume** and gap-proof. New pure `compute_kline_cvd` sums `2·taker_buy_base − volume` per candle (Binance taker-buy = buyer-is-taker = the §2 `+` side; same sign as `compute_cvd_delta`, retained as the canonical reference). Parsers capture `taker_buy_base` (REST `row[9]` / WS `k["V"]`). `snapshot()` sums only candles since the current §7 window opened (new pure `session.current_window_open`; §7 boundaries align to 5m candle opens so none straddle; the boundary candle is included via `>=`); `CVD_SESSION_ANCHOR=False` → whole held window. **Removed** `AssetState.cvd`, `_maybe_roll_session_cvd`, `_session_key`, and the per-trade accumulation (`_on_trade` now only updates `last_price`). CVD is a **pure function of the re-seedable klines**, so a reconnect re-seed reconstructs it identically → **#6 eliminated as a class of bug**. brain.py untouched (still sign-only); `docs/SYSTEM_ANALYSIS.md` §2.1 synced. −3 Option-A tests, +8 Option-C tests (sign/sum, missing-field, session-anchored snapshot, gap-proof re-seed, anchor-off, `current_window_open`); **full suite 400 → 407**, 0 failures. Adversarial red-team: **SOUND** on all four (sign preserved, anchoring boundary-correct, gap-proof genuine, no dangling refs). |
| Alert quality + coverage | ✅ done | Branch `feat/alert-quality-and-coverage`, from a review of the LIVE Discord stream (~15 alerts/day, mostly off-target). **Part 1 — noise-reduction gates** (scorer.py): US-relevance gate (ambiguous macro like foreign/ECB CPI demoted unless a US token is present), commentary gate ("bets / expectations / jitters / ahead of / set for / despite" → below threshold), directional-edge gate (news.py — no all-Mixed generic alerts, §9), hawkish-negation ("rate hike bets *vanish*" → Mixed, not a false bearish call), ADP demoted to Tier-2 (its "non-farm" title). Tests use the ACTUAL over-alerting headlines: **10 suppressed, 6 genuine events still alert**. **Part 2 — persistent alert log** (new `src/outputs/alert_log.py`): every SENT alert appended to `data/alerts_log.jsonl` (Dhaka-stamped) — additive + failure-isolated (`record_alert` NEVER raises, never blocks a send); wired into breaking dispatch; `read_alerts`/`alert_log_summary` readers. **Part 3 — full category coverage** (the live Discord log was ALL Type C): Morning Brief (Type A) now MIRRORS to Discord (plain-text via `_html_to_plain`); Pre-Event Warning (Type B) implemented (`should_send_pre_event`/`format_pre_event_warning`/`check_and_send_pre_event`, §8 divergence flagged, deduped by event_id) and wired into the api rebuild loop (dedup set on app.state, failure-isolated). **Live-verified**: Type A + Type B both delivered to Telegram AND Discord (`channels={telegram:True, discord:True}`); alert log recorded both (delivered 2 / failed 0). **Full suite 407 → 438**, 0 regressions. |
| Audit fixes — CRITICAL tier | ✅ done | Authorized fix pass over [`AUDIT_REPORT.md`](AUDIT_REPORT.md), strict severity order, CRITICAL first. **Invariant #8 (TELEGRAM_CHAT_ID)** — re-measured RESOLVED (the "75 chars" was an inline-comment artifact; dotenv-parsed value is a valid 10-digit id) and now guarded by the step-0 lifespan validator + `test_telegram_chatid_regression.py`; invariant #8 above rewritten from "OPEN" → "RESOLVED & GUARDED". **C1 — stale-served-state** (the purest ATLAS stale-as-live seam): `SERVED_STATE_MAX_AGE_SECONDS = 3× rebuild` (90s); pure `served_state_age_seconds` + `assemble_health(state_max_age_seconds=…)` → a wedged rebuild loop makes `/api/state` return **503 + `stale_state:true`** and `/api/health` read **degraded** even while prices stay live (`tests/test_served_state_freshness.py`, 9). **C2 — calendar-horizon exhaustion**: pure `calendar_horizon_exhausted` + pure `clamp_stance_for_calendar_gap` (in `_build_current_state`, brain.py untouched) block a falsely-optimistic AGGRESSIVE and raise `news_risk` LOW→MEDIUM when no forward events remain; surfaced on `/api/health` (`tests/test_calendar_horizon.py`, 12). **C3 — coverage-blind merge**: `merge_calendars` now retains a current-week hardcoded Tier-1 on any day the live feed has no Tier-1, so a Tier-1-incomplete feed can't silently delete a standdown (`tests/test_calendar_merge_coverage.py`, 4). **Full suite 531 → 556 passed, 3 xfailed, 0 failures; coverage 82%** (settings 100%, brain 100%, telegram 95%). HIGH/MEDIUM/LOW tiers pending (gated for review). |
| Audit fixes — HIGH tier | ✅ done | Continued the authorized fix pass (brain.py still pure — every stance clamp is a post-brain orchestrator seam sharing `_raise_stance_floor`, escalate-only). **H1** — a live breaking alert moves the stance: `clamp_stance_for_breaking` (`BREAKING_STANDDOWN_MINUTES=60`) → score-5 STANDDOWN / score-4 CAUTIOUS; detection-driven so it holds even if both push channels are down. **H2** — `clamp_stance_for_surprise`: a released Tier-1 SHOCK caps the stance at CAUTIOUS (post-print whipsaw). **LC1** — stance-change push (`should_push_stance_change`/`format_stance_change`/`send_stance_change_alert`/`check_and_send_stance_change`, wired into the rebuild loop, `app.state.last_stance` seeded from the startup stance): escalation-only Telegram+Discord alert so a trader off the cockpit is told to stand down. **A1/AD6-2/D4.1** — `build_source_health` attaches calendar/news-feeds/telegram health to AtlasState + a new `SourceHealth.jsx` cockpit row (dashboard rebuilt clean, 43 modules) so a fallback calendar / feeds-down / undeliverable Telegram is visible where the trader looks. **LC3** — news items now carry `alert_eligible` (detection) distinct from `dispatched` (delivery); `get_recent_alerts` surfaces detected-but-undelivered events, `_breaking_item_to_alert` marks them "⚠ UNDELIVERED" (updated `test_failed_delivery_*` to the new visible-but-not-delivered contract). **Addendum-8 A1/A7** — `requirements.txt` re-pinned to the CVE-fixed, verified-installed stack (fastapi 0.136.1 / starlette 1.0.0 explicit / uvicorn 0.46.0 / httpx 0.28.1 / websockets 15.0.1 / PTB 22.3), closing the DoS-carrying drift; guarded by `test_requirements_pins.py`. New tests: `test_stance_clamps_high.py`, `test_stance_change_alert.py`, `test_requirements_pins.py`. **Full suite 556 → 587 passed, 3 xfailed, 0 failures; coverage 83%.** MEDIUM/LOW/INFO pending (gated). |
| Audit fixes — MEDIUM tier | ✅ done | Continued the fix pass (brain.py still pure — every stance change is an escalate-only orchestrator clamp). **Stance guards:** M1 post-release blackout (`clamp_stance_for_post_release` + calendar `get_last_tier1_event`); M2 XAU-proxy guard (`clamp_stance_for_xau_only` — an XAU-only strong bias needs BTC concurrence for AGGRESSIVE, since PAXG can de-peg); M3 thin-seed → `is_stale=True` when the deque holds < a full day of candles (mislabelled 24h change can't reach AGGRESSIVE). **Freshness:** A3 a separate `last_ws_message_time` (WS frames only) so a dead tick-stream reads stale even while REST re-seeds keep `last_message_time` fresh (`WS_STALE_SECONDS=90`). **Calibration:** A2 DST-aware session windows — new `SESSION_WINDOWS_US_DST` (London/NY block 1h earlier) selected by `_is_us_dst` (2nd Sun Mar → 1st Sun Nov); existing session tests re-pinned to winter dates, new `test_session_dst.py`. **Observability/control:** AD6-7 `telegram_deliverable` on `/api/health` (degrades on explicit False); AD6-4 manual STANDDOWN kill-switch via a `FORCE_STANDDOWN_FILE` sentinel (live, restart-free); AD6-5/D4.2 StanceBar + derived panels desaturate + freeze the pulse + show "LAST KNOWN" when stale (dashboard rebuilt clean). **Delivery/politeness:** A4/P1 brief bounded-retry (`BRIEF_SEND_MAX_ATTEMPTS`) + honest actual-time caption + fires `MORNING_BRIEF_LEAD_MINUTES` early; P2 calendar browser-UA + hourly cadence; P3 per-feed backoff (escalating cooldown, reset on success, isolated via `tests/conftest.py`); P4 alert-log size-cap rotation (`ALERT_LOG_MAX_BYTES`) + bounded cross-rotation read; M4 calendar-horizon CI tripwire. New tests: `test_price_freshness_guards`, `test_session_dst`, `test_stance_clamps_medium`, `test_health_and_override`, `test_brief_robustness`, `test_polling_politeness`, `test_calendar_horizon_guard` (+ alert-log rotation). **Full suite 587 → 634 passed, 3 xfailed, 0 failures; coverage 84%** (session 100%, brain 100%, telegram 99%). LOW/INFO + pre-Session-9 deploy items pending (gated). |
| Audit fixes — LOW tier | ✅ done | Final gated tier — the genuine LOW code defects (INFO/by-design + pre-Session-9 deploy items left as notes). **L1** Jun-NFP moved off the observed 07-03 holiday → 2026-07-02 (config test updated). **L3** `clamp_stance_for_medium_news` — a MEDIUM news gauge (Tier-1 ≤240 min) now caps AGGRESSIVE at CAUTIOUS (stance ↔ gauge consistent). **L5** `annotate_stance_divergence` — a divergent dual-strong AGGRESSIVE reads "biases DIVERGE" not mutual confirmation (wording only). **A6/LC5** the Type-B pre-event dedup is persisted to `SENT_PRE_EVENTS_PATH` + past-pruned on load (`load_sent_pre_event_ids`) → a restart mid-window no longer re-sends, and the store is bounded. **A5** `maybe_send_catchup_brief` — a post-06:00 boot with no brief on record sends a catch-up (closes the misfire-grace gap). **D4.3** the connection pill reads "Connecting…" (not "LIVE") on an open-but-no-frame socket. **S3** `src/logging_config.configure_logging` centralizes the httpx token-in-URL log mitigation (was copy-pasted per entry point). **A8** test tooling split to `requirements-dev.txt`. **A9** `python-dotenv` bumped 1.0.1 → 1.2.2 (installed + suite-verified). New tests: `test_stance_clamps_low`, `test_pre_event_persistence`, `test_logging_config` (+ `test_requirements_pins` A8/A9, `conftest` pre-event isolation). **Full suite 634 → 653 passed, 3 xfailed, 0 failures; coverage 84%.** All four severity tiers (CRITICAL/HIGH/MEDIUM/LOW) now resolved; remaining items are INFO/by-design or Session-9 deploy work. |
| Discord SOURCES cell | ✅ done | The cockpit SOURCES row now shows the MIRROR channel, not just Telegram. New pure validators in `src/outputs/discord.py` mirroring the invariant-#8 Telegram guards: `is_valid_discord_webhook_url` (incoming-webhook shape — discord.com/discordapp.com/ptb./canary., snowflake id + token), `validate_discord_config`, `check_discord_config_loud` (ERROR banner, non-fatal per §2/§11). Wired as lifespan step 0 alongside the Telegram check (`app.state.discord_ok`); surfaced on `build_source_health` (`discord_configured` tri-state True/False/None) → dashboard `SourceHealth.jsx` DISCORD chip (CONFIGURED/MISCONFIGURED/UNCHECKED), and on `/api/health`, which **degrades on explicit False only** (same AD6-7 semantics as `telegram_deliverable` — §9 promises every alert on BOTH channels, so a dead mirror is a real loss; None/dev stays non-degrading). Dashboard rebuilt clean. `tests/test_discord_config.py` (16): shape accept/reject table, missing/malformed/valid reasons, loud-check no-raise, source_health tri-state + default, health ok-on-None/True + degraded-on-False (one existing exact-dict source_health test re-pinned). **Full suite 664 → 680 passed, 0 failures.** |
| Breaking-news coverage gaps (GAP-1/2/3) | ✅ done | Closed the 3 `xfail` tripwires from the historical replay (Addendum-3 Finding C). **GAP-1** — `"airstrikes"` (plural) added to `TIER_1_KEYWORDS` + the geopolitical direction theme + `_TIER1_EVENT_GROUP`, so a real geo shock ("launches airstrikes on…") scores 4 and reads XAU-bullish. **GAP-2** — `"spot bitcoin etf"`/`"spot etf"` added to `TIER_1_KEYWORDS`, plus a verb-proximity rule in `infer_news_direction` (new `_ETF_APPROVE_VERBS`/`_ETF_DENY_VERBS`) so "SEC approves spot Bitcoin ETF" (non-adjacent verb) scores 4 AND reads BTC-bullish — denial verbs checked first so a rejection reads bearish, not approval. **GAP-3** — the hack direction theme gained `hacked`/`hacks`/`stolen`/`theft`/`heist`, so an exchange hack infers the §8 BTC↓/XAU↑ (flight to safety), not Mixed/Mixed. `xfail` markers removed (now real passing tests) + an ETF-denial mirror added. **Full suite 653 passed/3 xfailed → 657 passed, 0 xfailed, 0 failures.** All `test_scorer.py` exclusion/precedence guards still green (no false positives). |
| Brief per-channel retry + delivery-gap notice | ✅ done | Root-caused the 2026-07-03 live incident (EC2): the 05:58 Morning Brief landed on Discord but not Telegram — the Telegram POST hit the full `TELEGRAM_TIMEOUT` (15s httpx timeout, empty-string exception in the log) and the A4 retry never fired because it only triggered on a TOTAL both-channel failure (`if tg_ok or dc_ok: break` — Discord's success suppressed Telegram's retries). **Fix 1 — per-channel retry:** new `_send_with_retry` helper; each channel independently retries up to `BRIEF_SEND_MAX_ATTEMPTS` (run concurrently via `asyncio.gather`), gated on its OWN structural config validity (Discord now gets the same invalid-creds single-attempt gate Telegram had, via `validate_discord_config`). **Fix 2 — delivery-gap notice:** when exactly one channel misses the brief after retries, pure `format_partial_brief_notice` (plain text, no HTML chars — parse-mode-safe on both channels) is pushed through the channel that DID work, and the alert-log record gains `partial: true` + `notice_sent` (additive fields). `tests/test_brief_robustness.py` rewritten to the per-channel contract: incident regression (Telegram down → full retry budget spent + notice on Discord), mirror direction, both-fail (no notice, honest record), invalid-creds single attempt per channel, pure notice tests. **Full suite 680 → 686 passed, 0 failures.** Ops finding from the same investigation (not code): the EC2 box runs ATLAS in tmux from `/home/ubuntu/Bots/ATLAS` while `atlas.service` (enabled, inactive) points at `/home/ubuntu/atlas` — a reboot would silently switch checkouts; consolidate. |
| Gap-closing pass (2026-12-15) | ✅ done | Branch `claude/nifty-dirac-vugi9j`. **(1) 2027 fallback calendar** — the hardcoded list ended 2026-12-23 (M4 tripwire firing): new `config/events_2027.py` from the official Fed (revised 2026-11-12: Dec meeting → Nov 16-17; Oct 26-27 strategy-only, no decision → omitted), BLS (CPI/NFP) and BEA (PCE + GDP Advance, now same-day) schedules, DST-correct (US DST 2027: Mar 14 – Nov 7); PPI omitted (2027 dates unconfirmed); `calendar._HARDCODED_EVENTS` seeds both years; tripwire reads the merged list. **(2)** chat-id live guard skips only with no `.env` and no secrets. **(3) A7** — pre-event warning names every Tier-1 in the same slot (`simultaneous_tier1_events`; GDP+PCE collide under BEA's same-day release), all marked warned. **(6) Invariant #5** — PAXG `bookTicker` spread → `xau_liquidity` + `clamp_stance_for_xau_spread` + dashboard SPREAD cell. **(8) T4 follow-up** — STRONG/SHOCK post-release reads pushed once to Telegram + Discord (`check_and_send_event_reactions`, keyed `event_id|release time`, silent-seeded at boot) + HOT/COLD·level badge on the event timeline. **(7) DXY/US10Y** — new `src/collectors/macro.py` (pure parsers + `fresh_value` honesty gate → None once older than ~3 refresh cycles), primed at startup (15s cap), 5m/15m jobs on the shared scheduler; US10Y needs `FRED_API_KEY`. Not live-verifiable from the dev container (Yahoo/FRED/Binance hosts not allowlisted there) — verify on EC2. **(4)** Runbook §8b: one-checkout consolidation for the tmux-vs-systemd path split + outbound host list. Dashboard rebuilt. **Full suite 684 passed/2 failed → 714 passed, 1 skipped, 0 failures.** |
| Outcome tracking (accuracy #1) | ✅ done | First step of the accuracy roadmap: ATLAS had never measured whether its stance/bias was right (weights 35/25/25/15 and thresholds were hand-picked; the historical replay explicitly could not grade the price bias). **Record:** every `OUTCOME_SAMPLE_MINUTES` (5) the rebuild loop appends one prediction (stance, session, news risk, weekend, per-asset bias/strength/price/stale, XAU liquidity) to `data/outcomes/YYYY-MM.jsonl` via `src/outputs/outcome_log.py` — failure-isolated, never on the decision path. **Grade (pure `src/engine/outcomes.py`):** forward prices resolved FROM THE LOG (record nearest t+1h / t+4h within ±3 min, or the last record of the same contiguous session window; in-progress sessions, gaps and stale prices are skipped); directional call → hit / miss / flat (per-asset flat band BTC 0.10% / XAU 0.05%), hit rate excludes flats, mean signed edge %, naive always-long baseline on the same records, buckets by strength band / session / stance / weekend, low-sample flag (<30). **Read:** `GET /api/outcomes?days=N` (1–90, off-loop) and `python -m src.outputs.outcome_log [days]`. Calibration (re-fitting weights/thresholds walk-forward) needs 2–4 weeks of live logs first. +15 tests (`tests/test_outcomes.py`); **full suite 714 → 729 passed, 1 skipped.** |
| Spot-gold hours (accuracy #7) | ✅ done | PAXG trades 24/7 but the spot gold it tracks shuts Fri 17:00 → Sun 18:00 ET, daily 17:00–18:00 ET, and on CME metals holidays — the XAU bias was treating weekend thin-book PAXG drift as a gold signal (the weekend rule only capped GREEN→YELLOW for both assets). New pure `session.spot_gold_status(now)` → {open, reason weekend/holiday/daily break, reopens_at Dhaka}, pytz America/New_York so EST/EDT shift automatically (reopen = Mon 05:00 Dhaka winter / 04:00 summer); holidays in `SPOT_GOLD_HOLIDAYS` (Christmas 2026, New Year 2027, Good Friday 2027-03-26, Christmas-observed 2027-12-24). `brain.build_atlas_state` (still pure) suppresses the published XAU bias to NEUTRAL/0 BEFORE `decide_stance` — so closed gold can never drive AGGRESSIVE, and the morning brief (which calls brain directly) gets it too — adds an INFO alert naming the reopen time, and exposes `xau_market` + `xau_bias_raw` (additive). Outcome tracking records `market_open` + the raw read and grades closed-market rows in a separate `closed_market_raw` bucket, excluded from the published hit rates — evidence for whether the suppression is right. Dashboard XAU panel: SPOT CLOSED · OPENS … badge, bias greyed. +19 tests (`tests/test_spot_gold_hours.py`, outcomes); one exact-key schema test extended. **Full suite 729 → 747 passed, 1 skipped.** |
| HTF structure + key levels (accuracy #3) | ✅ done | The bias read only 5m candles, blind to the bigger trend and to the levels traders watch. **Data:** a 1h REST series per asset (`HTF_KLINE_LIMIT`=240 ≈ 10 days, same host walk as the 5m seed, refreshed every `HTF_REFRESH_SECONDS`=900 by `_htf_refresh_loop`; a failed fetch keeps the previous series — no extra WS stream). **Pure `src/engine/structure.py`:** EMA / ATR / UTC-aligned 4h aggregation; `htf_trend` = price vs EMA50(1h) and EMA20(4h) in 1h-ATR units (÷`HTF_TREND_FULL_ATR`, clamped) → score + UP/DOWN/FLAT (`HTF_TREND_FLAT`); `key_levels` = previous UTC-day high/low (1h), Asia range 06:00–13:00 Dhaka (`asia_forming` while open, 5m), current session-window open; `level_context` phrases (above/testing PDH·PDL, above/below/inside Asia range, `HTF_LEVEL_NEAR_ATR`). Snapshot gains `htf` + `levels` (additive, None-safe). **Bias (brain, still pure):** a lean AGAINST a clear 1h/4h trend keeps `HTF_COUNTER_TREND_FACTOR`=0.7 of its strength (can fall to NEUTRAL); agreement is named but not inflated; reason gains "· against the 1h/4h downtrend, above Asia high". Levels inform the reason only — no stance effect until outcome data supports one. **Outcomes:** per-asset `htf` label recorded; new `by_htf` (with/against/flat) bucket to verify the 0.7 cut. **Dashboard:** STRUCTURE block (1H/4H arrows, label, PDH/PDL, Asia range, session open, context) on both asset panels. +18 tests (`tests/test_structure.py`, outcomes). **Full suite 747 → 765 passed, 1 skipped.** |
| Order-flow magnitude + CVD divergence (accuracy #5) | ✅ done | The flow vote was CVD SIGN only (a 0.01 BTC net buy weighed the same as a 500 BTC one; PAXG needed a hand-set floor). New pure functions in `src/engine/structure.py` over the 5m candles (same §2 sign: delta = 2·taker_buy − volume): `imbalance_series` = rolling Σdelta/Σvolume over `FLOW_WINDOW_BARS`=12 — scale-free in [-1,+1]; `order_flow` → `signal` = sign(imbalance) × percentile of |imbalance| within the asset's OWN rolling history (self-calibrating per asset; needs `FLOW_MIN_BARS`=48), plus `cvd_divergence` (last 1h vs prior 1h: higher price high on a lower CVD high → BEARISH, lower low on a higher CVD low → BULLISH; CVD gap must be ≥ `FLOW_DIVERGENCE_MIN_FRACTION` of recent volume). Snapshot gains `flow` (additive). **Bias:** the CVD vote now carries magnitude (weight × |signal|); legacy sign rule kept when `flow` is absent; a divergence AGAINST the lean keeps `FLOW_DIVERGENCE_FACTOR`=0.8 (agreement named, not inflated). Session-anchored CVD display unchanged. **Outcomes:** `flow_div` recorded; `by_divergence` (with/against/none) bucket. **Dashboard:** FLOW line (imbalance %, percentile, BEAR/BULL DIV) in the STRUCTURE box. +12 tests (`tests/test_order_flow.py`, outcomes). **Full suite 765 → 777 passed, 1 skipped.** |
| BTC derivatives positioning (accuracy #4) | ✅ done | Spot-only flow couldn't see leverage crowding. New `src/collectors/derivatives.py` (free Binance USDⓈ-M endpoints on `fapi.binance.com`, no key): `premiumIndex` funding, 5m `openInterestHist` → 1h OI change (`DERIV_OI_LOOKBACK`=12), `globalLongShortAccountRatio`; pure parsers + `assess_crowding` (LONGS when funding ≥ `FUNDING_HOT` 0.05%/8h with OI rising ≥ `OI_RISING_PCT` or L/S ≥ `LS_RATIO_HIGH`; SHORTS mirror at `FUNDING_COLD` / `LS_RATIO_LOW`); `fresh` gate drops a reading older than `DERIV_MAX_AGE_MINUTES` (never shown as current). Refreshed every 5 min on the shared scheduler, primed at startup (15s cap). New `src/collectors/enrichment.py` `enrich_snapshots` attaches `btc['derivatives']` for both the api rebuild and the morning brief. **Bias (brain, still pure):** a BTC lean WITH the crowded side keeps `DERIV_CROWDED_FACTOR`=0.85 ("crowded longs"), against it is named "squeeze fuel" with no boost; api `add_crowding_alert` adds a WARNING. **Outcomes:** `crowding` recorded; `by_crowding` bucket (BTC). **Dashboard:** FUND / OI / L-S / CROWDED line in the BTC STRUCTURE box. Not live-verifiable from the dev container (fapi not allowlisted) — verify on EC2. +10 tests (`tests/test_derivatives.py`, outcomes). **Full suite 777 → 787 passed, 1 skipped.** |
| DXY trend → gold bias (accuracy #6) | ✅ done | DXY was a display-only number. `src/collectors/macro.py` now keeps the 5m closes from the same Yahoo chart call (pure `parse_yahoo_closes`, nulls skipped) and pure `dxy_trend` → ~2h % change (`DXY_TREND_LOOKBACK_MINUTES`=120) labelled UP/DOWN/FLAT (`DXY_TREND_FLAT_PCT`=0.10); None when the newest print is older than `DXY_TREND_MAX_LAG_MINUTES`=30 (index shut — a stale move is not live) or the fetch itself is past `DXY_MAX_AGE_MINUTES` (`get_dxy_trend`). `enrich_snapshots` attaches `xau['dxy_trend']`. **Bias (brain, still pure):** a gold lean in the SAME direction as a clear DXY move ("fighting the dollar") keeps `DXY_CONFLICT_FACTOR`=0.85; a lean the dollar confirms is named, not inflated; FLAT/absent → unchanged. **Outcomes:** `xau.dxy` recorded; `by_dxy` bucket (with = call agrees with the inverse DXY move). **Dashboard:** DXY cell shows ↑/↓ with the % move in its tooltip. Yahoo not reachable from the dev container — verify on EC2. +9 tests (`tests/test_dxy_trend.py`, outcomes). **Full suite 787 → 796 passed, 1 skipped.** |
| PAXG peg check (accuracy #8) | ✅ done | XAU = PAXG is a load-bearing assumption (§2 rule 3) that nothing checked. New `src/collectors/gold_ref.py`: Yahoo `GC=F` 5m closes (same Yahoo client/parser as DXY) paired bar-for-bar with the collector's PAXG candles (new read-only `PriceCollector.closes`). Pure `premium_series` + `assess_peg`: futures sit at a drifting carry premium, so the test is RELATIVE — premium = mean of the last `PAXG_PEG_RECENT_BARS`=3 paired bars vs baseline = median of the earlier ones; \|deviation\| ≥ `PAXG_DEPEG_PCT`=0.5% → DEPEG; < `PAXG_PEG_MIN_SAMPLES`=24 → UNKNOWN; newest paired bar older than `GOLD_REF_MAX_LAG_MINUTES`=30 (futures shut) → None; cached read older than `GOLD_REF_MAX_AGE_MINUTES` → None. 5-min job on the shared scheduler + startup prime (15s cap). `enrich_snapshots` attaches `xau['peg']`. **Bias (brain, still pure):** DEPEG → gold lean keeps `PAXG_DEPEG_FACTOR`=0.6, reason leads with "PAXG off its gold peg"; api `add_depeg_alert` WARNING (spot open only). **Outcomes:** `xau.peg` recorded. **Dashboard:** PEG line (premium vs GC, normal, DE-PEGGED in red) on the XAU panel. Yahoo not reachable from the dev container — verify on EC2. +6 tests (`tests/test_paxg_peg.py`). **Full suite 796 → 802 passed, 1 skipped.** |
| Path-to-AGGRESSIVE checklist (accuracy #11) | ✅ done | "Why am I only CAUTIOUS?" had no direct answer. Pure `api.build_aggressive_checklist(state)` runs AFTER every clamp (so it explains the FINAL stance) → `state['aggressive_checklist']` = 7 ticked items (session GREEN · no Tier-1 within 4h / news LOW · volatility ≤ `ATR_SPIKE_PERCENTILE` via the same `_desk_volatility` brain uses · a non-NEUTRAL bias > `BIAS_STRONG` · live data · no DANGER alert · no stand-down flag), each with a live detail, plus `met`/`total`/`all_met`, and `held_by` = the binding stance reason when everything is met but a post-brain guard (spread, XAU-only, divergence…) still holds CAUTIOUS. Advisory only — never moves the stance. **Dashboard:** new `AggressiveChecklist.jsx` chip row under the StanceBar (✓/✗, detail on hover, dims with the feed). +5 tests (`tests/test_aggressive_checklist.py`). **Full suite 802 → 807 passed, 1 skipped.** |
| Evening review (accuracy #12) | ✅ done | ATLAS told the trader what to do but never how its calls went. New `src/outputs/review.py`: daily at `EVENING_REVIEW_HOUR:MINUTE` (23:40 Dhaka, NY Close) on the shared scheduler it grades TODAY's logged predictions (+1h and to-session-end hit rate + mean edge per asset, small-sample flagged), adds a rolling `EVENING_REVIEW_ROLLING_DAYS`=14 +1h line against the always-long baseline, the stance time share (pure `stance_share`), and today's alert counts by type with an undelivered warning (pure `alert_counts` over the alert log). Pure `format_evening_review` → Telegram HTML, Discord gets the plain-text mirror; the send is recorded as `EVENING_REVIEW` in the alert log; `send_evening_review` never raises. +5 tests (`tests/test_evening_review.py`). **Full suite 807 → 812 passed, 1 skipped.** |
| News-score calibration (accuracy #10) | ✅ done | The 1–5 headline score and §8 direction table were never checked against price. **Record:** `news.poll_once` now logs every FRESH, non-seed headline scoring ≥ `NEWS_LOG_MIN_SCORE`=2 (score, tier, source, inferred BTC/XAU direction, theme, alert_eligible, seen_at) to `data/news_scored/YYYY-MM.jsonl` via `src/outputs/news_log.py` — failure-isolated, after the gate decision, never on the alert path. **Grade (pure `src/engine/news_calibration.py`):** prices come from the outcome log (nearest non-stale sample within `NEWS_CAL_MATCH_TOLERANCE_MINUTES`=5 of seen_at and of +30/+60m, `NEWS_CAL_HORIZONS`); per asset/horizon/score → mean \|move\| and `vs_base` (÷ the unconditional mean \|move\| of every window in the period — >1 means that score finds movers), plus hit rate / mean edge for bullish/bearish calls (outcome flat bands). **Read:** `GET /api/news-calibration?days=N` (1–90, off-loop) and `python -m src.outputs.news_log [days]`. Measurement only — scoring unchanged until the data argues for it. Test isolation via `conftest._isolate_news_log`. +7 tests (`tests/test_news_calibration.py`). **Full suite 812 → 819 passed, 1 skipped.** |
| BLS actuals at release (accuracy #9) | ✅ done | The T4 surprise read waited ~30 min for the feed's `actual`. New `src/collectors/bls.py` (BLS public API v2, six series: CPI SA/NSA, core SA/NSA, total nonfarm, unemployment; optional `BLS_API_KEY`). Pure `parse_bls_response` (M13 annuals skipped) → `compute_values` formats feed-identical strings (CPI/Core m/m and y/y to 0.1%, NFP change as `227K`, unemployment `4.2%`) each tagged with its reference month; `match_series_key` maps feed titles; `resolve_actuals` applies a value ONLY when its month = release month − 1 (`expected_period`) — last month's print can never pass as today's. `refresh_bls_actuals` runs every `BLS_POLL_SECONDS`=120 but makes NO call unless a covered release is inside [release, +`BLS_RELEASE_WINDOW_MINUTES`=20] with an empty actual. Results go into a bounded calendar overlay (`calendar.set_actual_override`, keyed name\|datetime since CPI m/m and Core CPI m/m share an event_id) applied by `get_recent_released_events` only where the feed's own actual is empty (`actual_source: "BLS"`), so surprise / reaction push / stance guard all see it minutes earlier and the feed wins once it catches up. bls.gov not reachable from the dev container — verify on EC2 at the next CPI/NFP. +6 tests (`tests/test_bls_actuals.py`). **Full suite 819 → 825 passed, 1 skipped.** |
| Walk-forward calibration tool (accuracy #2) | ✅ done | The weights (35/25/25/15) and neutral band 20 were hand-picked with no way to test alternatives. **Inputs:** `compute_asset_bias` now also returns `components` (the four raw signals in [-1,1] + `multiplier` = product of the context modifiers applied); brain publishes `btc_bias_components` / `xau_bias_components` (additive; XAU = the raw pre-suppression read); outcome records and graded rows carry them (+ `ts`). **Tool (pure `src/engine/calibrate.py`):** re-scores past calls under every weight set on the 4-signal simplex (`CALIBRATE_WEIGHT_STEP`=0.1 → 286) × `CALIBRATE_BANDS`; objective = edge per OPPORTUNITY (Σ edge ÷ all rows — a first cut by mean edge per call was caught by its own test rewarding mere selectivity); walk-forward over `CALIBRATE_FOLDS`=5 chronological folds (pick on the past, score on the next fold beside the CURRENT settings; folds with < `CALIBRATE_MIN_TEST_CALLS` skipped). **Guard rails:** `status=insufficient` and NO suggestion below `CALIBRATE_MIN_ROWS`=500 calls; `suggest` only when the candidate won a majority of folds AND pooled out-of-sample; never writes settings — a human applies it. CLI `python -m src.engine.calibrate [days] [btc\|xau] [horizon]` (~5s per asset on 2k rows). Usable once 2–4 weeks of component-carrying logs exist (components only start accumulating with this deploy). +7 tests (`tests/test_calibrate.py`). **Full suite 825 → 832 passed, 1 skipped.** |
| Delivery message redesign | ✅ done | All 8 outbound message types (Morning Brief, Pre-Event, Breaking, Stance Change, Post-Release Read, Delivery-Gap notice, Evening Review + the Discord mirrors) now share ONE card system — new pure `src/outputs/message_design.py`: `card(...)` describes a message once (emoji · kind · severity · headline · tag · fields · sections · ▶ action · source url · time) and `to_telegram` (HTML: bold title + tag, bold headline, exactly two ━ rules, blank-line-separated blocks, `<blockquote>▶ action</blockquote>`, `Read source →` link, italic footer `ATLAS · advisory only · HH:MM Dhaka`; escapes once then converts `**x**`; over 4096 chars drops whole section lines from the end so a cut never splits a tag) / `to_discord` (rich embed with severity colour from `DISCORD_COLOR_*` — new INFO/NOTICE/OK — inline BTC/XAU/DXY fields, ▶ Action field, footer, ISO timestamp, url; Discord limits enforced) / `to_plain`. Consistent vocabulary: `bias_chip`/`bias_value` ("🟢 **BTC** Bullish 64", ⚪ Neutral with no number), `stance_chip`, `dir_word` (📈 bullish / 📉 bearish / ↔ mixed), one `DIVERGENCE_LINE`. **Content fixes:** Discord now gets real embeds for every type (was HTML-stripped plain text except Breaking); the Morning Brief carries the §9 overall stance ("🎯 STANCE AT HH:MM"); session plan merges back-to-back green windows and lists blackouts in time order; Breaking keeps the source link + timestamp. Senders unchanged in contract (`send_discord_message` accepts an embed payload dict or a str). Tests re-pinned to the new layout + `tests/test_message_design.py` (10). **Full suite 832 → 841 passed, 1 skipped.** |
| Trade journal | ✅ done | The trader's OWN trades, graded against what ATLAS said at entry — the one question outcome tracking can't answer (*do I do better trading with ATLAS than against it?*). **Pure `src/engine/journal.py`:** `parse_command` (`/long btc 97250 sl 96800 tp 98500 note`, `/short`, `/close #id\|asset [price]`, `/cancel`, `/trades`, `/journal [days]`, `/status`, `/help`; asset aliases, comma prices, `@BotName` suffix), `alignment` (with/against/neutral vs the asset's bias), `entry_context` (stance + reason, session, news risk, next event, bias + strength, checklist met/total, ATLAS price + staleness; `unknown` alignment when state isn't fresh), `trade_metrics` (signed %, R from the stop, win/loss/scratch at `JOURNAL_SCRATCH_PCT`), `validate_stops` (wrong-side stop/target rejected as a typo), `replay` (append-only open/close/cancel events → trades, malformed/out-of-order skipped), `summarize_journal` (overall + by alignment / stance / session quality / asset / side, small-sample flag at `JOURNAL_MIN_SAMPLES`), `journal_insights` (with vs against compared in the same unit — R only when both buckets have full stops). **I/O `src/outputs/journal_log.py`:** `data/journal/trades.jsonl` (git-ignored), `open_trade` / `close_trade` / `cancel_trade` → reply cards; a blank price uses the ATLAS live price but is **refused when the state or that asset is stale** (a frozen price is never stamped as a fill); CLI `python -m src.outputs.journal_log [days]`. **Telegram `src/outputs/telegram_commands.py`:** long-polls `getUpdates`, answers ONLY `TELEGRAM_CHAT_ID`, refuses commands older than `TELEGRAM_COMMAND_MAX_AGE_SECONDS` (sent while offline), registers the `/` menu, backs off on errors and HTTP 409 (only one process may poll a bot); `/status` says STALE plainly instead of showing an old stance. Started from the api lifespan (`TELEGRAM_COMMANDS_ENABLED`), fed by `_journal_state` (same freshness gate as `/api/state`). **API:** `GET /api/journal`, `POST /api/journal/trades`, `POST /api/journal/trades/{id}/close` / `cancel`. **Evening review** gains a 📒 YOUR TRADES TODAY section (only on days with trades). **Dashboard:** `JournalPanel.jsx` — overall / with-bias / against-bias stats, insights, open trades with live P&L (only while the feed is live), close/cancel, quick LONG/SHORT form; rebuilt. Runbook troubleshooting covers the 409 and backing up the journal. +15 tests (`tests/test_journal.py`, journal isolated in `conftest`). **Full suite 841 → 856 passed, 1 skipped.** |

---

## 14. Glossary

- **Stance** — the single output: AGGRESSIVE / CAUTIOUS / STANDDOWN.
- **Bias** — directional lean per asset: BULLISH / BEARISH / NEUTRAL + 0–100 strength.
- **Standdown** — suppress trading flag, triggered by Tier 1 news proximity.
- **PAXG** — Pax Gold, Binance token used as the XAUUSD proxy.
- **CVD** — Cumulative Volume Delta. Remember: `is_buyer_maker=True` = seller aggressive.
- **Tier** — event impact class (1 highest). Drives RED session override + alert priority.
