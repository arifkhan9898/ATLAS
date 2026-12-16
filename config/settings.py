"""ATLAS — central configuration (single source of truth).

Per CLAUDE.md §11: every threshold, symbol, window, and secret used across the
project lives here as a named constant. No magic numbers anywhere else.

All times are Asia/Dhaka (UTC+6) — store internally as UTC, display as Dhaka
(CLAUDE.md §2). Secrets load from .env via python-dotenv.
"""
from __future__ import annotations

import logging
import os
from pathlib import Path

from dotenv import load_dotenv

logger = logging.getLogger(__name__)

# ── Load .env ────────────────────────────────────────────────────────────────
# .env lives in the project root (one level above config/). It is optional in
# development; get_secret() warns for any *required* secret that is missing so
# the system can degrade gracefully (CLAUDE.md §11) instead of crashing.
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(_PROJECT_ROOT / ".env")

# ── Timezone (CLAUDE.md §2) ──────────────────────────────────────────────────
DHAKA_TZ = "Asia/Dhaka"               # display tz; internal storage stays UTC

# ── Symbols (CLAUDE.md §2, §6) ───────────────────────────────────────────────
BTC_SYMBOL = "BTCUSDT"
# PAXG (Pax Gold) is the XAUUSD proxy — we do NOT use MT5 (CLAUDE.md §2).
XAU_SYMBOL = "PAXGUSDT"

# ── Session windows (CLAUDE.md §7) ───────────────────────────────────────────
# name -> (start "HH:MM", end "HH:MM", base_quality). Times are Dhaka (UTC+6).
# base_quality is one of GREEN | YELLOW | RED; downgrades are applied in
# session.py (news proximity, ATR spike, weekend) on top of these bases.
# The BASE table is calibrated to US STANDARD time (EST, winter): a US 09:30 NY open
# lands 19:30 Dhaka, matching the London/NY Overlap start below (and the hardcoded
# calendar's EST 19:30 releases). See SESSION_WINDOWS_US_DST for the summer offset.
SESSION_WINDOWS: dict[str, tuple[str, str, str]] = {
    "Dead Zone":         ("00:00", "06:00", "RED"),
    "Asia Open":         ("06:00", "09:00", "YELLOW"),
    "Asia Momentum":     ("09:00", "11:00", "GREEN"),
    "Asia Close":        ("11:00", "13:00", "YELLOW"),
    "Pre-London":        ("13:00", "15:00", "YELLOW"),
    "London Open":       ("15:00", "17:30", "GREEN"),
    "London Core":       ("17:30", "19:30", "GREEN"),
    "London/NY Overlap": ("19:30", "21:30", "GREEN"),
    "NY Core":           ("21:30", "23:00", "YELLOW"),
    "NY Close":          ("23:00", "00:00", "RED"),
}

# Audit A2 — DST-aware calibration. Asia/Dhaka has no DST, but London/NY DO: during
# US Daylight time (EDT, 2nd Sun Mar → 1st Sun Nov) the London/NY sessions occur 1h
# EARLIER in Dhaka (a US 09:30 open is 18:30 Dhaka, not 19:30 — exactly the EDT 18:30
# vs EST 19:30 offset the hardcoded calendar already encodes). session.py selects this
# table for dates inside the US-DST span. The London/NY block (Pre-London → NY Close)
# is shifted 1h earlier; the slack is absorbed by a 1h-shorter Asia Close and a
# 1h-longer NY Close so the day still tiles exactly (no gaps/overlaps).
SESSION_WINDOWS_US_DST: dict[str, tuple[str, str, str]] = {
    "Dead Zone":         ("00:00", "06:00", "RED"),
    "Asia Open":         ("06:00", "09:00", "YELLOW"),
    "Asia Momentum":     ("09:00", "11:00", "GREEN"),
    "Asia Close":        ("11:00", "12:00", "YELLOW"),   # -1h (gives the hour to Pre-London)
    "Pre-London":        ("12:00", "14:00", "YELLOW"),   # ── London/NY block, all -1h ──
    "London Open":       ("14:00", "16:30", "GREEN"),
    "London Core":       ("16:30", "18:30", "GREEN"),
    "London/NY Overlap": ("18:30", "20:30", "GREEN"),
    "NY Core":           ("20:30", "22:00", "YELLOW"),
    "NY Close":          ("22:00", "00:00", "RED"),      # +1h (absorbs the freed hour)
}

# Valid session-quality values. Used as the validation oracle in the test suite
# (test_config / test_brain); session.py reads SESSION_WINDOWS directly, so this set
# is intentionally not referenced in src/ — it is the canonical vocabulary, not dead code.
SESSION_QUALITIES = ("GREEN", "YELLOW", "RED")

# ── News timing windows in minutes (CLAUDE.md §5 stance logic, §7) ───────────
STANDDOWN_MINUTES = 30      # Tier 1 within this many minutes  → STANDDOWN
CAUTION_MINUTES = 90        # Tier 1 within this many minutes  → CAUTIOUS (reduce size)
SESSION_RED_MINUTES = 45    # Tier 1 within this many minutes  → force session quality RED
NEWS_MEDIUM_MINUTES = 240   # Tier 1 within this many minutes  → news_risk_level MEDIUM
                            # (beyond this, and Tier 1 only this session, risk is LOW)
PRE_EVENT_WARNING_MINUTES = 45  # fire the §9 Type B Pre-Event Warning once a Tier 1 event
                                # is within this many minutes (Telegram + Discord)
BREAKING_STANDDOWN_MINUTES = 60  # audit H1: a live breaking alert seen within this many
                                 # minutes moves the STANCE (not just the alert feed) —
                                 # score-5 → STANDDOWN, score-4 → at least CAUTIOUS. Shorter
                                 # than the 180m display window so a stale headline doesn't
                                 # pin the desk; long enough to cover a live catalyst.

# ── Bias thresholds (CLAUDE.md §5) ───────────────────────────────────────────
BIAS_STRONG = 60           # bias_strength strictly above this = strong/actionable lean

# ── Asset-bias signal weights & normalisation (CLAUDE.md §5 — Session 3) ──────
# brain.compute_asset_bias blends four signals into a net score in [-1, +1].
# The four WEIGHTS MUST total 1.0 so the weighted sum stays in range and
# strength = round(|score| * 100) lands in 0–100.
BIAS_WEIGHT_VWAP = 0.35        # VWAP position (price vs rolling VWAP)
BIAS_WEIGHT_MOMENTUM = 0.25    # 1h price momentum
BIAS_WEIGHT_TREND = 0.25       # 24h price trend
BIAS_WEIGHT_CVD = 0.15         # order flow (CVD sign) — lighter confirmation vote
# Each signal is normalised so the value below equals a full ±1 vote, then clamped.
BIAS_VWAP_FULL_PCT = 1.0       # % away from VWAP that counts as a full ±1 vote
BIAS_MOMENTUM_FULL_PCT = 1.0   # 1h % change that counts as a full ±1 vote
BIAS_TREND_FULL_PCT = 3.0      # 24h % change that counts as a full ±1 vote
BIAS_NEUTRAL_BAND = 20         # strength strictly below this = NEUTRAL (no clear lean)
# Per-asset overrides for the bias full-vote normalisation (absent symbol → BTC scalars
# above). PAXG's smaller ranges need tighter denominators so gold's genuine moves aren't
# compressed toward NEUTRAL (SYSTEM_ANALYSIS.md §3 / T1). Weights are unchanged, so the
# sum-to-1 invariant and strength=|score|*100 range hold.
BIAS_FULL_PCT_BY_SYMBOL: dict[str, dict[str, float]] = {
    XAU_SYMBOL: {"vwap": 0.4, "momentum": 0.3, "trend": 1.5},
}
# Per-asset CVD magnitude floor: below this, the order-flow sign vote is suppressed (0).
# Default 0 for unlisted symbols (BTC unchanged). PAXG value is PROVISIONAL (T2).
CVD_MIN_MAGNITUDE_BY_SYMBOL: dict[str, float] = {XAU_SYMBOL: 1.0}

# ── Volatility (CLAUDE.md §7) ────────────────────────────────────────────────
ATR_SPIKE_PERCENTILE = 80  # ATR percentile above this = volatility spike (downgrade)
ATR_SPIKE_PERCENTILE_XAU = 85  # gold's higher bar before its ATR counts toward desk
                               # volatility — PAXG's thin tape can spike a percentile off
                               # one illiquid bar, so it must clear a clearer threshold (T5)

# ── Surprise-magnitude weighting (CLAUDE.md §8 — "T4 v1") ────────────────────
# When a scheduled release prints its `actual`, surprise.py measures how far it
# beat/missed forecast and scales conviction. The per-family DEADBAND is the
# surprise size that equals 1 "unit" of surprise (m = |measure| / deadband):
#   • inflation / unemployment / rate → ABSOLUTE percentage-points (pp).
#   • nfp / gdp_advance               → RELATIVE fraction of |forecast|.
SURPRISE_DEADBAND_BY_FAMILY: dict[str, float] = {
    "inflation": 0.10, "unemployment": 0.10, "rate": 0.01,   # absolute pp
    "nfp": 0.08, "gdp_advance": 0.10,                         # relative fraction
}
# Conviction tiers keyed on m: (m_upper_inclusive, level, multiplier). First tier
# whose upper bound covers m wins (INLINE if m<=1, BEAT if <=2, STRONG if <=4, else SHOCK).
SURPRISE_CONVICTION_TIERS: tuple[tuple[float, str, float], ...] = (
    (1.0, "INLINE", 1.0), (2.0, "BEAT", 1.3), (4.0, "STRONG", 1.6), (float("inf"), "SHOCK", 2.0),
)
# How far back a released event is considered a "recent reaction" for the dashboard.
SURPRISE_RECENT_WINDOW_MINUTES = 120
# T4 follow-up: post-release reactions at these conviction levels are PUSHED once to
# Telegram + Discord (BEAT stays dashboard/feed-only — a modest miss isn't worth a ping).
EVENT_REACTION_PUSH_LEVELS: tuple[str, ...] = ("STRONG", "SHOCK")

# ── News scoring (CLAUDE.md §8) ──────────────────────────────────────────────
ALERT_SCORE_MIN = 4        # score >= this (out of 5) → immediate Telegram + Discord alert

# ── Telegram / Morning Brief (CLAUDE.md §9 Type A — Session 4) ────────────────
MORNING_BRIEF_HOUR = 6     # daily Morning Brief fires at this Dhaka hour…
MORNING_BRIEF_MINUTE = 0   # …and this minute (06:00 Dhaka)
MORNING_BRIEF_LEAD_MINUTES = 2   # audit P1: fire this many minutes BEFORE 06:00 so the
                                 # brief is in the trader's hand BY 06:00 (it lands seconds
                                 # after firing). The brief's own caption stamps the ACTUAL
                                 # build time, so a late (misfire-grace) send is labelled
                                 # honestly rather than a fixed "06:00".
BRIEF_SEND_MAX_ATTEMPTS = 3      # audit A4: bounded PER-CHANNEL retry for the brief sends
                                 # (2026-07-03: was total-failure-only — Discord succeeding
                                 # suppressed Telegram's retries and lost the primary brief)
BRIEF_RETRY_DELAY_SECONDS = 10   # short backoff between brief send attempts
POST_EVENT_BLACKOUT_MINUTES = 30  # blackout extends this many minutes AFTER an event
                                  # (pre-event side reuses STANDDOWN_MINUTES = 30)
TELEGRAM_API_BASE = "https://api.telegram.org"  # Bot API host (no trailing slash)
TELEGRAM_TIMEOUT = 15      # httpx POST timeout for the Bot API (seconds)

# Accuracy #12 — evening review: how today's calls actually did (graded from the
# outcome log), how long each stance held, and what alerts went out. Sent to both
# channels at 23:40 Dhaka (inside NY Close, before the Dead Zone).
EVENING_REVIEW_HOUR = 23
EVENING_REVIEW_MINUTE = 40
EVENING_REVIEW_ROLLING_DAYS = 14   # the rolling-accuracy line under today's numbers

# ── Trade journal (src/engine/journal.py + src/outputs/journal_log.py) ──────
# The trader's OWN trades, logged from Telegram (/long /short /close) or the API,
# each stamped with what ATLAS said at entry, so the report can answer "do I do
# better when I trade with ATLAS?". Append-only event log (open/close lines).
JOURNAL_PATH = str(_PROJECT_ROOT / "data" / "journal" / "trades.jsonl")
JOURNAL_REPORT_DAYS = 30
JOURNAL_MIN_SAMPLES = 20        # buckets below this are flagged "small sample"
JOURNAL_SCRATCH_PCT = 0.02      # |P&L| below this % counts as breakeven, not a win/loss
# Telegram commands: long-poll getUpdates and answer ONLY the configured chat id.
# Only ONE process may poll a bot — a second instance gets HTTP 409 and backs off.
TELEGRAM_COMMANDS_ENABLED = True
TELEGRAM_POLL_TIMEOUT = 25      # long-poll seconds (Telegram holds the request open)
TELEGRAM_POLL_BACKOFF_MAX = 300  # cap on the retry delay after errors / 409 conflicts
TELEGRAM_COMMAND_MAX_AGE_SECONDS = 300  # a command older than this (sent while ATLAS was down) is refused, not logged with today's context

# Accuracy #10 — news-score calibration. Every fresh headline scoring at least
# NEWS_LOG_MIN_SCORE is logged; the report pairs it with the price samples in the
# outcome log to see whether a 5 really moves price more than a 3, and whether the
# inferred direction was right. Measurement only — scoring is not changed by it.
NEWS_LOG_DIR = "data/news_scored"
NEWS_LOG_MIN_SCORE = 2
NEWS_CAL_HORIZONS = (30, 60)              # minutes after the headline was first seen
NEWS_CAL_MATCH_TOLERANCE_MINUTES = 5      # nearest outcome-log sample within ± this
NEWS_CAL_REPORT_DAYS = 30

# Accuracy #9 — faster CPI / jobs actuals from the BLS public API (free; v2 with an
# optional BLS_API_KEY in .env raises the daily quota from 25 to 500 calls). Only
# polled inside a short window after a CPI / NFP release whose `actual` is still empty,
# so a normal day makes zero calls. The faireconomy feed fills `actual` ~30 min late.
BLS_API_URL = "https://api.bls.gov/publicAPI/v2/timeseries/data/"
BLS_POLL_SECONDS = 120          # cadence inside the window
BLS_RELEASE_WINDOW_MINUTES = 20  # poll from release time to +20 min, then give up
BLS_FETCH_TIMEOUT = 10.0

# Accuracy #2 — walk-forward calibration of the bias weights / neutral band. The tool
# only SUGGESTS (it never edits this file) and refuses outright on thin data.
CALIBRATE_MIN_ROWS = 500          # graded calls with signal components, per asset/horizon
CALIBRATE_FOLDS = 5               # chronological folds (train on the past, test on the next)
CALIBRATE_MIN_TEST_CALLS = 30     # a fold whose test window yields fewer calls is skipped
CALIBRATE_MIN_TRAIN_CALLS = 50    # candidate params must make at least this many train calls
CALIBRATE_WEIGHT_STEP = 0.1       # weight grid resolution on the 4-signal simplex
CALIBRATE_BANDS = (15, 20, 25, 30, 35)
CALIBRATE_REPORT_DAYS = 60

# ── Price collector (CLAUDE.md §6, Session 2 — prices.py) ────────────────────
# Binance market-data plumbing. PAXGUSDT is the XAUUSD proxy (§2). All values are
# named here so prices.py carries no magic numbers (§11).
KLINE_SEED_LIMIT = 288     # 5m candles seeded via REST = 24h of history (288 * 5m)
# Per-symbol window override (absent symbol → KLINE_SEED_LIMIT). PAXG's thin candles
# make a 24h ATR/VWAP/percentile noisy, so gold holds a longer 48h window (576 * 5m)
# to stabilise its rolling stats (T6). Binance REST klines cap is 1000, so 576 is fine.
KLINE_SEED_LIMIT_BY_SYMBOL: dict[str, int] = {XAU_SYMBOL: 576}
ATR_PERIOD = 14            # True-Range ATR lookback (candles)
SPARK_POINTS = 10          # closes in the dashboard mini-sparkline (matches §5 mock)
STALE_SECONDS = 45         # snapshot is_stale if no message within this many seconds.
                           # Widened from 30 (== STATE_REBUILD_SECONDS) so a quiet symbol
                           # does not flap stale at a rebuild boundary (T3). Both symbols
                           # share one combined stream, so this is intentionally not per-asset.
WS_STALE_SECONDS = 90      # audit A3: a SEPARATE live-tape clock, bumped only by STREAMED
                           # WS frames (not REST re-seeds). Once the socket has proven
                           # itself and then goes silent this long, the snapshot reads
                           # stale even while REST re-seeds keep last_message_time fresh —
                           # so a dead tick-stream can't hide behind coarse re-seeds. 90s
                           # (3× the rebuild) gives margin over a normal quick reconnect.
WS_BACKOFF_BASE = 1.0      # exponential reconnect backoff base (seconds)
WS_BACKOFF_MAX = 60.0      # reconnect backoff ceiling (seconds)
KLINE_INTERVAL = "5m"      # candle interval for both REST seed and WS stream
BINANCE_WS_BASE = "wss://stream.binance.com:9443/stream"
# REST seed for kline history. The PRIMARY host is Binance's public market-data
# mirror (data-api.binance.vision) — identical /api/v3 surface, no API key, and NOT
# geo-/network-restricted the way api.binance.com is in some regions (in the seed-
# failure incident the WS stream stayed up while api.binance.com timed out). The
# collector tries each host IN ORDER and seeds from the first that responds
# (graceful degradation, CLAUDE.md §11).
BINANCE_REST_HOSTS = [
    "https://data-api.binance.vision",
    "https://api.binance.com",
]
BINANCE_REST_KLINES_PATH = "/api/v3/klines"
# Ordered full URLs the seed tries in turn (first reachable host wins).
BINANCE_REST_KLINES_URLS = [host + BINANCE_REST_KLINES_PATH for host in BINANCE_REST_HOSTS]
# Back-compat alias (the original single-URL name) → the primary host, so existing
# imports / docs / tests that reference BINANCE_REST_KLINES still resolve.
BINANCE_REST_KLINES = BINANCE_REST_KLINES_URLS[0]
BINANCE_REST_TIMEOUT = 10  # httpx GET timeout PER HOST for the REST kline seed (seconds)
SEED_REPAIR_INTERVAL = 60  # background self-heal cadence (seconds): re-seed any symbol
                           # left COLD by a failed initial REST seed until a host
                           # responds. Closes the "WS up but seed failed → atr/vwap cold
                           # for hours" gap (the reconnect re-seed only fires on a WS drop).
# Session-anchor CVD (Option C — kline-derived, gap-proof): when True, snapshot() sums
# the kline taker-buy CVD over only the candles since the current Dhaka §7 window opened
# (net aggressive order flow WITHIN the window); when False, over the whole held deque
# (~24-48h). Either way CVD is reconstructed from klines, so it survives a WS reconnect.
# brain stays sign-only (BTC/PAXG magnitudes differ ~20×).
CVD_SESSION_ANCHOR = True

# ── Higher-timeframe structure (accuracy #3) ─────────────────────────────────
# A second, slower candle series per asset — 1h bars over REST (no extra WS stream),
# refreshed periodically — gives the 1h / 4h trend and the key levels a 5m-only bias
# cannot see. 4h bars are aggregated from the 1h series on UTC 4h boundaries.
HTF_INTERVAL = "1h"
HTF_KLINE_LIMIT = 240             # ~10 days of 1h bars (≥ 80 needed for EMA20 on 4h)
HTF_REFRESH_SECONDS = 900         # 1h structure moves slowly — refresh every 15 min
HTF_EMA_PERIOD_1H = 50            # 1h trend = price vs EMA50(1h)
HTF_EMA_PERIOD_4H = 20            # 4h trend = price vs EMA20(4h)
HTF_ATR_PERIOD = 14               # 1h ATR — the yardstick for "how far from the EMA"
HTF_TREND_FULL_ATR = 2.0          # price this many 1h-ATRs from the EMA = full ±1 trend
HTF_TREND_FLAT = 0.25             # |combined trend| below this = FLAT (no HTF opinion)
# A 5m lean AGAINST a clear HTF trend keeps only this fraction of its strength. Agreement
# is NOT rewarded (no inflation) until outcome tracking shows it earns it.
HTF_COUNTER_TREND_FACTOR = 0.7
HTF_LEVEL_NEAR_ATR = 0.25         # within this many 1h-ATRs of a level = "testing" it
ASIA_RANGE_START_HOUR = 6         # Dhaka — Asia Open
ASIA_RANGE_END_HOUR = 13          # Dhaka — end of Asia Close (Pre-London starts)

# ── Order-flow magnitude + divergence (accuracy #5) ──────────────────────────
# From the 5m candles' taker-buy volume (same §2 sign rule as CVD). Imbalance =
# Σ(2·taker_buy − volume) / Σ volume over FLOW_WINDOW_BARS → scale-free in [-1, +1],
# so BTC and thin PAXG compare directly. Its |magnitude| is ranked against the asset's
# own rolling history, so the vote self-calibrates per asset.
FLOW_WINDOW_BARS = 12             # 1h of 5m bars
FLOW_MIN_BARS = 48                # need ≥ 4h of bars before the percentile means anything
FLOW_DIVERGENCE_BARS = 12         # compare the last 1h swing with the 1h before it
# A divergence counts only when the CVD swing gap is ≥ this fraction of the recent
# window's volume — filters chop where a 0.1% CVD wiggle would flip the flag.
FLOW_DIVERGENCE_MIN_FRACTION = 0.05
FLOW_DIVERGENCE_FACTOR = 0.8      # a lean opposed by a CVD divergence keeps this much

# ── XAU spread / liquidity awareness (invariant #5) ──────────────────────────
# PAXG's bid/ask comes from Binance's free <sym>@bookTicker stream. Subscribed for
# gold ONLY — BTC's book ticks hundreds of times a second and its spread is never the
# binding constraint. Gold liquidity thins outside London; a wide spread means real
# slippage on the proxy, so it is surfaced (alert + cockpit) and stops an XAU-driven
# AGGRESSIVE. Thresholds are a v1 first cut — tune from live spread_bps readings.
SPREAD_SYMBOLS = [XAU_SYMBOL]
XAU_SPREAD_WIDE_BPS = 8.0     # spread_bps strictly above this = THIN gold liquidity
SPREAD_STALE_SECONDS = 60     # a book quote older than this is not trusted (→ UNKNOWN)

# ── Spot-gold market hours (accuracy #7) ─────────────────────────────────────
# PAXG trades 24/7 on Binance, but the SPOT gold it tracks does not: the OTC/COMEX
# market closes Fri 17:00 ET → Sun 18:00 ET, takes a daily 17:00–18:00 ET break, and
# shuts on major US holidays. A PAXG move while spot gold is shut is thin-book drift,
# not a gold signal — the XAU bias is suppressed to NEUTRAL for those hours.
SPOT_GOLD_TZ = "America/New_York"          # pytz handles EST/EDT automatically
SPOT_GOLD_CLOSE_HOUR_ET = 17               # daily close / Friday weekly close
SPOT_GOLD_OPEN_HOUR_ET = 18                # daily reopen / Sunday weekly open
# Full-day closures (ET dates). Closed from the PRIOR day's 17:00 ET to the holiday's
# 18:00 ET (merging into the weekend when the holiday is a Friday). Extend yearly with
# the calendar file — only dates confirmed as CME metals full closures belong here.
SPOT_GOLD_HOLIDAYS: tuple[str, ...] = (
    "2026-12-25",   # Christmas (Fri)
    "2027-01-01",   # New Year's Day (Fri)
    "2027-03-26",   # Good Friday
    "2027-12-24",   # Christmas observed (Dec 25 falls on a Saturday)
)

# ── Macro enrichment: DXY + US10Y (CLAUDE.md §5/§6 — OPTIONAL) ──────────────
# DXY from Yahoo's free chart endpoint, US10Y (DGS10) from FRED (free key, optional).
# The system works without either: a failed / missing / too-old value is None and the
# cockpit shows "—" (never a frozen number presented as current).
DXY_URL = "https://query1.finance.yahoo.com/v8/finance/chart/DX-Y.NYB?interval=5m&range=1d"
FRED_OBS_URL = "https://api.stlouisfed.org/fred/series/observations"
FRED_SERIES_US10Y = "DGS10"
DXY_REFRESH_MINUTES = 5          # §6 refresh cadence
US10Y_REFRESH_MINUTES = 15       # §6 refresh cadence
MACRO_FETCH_TIMEOUT = 10.0       # seconds per HTTP call
# A value whose last SUCCESSFUL fetch is older than ~3 refresh cycles is dropped to None.
DXY_MAX_AGE_MINUTES = 3 * DXY_REFRESH_MINUTES
US10Y_MAX_AGE_MINUTES = 3 * US10Y_REFRESH_MINUTES

# ── DXY trend → gold bias (accuracy #6) ──────────────────────────────────────
# Gold is priced in dollars and usually moves AGAINST the DXY. A gold lean in the SAME
# direction as a clear DXY move is fighting the dollar → keeps DXY_CONFLICT_FACTOR of
# its strength; a lean the dollar confirms is named, not inflated.
DXY_TREND_LOOKBACK_MINUTES = 120   # change measured over the last ~2h of 5m closes
DXY_TREND_FLAT_PCT = 0.10          # |change| below this = FLAT (no effect)
DXY_TREND_MAX_LAG_MINUTES = 30     # newest close older than this (DXY shut) → no trend
DXY_CONFLICT_FACTOR = 0.85

# ── PAXG peg vs COMEX gold futures (accuracy #8) ─────────────────────────────
# GC=F carries a slowly drifting futures premium over spot, so the check is RELATIVE:
# the PAXG−GC premium vs its own recent median. A jump ≥ PAXG_DEPEG_PCT means PAXG is
# not tracking gold → the XAU bias keeps PAXG_DEPEG_FACTOR and a WARNING fires.
GOLD_REF_URL = "https://query1.finance.yahoo.com/v8/finance/chart/GC=F?interval=5m&range=2d"
GOLD_REF_REFRESH_MINUTES = 5
GOLD_REF_MAX_AGE_MINUTES = 3 * GOLD_REF_REFRESH_MINUTES
GOLD_REF_MAX_LAG_MINUTES = 30    # newest paired bar older than this (futures shut) → None
PAXG_PEG_MIN_SAMPLES = 24        # ≥2h of paired history before judging
PAXG_PEG_RECENT_BARS = 3         # premium = mean of the last 3 paired bars
PAXG_DEPEG_PCT = 0.5             # |premium − baseline| ≥ 0.5% → DEPEG
PAXG_DEPEG_FACTOR = 0.6

# ── BTC derivatives positioning (accuracy #4) ────────────────────────────────
# Binance USDⓈ-M futures public REST (free, no key; geo-blocked in the US like spot —
# the EC2 box is in a non-US region). Polled; a value older than ~3 cycles reads None.
FAPI_BASE = "https://fapi.binance.com"
DERIV_SYMBOL = BTC_SYMBOL
DERIV_REFRESH_MINUTES = 5
DERIV_MAX_AGE_MINUTES = 3 * DERIV_REFRESH_MINUTES
DERIV_FETCH_TIMEOUT = 10.0
DERIV_OI_LOOKBACK_BARS = 12          # 5m OI history bars → 1h open-interest change
# Crowding = one-sided positioning that tends to unwind against itself:
FUNDING_HOT = 0.0005                 # ≥ +0.05% per 8h = longs paying up (crowded longs)
FUNDING_COLD = -0.0003               # ≤ −0.03% per 8h = shorts paying (crowded shorts)
OI_RISING_PCT = 2.0                  # 1h OI growth ≥ this % = fresh leverage piling in
LS_RATIO_HIGH = 2.5                  # global account long/short ≥ this = retail long-heavy
LS_RATIO_LOW = 0.6                   # ≤ this = retail short-heavy
DERIV_CROWDED_FACTOR = 0.85          # a BTC lean IN the crowded direction keeps this much

# ── Live economic calendar (CLAUDE.md §6, Session 5 — calendar.py) ────────────
# CALENDAR_FEED_URL is the ONE external dependency this module adds. The
# hardcoded config/events_2026.py fallback fully covers its absence — calendar.py
# NEVER leaves ATLAS without a calendar (graceful degradation, CLAUDE.md §11).
CALENDAR_FEED_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
CALENDAR_REFRESH_MINUTES = 60      # APScheduler re-fetch cadence (minutes). Audit P2:
                                   # raised 30→60 — the this-week JSON changes only a few
                                   # times a week, so hourly is plenty and halves the
                                   # block/ratelimit exposure on faireconomy.
# Audit P2: faireconomy/ForexFactory historically 403 non-browser agents (httpx's
# default is "python-httpx/…"). A browser-like UA cuts the block risk; a persistent
# block would silently degrade to the fallback and feed the C2/C3 falsely-optimistic
# path, so this is not cosmetic.
BROWSER_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
CALENDAR_COUNTRY_FILTER = "USD"    # ATLAS is US-macro focused for BTC/XAU (§6, §8)
CALENDAR_COUNTRY_LABELS = {"USD", "US", "UNITED STATES"}  # accepted US country labels
                                   # (case-insensitive; hardens parse against a feed relabel)
CALENDAR_MIN_EVENTS_SANITY = 3     # fewer live events than this → treat feed as failed
CALENDAR_FETCH_TIMEOUT = 10        # httpx GET timeout for the feed (seconds)

# ── Breaking-news per-feed backoff (audit P3) ────────────────────────────────
# A feed that 429/503s is skipped for an escalating cooldown (base × 2^streak, capped)
# instead of being hammered at the fixed poll cadence — avoids escalating a rate-limit
# into an IP block. Resets on the first success.
NEWS_FEED_BACKOFF_BASE_SECONDS = 300    # ~2–3 poll cycles skipped after the 1st failure
NEWS_FEED_BACKOFF_MAX_SECONDS = 3600    # cap the cooldown at 1h

# ── Breaking-news monitor (CLAUDE.md §6 RSS, §9 Type C — Session 6) ───────────
# RSS sources scanned for UNSCHEDULED high-impact headlines. Each is
# (name, url, credibility_weight). A dead URL at runtime simply degrades to []
# (the other feeds keep working — graceful degradation, CLAUDE.md §11).
NEWS_FEEDS: list[tuple[str, str, float]] = [
    # ── Macro / markets / geopolitics ──
    # CNBC replaces the retired Reuters agency feed (its old URL now 404s). CNBC's
    # Top News feed is reputable, free, frequently updated, and covers the same
    # macro / markets / geopolitical territory ATLAS scans for (CLAUDE.md §6, §8).
    ("CNBC",        "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=100727362", 0.95),
    ("CNBC-Econ",   "https://search.cnbc.com/rs/search/combinedcms/view.xml?partnerId=wrss01&id=20910258", 0.95),  # macro/Fed
    ("MarketWatch", "https://www.marketwatch.com/rss/topstories", 0.9),                                            # markets/geopolitics
    # Reuters business-finance via the reutersbest.com republisher (reuters.com has
    # no public RSS). Reputable content but it lags ~days, so the >60min age-guard
    # seeds rather than alerts on most of it — breadth, not a breaking-news driver.
    ("Reuters",     "https://reutersbest.com/topic/business-finance/feed/", 0.9),
    # Investing.com markets wire — fresh broad markets/geopolitics breadth. Overlaps
    # CNBC/MarketWatch somewhat; kept for redundancy + extra real-time surface area.
    ("Investing",   "https://www.investing.com/rss/news.rss", 0.9),
    # Federal Reserve monetary-policy press releases — the AUTHORITATIVE primary
    # source for the FOMC statement (CLAUDE.md §8 Tier 1). Quiet most of the year
    # (~8 FOMC events), so it usually seeds nothing; but the day it fires it carries
    # the rate decision straight from the Fed, ahead of any reporter relay.
    ("Fed",         "https://www.federalreserve.gov/feeds/press_monetary.xml", 0.95),
    # ── Forex / commodities (gold) ──
    # ForexLive rebranded to investinglive.com; point at the canonical domain
    # directly rather than relying on the legacy forexlive.com 301 redirect.
    ("ForexLive",   "https://investinglive.com/feed/news", 0.9),
    # Investing.com COMMODITIES desk — the precious-metals eyes (gold/silver levels,
    # oil, and the geopolitics driving them; CLAUDE.md §8). Replaced FXStreet
    # 2026-07-02: fxstreet.com 403-blocks AWS/datacenter IPs regardless of UA, so it
    # sat permanently "down" on the EC2 deploy — a perpetual degraded reading that
    # would train the trader to ignore the health signal. Same host as the Investing
    # wire above (proven reachable from EC2 with ATLAS's UA); general↔commodities
    # same-story overlap is absorbed by the Jaccard dedup.
    ("Investing-Comm", "https://www.investing.com/rss/news_11.rss", 0.9),
    # ── Crypto ──
    ("CoinDesk",    "https://www.coindesk.com/arc/outboundfeeds/rss/", 0.85),
    ("Cointelegraph", "https://cointelegraph.com/rss", 0.75),                                                      # crypto breadth (0.75 < dock 0.8 → docks)
]
NEWS_POLL_SECONDS = 120            # monitor loop cadence (seconds)
NEWS_DEDUP_TTL_MINUTES = 180       # recent-store retention = the dedup memory window
NEWS_MAX_AGE_MINUTES = 60          # headlines older than this are SEEDED, never alerted
NEWS_FETCH_TIMEOUT = 10            # httpx GET timeout per feed (seconds)
DEDUP_SIMILARITY_THRESHOLD = 0.6   # Jaccard token-set >= this → same story (one alert)
SOURCE_CREDIBILITY_DOCK = 0.8      # source_weight < this docks the keyword score one notch

# ── Breaking-news NOISE-REDUCTION gates (quality filter on the keyword scorer) ─
# The keyword scorer alone over-fires: routine market commentary that merely mentions
# "CPI"/"rate hike"/"war" flooded the alert stream (~15/day, mostly off-target). These
# gates (word-boundary matched, case-insensitive) demote such headlines BELOW the alert
# threshold without dropping genuine US-macro / geopolitical events.
#
# 1) COMMENTARY: a headline discussing "bets"/"expectations" about an event, or a
#    market-wrap ("set for", "despite ... war"), is anticipation/opinion, NOT the event.
NEWS_COMMENTARY_QUALIFIERS: tuple[str, ...] = (
    "bet", "bets", "wagers", "expectations", "expected to", "jitters", "odds",
    "outlook", "ahead of", "poised", "on track", "set for", "priced in",
    "speculation", "anticipation", "await", "awaits", "preview", "eyes", "despite",
    "ramp up",
)
# 2) US-relevance markers. The geo-sensitive macro keywords below earn Tier 1 ONLY when
#    the headline is US-relevant — otherwise European/Asian macro (French/German/Italian
#    CPI, ECB, Polish zloty, BOJ) floods the feed. ATLAS is US-macro focused (§8).
NEWS_US_TOKENS: tuple[str, ...] = (
    "us", "u.s", "united states", "america", "american", "fed", "federal reserve",
    "fomc", "powell", "treasury", "dollar", "greenback", "dxy", "nfp", "pce", "jobless",
)
# Tier-1 keywords that are AMBIGUOUS-geo macro → require a US token to stay Tier 1
# (they could be ECB / foreign). Inherently-US keywords (fomc, fed funds rate,
# federal funds rate) are NOT listed — they are US by definition and always alert;
# and war / attack / hack / etf / invasion / exploit are GLOBAL — never gated here.
# A headline is only demoted when ALL its Tier-1 hits fall in this set (so a mix with
# an inherently-US or global keyword is never gated).
NEWS_GEO_SENSITIVE_TIER1: frozenset[str] = frozenset({
    "cpi", "pce", "gdp advance", "rate decision", "interest rate decision",
    "rate cut", "rate hike", "rate cuts", "rate hikes", "cut rates", "cuts rates",
    "hike rates", "hikes rates", "raises rates", "lowers rates",
    "nfp", "non-farm", "nonfarm",
})
# 3) Dovish/negation tokens: near a HAWKISH theme these VOID the directional read
#    ("rate hike bets VANISH", "hike jitters EASE") → direction returns Mixed rather
#    than a false bearish call. Only applied to the hawkish themes (see scorer.py).
NEWS_DIRECTION_NEGATORS: tuple[str, ...] = (
    "vanish", "vanishes", "fade", "fades", "ease", "eases", "easing", "delay",
    "delayed", "cool", "cools", "cooling", "fall", "falls", "falling", "slow",
    "slows", "offset", "priced in", "unchanged", "no change", "hold", "holds",
)

# ── Alert log store (persistent JSONL history of generated/sent alerts) ──────
# Every SENT alert (breaking Type C / morning brief Type A / pre-event Type B) is
# appended here so there is a durable record beyond the TTL-bounded in-memory news
# store. Additive + fully failure-isolated (see src/outputs/alert_log.py). Under
# data/ (gitignored).
ALERT_LOG_PATH = str(_PROJECT_ROOT / "data" / "alerts_log.jsonl")
ALERT_LOG_MAX_BYTES = 5 * 1024 * 1024   # audit P4: rotate the JSONL past this (~5 MB).

# ── Outcome tracking (accuracy measurement — is ATLAS actually right?) ───────
# Every OUTCOME_SAMPLE_MINUTES the rebuild loop logs the stance + both biases + prices
# (one JSONL line, monthly files). Forward returns are resolved FROM THE LOG ITSELF
# (the record ~h later), so grading needs no extra fetch. Observation only — never on
# the decision path. Used to calibrate the bias weights / thresholds from evidence.
OUTCOME_LOG_DIR = str(_PROJECT_ROOT / "data" / "outcomes")
OUTCOME_SAMPLE_MINUTES = 5
OUTCOME_HORIZONS_MIN: tuple[int, ...] = (60, 240)   # + "session" (to the window's end)
OUTCOME_MATCH_TOLERANCE_MINUTES = 3   # a forward record must land within ±this of t+h
# A forward move inside ±this % is "flat" — neither a hit nor a miss (noise band).
OUTCOME_FLAT_PCT_BY_SYMBOL: dict[str, float] = {BTC_SYMBOL: 0.10, XAU_SYMBOL: 0.05}
OUTCOME_STRENGTH_BANDS: tuple[tuple[int, int], ...] = ((20, 40), (40, 60), (60, 80), (80, 101))
OUTCOME_MIN_SAMPLES = 30              # buckets below this are flagged "low sample"
OUTCOME_REPORT_DAYS = 14
                                        # On overflow the current file rolls to a single
                                        # ".1" backup and a fresh file starts, so disk is
                                        # bounded to ~2× this and reads stay bounded too.

# Audit A6/LC5: persist the Type-B pre-event dedup across restarts (so a restart
# mid-warning-window doesn't re-send) and prune past-dated ids on load (so the store
# never grows unbounded). {event_id: event_datetime_iso}. Under data/ (gitignored).
SENT_PRE_EVENTS_PATH = str(_PROJECT_ROOT / "data" / "sent_pre_events.json")

# ── Manual STANDDOWN kill-switch (audit AD6-4) ───────────────────────────────
# The ONLY operator control: create this sentinel file to force the stance to
# STANDDOWN (a gut call, a headline the RSS set missed, a broker outage); delete it
# to release. Read every rebuild (no restart needed). ATLAS never trades (§2), so this
# is advisory-only — it just makes the cockpit/alerts say STAND DOWN. Under data/
# (gitignored) so it never lands in git.
FORCE_STANDDOWN_FILE = str(_PROJECT_ROOT / "data" / "force_standdown")

# Stopwords dropped during normalisation before dedup token-similarity. Kept SMALL
# by design — they only shape dedup, never keyword tiering (which runs on raw text).
NEWS_STOPWORDS: frozenset[str] = frozenset({
    "the", "a", "an", "and", "or", "to", "of", "in", "on", "for", "at", "by",
    "as", "is", "are", "be", "with", "from", "after", "before", "amid", "over",
    "into", "its", "it", "this", "that", "than", "new", "says", "say", "said",
    "will", "has", "have", "up", "down",
})

# False-positive guard (CLAUDE.md §8 "war in price war"). A trigger word living
# INSIDE one of these phrases is NOT the event, so the phrase is stripped before
# keyword matching. Genuinely relevant compounds (trade war, tariff) are
# deliberately NOT listed here — they MUST still score.
NEWS_KEYWORD_EXCLUSIONS: dict[str, list[str]] = {
    "war":    ["price war", "bidding war", "edit war", "star wars", "tug of war"],
    "strike": ["strike a deal", "hunger strike", "on strike", "strike price"],
    "hack":   ["life hack", "growth hack", "hackathon"],
    "attack": ["attack ad", "heart attack", "panic attack"],
}

# ── Discord webhook (CLAUDE.md §9 — Session 6 mirror channel) ─────────────────
DISCORD_TIMEOUT = 10               # httpx POST timeout for the webhook (seconds)
DISCORD_COLOR_CRITICAL = 0xEF4444  # embed colour for a 5/5 (critical) alert — red
DISCORD_COLOR_HIGH = 0xF97316      # embed colour for a 4/5 (high) alert — orange
# One severity palette for every ATLAS card (src/outputs/message_design.py):
# critical = STANDDOWN / 5/5 news / SHOCK, high = warnings, info = brief / review,
# notice = delivery-gap / ops, ok = positive confirmations.
DISCORD_COLOR_INFO = 0x3B82F6      # blue
DISCORD_COLOR_NOTICE = 0xEAB308    # amber
DISCORD_COLOR_OK = 0x22C55E        # green

# ── API + WebSocket server / orchestration (CLAUDE.md §5/§6, Session 7 — api.py) ─
# The single-process service: FastAPI exposes the shared AtlasState over HTTP and
# pushes it over a WebSocket every STATE_REBUILD_SECONDS. main.py runs uvicorn
# against API_HOST:API_PORT. The dashboard (Session 8) consumes /ws + /api/state.
# Session 9: both are env-overridable so the EC2 systemd unit (deploy/atlas.service)
# can bind 0.0.0.0 without touching code. Local default stays loopback-only.
API_HOST = os.getenv("ATLAS_API_HOST", "127.0.0.1")
API_PORT = int(os.getenv("ATLAS_API_PORT", "8000"))
STATE_REBUILD_SECONDS = 30          # rebuild loop cadence — the single-writer heartbeat.
                                    # COUPLING (T10): the dashboard's STALE_THRESHOLD_S
                                    # (dashboard/src/config.js) is derived as ~2× this +
                                    # margin — re-derive it there if you change this.
SERVED_STATE_MAX_AGE_SECONDS = STATE_REBUILD_SECONDS * 3   # 90s. Audit C1: a wedged
                                    # rebuild loop keeps serving the last-good state
                                    # forever. Older than this (≈3 missed heartbeats) →
                                    # GET /api/state returns 503 + `stale_state:true` and
                                    # /api/health reads `degraded`, so stale state is
                                    # never presented as live. 3× (not 2×) gives margin
                                    # over a single slow cycle so it doesn't flap.
STARTUP_READY_TIMEOUT = 20          # max seconds to wait for the price collector to seed
                                    # + go live before building the first state anyway
NEWS_FEED_WINDOW_MINUTES = 180      # how far back dispatched breaking alerts surface on
                                    # the dashboard "ACTIVE ALERTS" feed (rebuild merge)
# Dashboard dev servers run on a different port (Vite 5173 / CRA 3000) — CORS must
# allow them so the browser can reach the API + WebSocket (CLAUDE.md §6, Session 8).
CORS_ORIGINS = [
    "http://localhost:5173", "http://127.0.0.1:5173",
    "http://localhost:3000", "http://127.0.0.1:3000",
]

# ── Event tier keyword families (CLAUDE.md §8) ───────────────────────────────
# Lowercased keywords matched against event / headline text. calendar.py matches
# them as substrings (scheduled-event titles); scorer.py matches them on WORD
# BOUNDARIES (free-text breaking headlines). "rate cut" / "rate hike" are the
# breaking-news Fed-action triggers — harmless to the calendar (no scheduled
# title contains them; those resolve via "fomc" / "rate decision").
TIER_1_KEYWORDS = [
    "fomc", "cpi", "nfp", "non-farm", "nonfarm", "pce", "gdp advance",
    # "federal funds rate" is the exact Forex Factory rate-decision title; the bare
    # "fed funds rate" keyword never matched it (substring mismatch), so the FOMC rate
    # print silently fell to Tier 2. Additive — both phrasings now classify Tier 1
    # (aligns with calendar's _RATE_KW / _TYPE_CODE_MAP, which key on "federal funds").
    "rate decision", "interest rate decision", "fed funds rate", "federal funds rate",
    "rate cut", "rate hike",
    "etf approval", "etf denial", "war", "attack", "invasion", "hack", "exploit",
    # Real-world BREAKING-HEADLINE inflections. scorer.match_tier_keywords matches on
    # word boundaries, so the singular/noun forms above miss the plural/past/verb
    # phrasings a live RSS headline actually uses ("Fed cuts rates", "ETF approved",
    # "exchange hacked", "missile attacks"). Without these, real Tier-1 catalysts
    # scored 1 and never alerted. Safe for calendar.classify_tier — scheduled econ
    # titles never contain these forms.
    "rate cuts", "rate hikes", "cut rates", "cuts rates", "hike rates", "hikes rates",
    "raises rates", "lowers rates",
    "etf approved", "approves etf", "etf denied", "etf rejected",
    "hacked", "hacks", "exploits", "exploited",
    "attacks", "invades", "missile", "airstrike",
    # GAP-1: the plural "airstrikes" ("launches airstrikes on…") missed the singular.
    "airstrikes",
    # GAP-2: a spot-ETF decision headline where the verb and "ETF" aren't adjacent
    # ("SEC approves spot Bitcoin ETF") matched none of the "approves etf" phrases.
    # The spot-ETF noun IS the Tier-1 catalyst; the verb sets direction (scorer.py).
    "spot bitcoin etf", "spot etf",
]
TIER_2_KEYWORDS = [
    "ppi", "adp", "dot plot", "treasury auction", "tariff", "tariffs",
    "election", "powell", "fed speak", "fomc minutes",
]
TIER_3_KEYWORDS = [
    "pmi", "jolts", "consumer confidence", "consumer sentiment",
    "retail sales", "jobless claims", "housing starts", "durable goods",
]

# ── Secrets (loaded from environment — see .env.example) ─────────────────────
# Secrets NOT in this set are treated as required, and get_secret() warns when
# they are missing. FRED is optional enrichment only (CLAUDE.md §6).
_OPTIONAL_SECRETS = {"FRED_API_KEY"}


def get_secret(name: str) -> str | None:
    """Read a secret from the environment.

    Warns via logging (never print — CLAUDE.md §11) when a *required* secret is
    missing, then returns None so callers can degrade gracefully.
    """
    value = os.getenv(name)
    if not value and name not in _OPTIONAL_SECRETS:
        logger.warning("Required secret %s is not set — check your .env file.", name)
    return value


TELEGRAM_BOT_TOKEN = get_secret("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = get_secret("TELEGRAM_CHAT_ID")
DISCORD_WEBHOOK_URL = get_secret("DISCORD_WEBHOOK_URL")
FRED_API_KEY = get_secret("FRED_API_KEY")   # optional enrichment (CLAUDE.md §6)
