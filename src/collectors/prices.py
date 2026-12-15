"""ATLAS Module 2 (Session 2) — Binance price collector for BTCUSDT + PAXGUSDT.

Maintains rolling, per-asset market state matching the §5 "btc"/"xau" shape and
survives disconnects without ever presenting frozen data as if it were live.

PAXGUSDT is the XAUUSD proxy (CLAUDE.md §2 — we do NOT use MT5). All "XAU"/"gold"
state in ATLAS resolves to PAXGUSDT data sourced here.

Two layers, mirroring Session 1's purity discipline:

  LAYER A — pure, synchronous, network-free computation functions. Fully unit
            tested in tests/test_prices.py. No I/O, no clock, no globals.

  LAYER B — the async ``PriceCollector``: owns the REST seed + the single combined
            WebSocket connection for both symbols, routes messages, and calls the
            Layer-A functions. Resilient: exponential backoff + RE-SEED on every
            reconnect (so a stream gap never leaves a stale/corrupt rolling window),
            and a per-asset staleness guard driven by last_message_time.

THE CRITICAL CVD RULE (CLAUDE.md §2): Binance "m" IS is_buyer_maker; is_buyer_maker=
True means the SELLER was the aggressor → NEGATIVE contribution. Encoded canonically
in compute_cvd_delta (the per-trade reference). The LIVE CVD, however, is DERIVED from
the klines' taker-buy volume (compute_kline_cvd, Option C) — same sign convention, but
gap-proof across a WS reconnect (the re-seed reconstructs it) and session-anchored by
window filtering. Never invert the rule.

Run the live demo with:  python -m src.collectors.prices
"""
from __future__ import annotations

import asyncio
import json
import logging
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, tzinfo
from typing import Deque
from urllib.parse import urlsplit

import pytz

from config.settings import (
    ATR_PERIOD,
    BINANCE_REST_KLINES_URLS,
    BINANCE_REST_TIMEOUT,
    BINANCE_WS_BASE,
    BTC_SYMBOL,
    CVD_SESSION_ANCHOR,
    DHAKA_TZ,
    HTF_INTERVAL,
    HTF_KLINE_LIMIT,
    HTF_REFRESH_SECONDS,
    KLINE_INTERVAL,
    KLINE_SEED_LIMIT,
    KLINE_SEED_LIMIT_BY_SYMBOL,
    SEED_REPAIR_INTERVAL,
    SPARK_POINTS,
    SPREAD_STALE_SECONDS,
    SPREAD_SYMBOLS,
    STALE_SECONDS,
    WS_STALE_SECONDS,
    WS_BACKOFF_BASE,
    WS_BACKOFF_MAX,
    XAU_SYMBOL,
)
# Pure, network-free Session-1 clock primitive — used only to detect the Dhaka
# window boundary at which CVD session-anchors. session.py imports nothing from
# collectors, so this is a one-directional dependency (no import cycle).
from src.engine.session import current_window_open
from src.engine.structure import build_structure, order_flow

logger = logging.getLogger(__name__)

# A "kline" inside this module is a normalised dict with float OHLCV, the candle's
# open_time (ms), its taker-buy base volume (→ CVD, Option C), and whether it has
# closed. Both the REST seed rows and the WS kline payloads coerce to this shape.
Kline = dict

# Candles 1h ago = 12 * 5m. change_1h compares against the close this many bars back.
_BARS_PER_HOUR = 12
# Candles 24h ago = 288 * 5m. change_24h compares against the OPEN this many bars back.
# A FIXED offset (not klines[0]) so gold's longer 48h deque (576 bars, T6) reports a
# true 24h change like BTC's 288-bar deque, instead of a 48h change under a 24h label.
_BARS_PER_DAY = 288


# ═════════════════════════════════════════════════════════════════════════════
# LAYER A — pure functions (no network, no clock; tested hard in test_prices.py)
# ═════════════════════════════════════════════════════════════════════════════
def compute_cvd_delta(quantity: float, is_buyer_maker: bool) -> float:
    """Signed CVD contribution of a single trade (CLAUDE.md §2 — THE rule).

    Binance's aggTrade ``m`` flag IS ``is_buyer_maker``:
      • is_buyer_maker=True  → the buyer was the passive maker, so the SELLER was
        the aggressor → selling pressure → NEGATIVE delta (-quantity).
      • is_buyer_maker=False → the buyer was the aggressor → buying pressure →
        POSITIVE delta (+quantity).

    Never invert this. The running sum of these deltas is Cumulative Volume Delta.
    """
    return -quantity if is_buyer_maker else quantity


def compute_kline_cvd(klines: list[Kline]) -> float:
    """CVD over the given candles, derived from Binance taker-buy volume (gap-proof).

    Per candle the aggressive-BUY volume is Binance's taker-buy base volume and the
    aggressive-SELL volume is ``volume - taker_buy_base``, so the signed contribution
    is ``2*taker_buy_base - volume`` — the SAME §2 convention as ``compute_cvd_delta``
    (a buyer-is-taker fill is the +delta side). Summed over the candles, this is CVD.

    Because klines are REST-seedable, this reconstructs CVD from history on every
    reconnect — no dependence on the gap-prone aggTrade stream (this is what makes it
    gap-proof). A candle missing ``taker_buy_base`` (malformed) contributes 0.
    """
    total = 0.0
    for k in klines:
        taker_buy = k.get("taker_buy_base")
        volume = k.get("volume")
        if taker_buy is None or volume is None:
            continue  # malformed candle → contributes 0
        total += 2.0 * taker_buy - volume
    return total


def compute_atr(klines: list[Kline], period: int) -> float:
    """Average True Range over the last ``period`` candles (simple mean of TRs).

    True Range for candle i = max(high-low, |high-prev_close|, |low-prev_close|).
    The first candle has no predecessor, so TRs are computed for candles 1..n-1
    and the last ``period`` of them are averaged. With fewer than ``period`` TRs
    available, every available TR is averaged (graceful early-startup behaviour).

    This is the classic simple-average ATR (not Wilder's smoothing) — easy to hand
    verify and sufficient for the percentile ranking the brain consumes. Returns
    0.0 when fewer than two candles exist (no TR can be formed).
    """
    if period <= 0:
        raise ValueError("period must be a positive integer")
    if len(klines) < 2:
        return 0.0
    true_ranges: list[float] = []
    for i in range(1, len(klines)):
        high = klines[i]["high"]
        low = klines[i]["low"]
        prev_close = klines[i - 1]["close"]
        true_ranges.append(
            max(high - low, abs(high - prev_close), abs(low - prev_close))
        )
    window = true_ranges[-period:]
    return sum(window) / len(window)


def compute_atr_percentile(current_atr: float, atr_series: list[float]) -> float:
    """Percentile rank (0–100) of ``current_atr`` within a trailing ATR series.

    Uses the "mean" rank convention: values strictly below count fully, ties count
    half. So a value above the whole series → 100, below the whole series → 0, and
    the median → ~50. Returns 0.0 for an empty series (no distribution yet → treat
    as calm so it never spuriously triggers a volatility downgrade upstream).
    """
    n = len(atr_series)
    if n == 0:
        return 0.0
    below = sum(1 for v in atr_series if v < current_atr)
    equal = sum(1 for v in atr_series if v == current_atr)
    return (below + 0.5 * equal) / n * 100.0


def compute_vwap(klines: list[Kline]) -> float:
    """Volume-weighted average price over the held window.

    Per-candle typical price (high+low+close)/3 weighted by that candle's volume.
    Because the collector holds a rolling ~24h window (KLINE_SEED_LIMIT 5m bars),
    this is effectively a rolling 24h-anchored VWAP. A true session-anchored VWAP
    (reset at the Dhaka session open) is a later refinement. Returns 0.0 when there
    is no volume / no candles (divide-by-zero guard).
    """
    if not klines:
        return 0.0
    weighted_sum = 0.0
    total_volume = 0.0
    for k in klines:
        typical = (k["high"] + k["low"] + k["close"]) / 3.0
        weighted_sum += typical * k["volume"]
        total_volume += k["volume"]
    if total_volume == 0:
        return 0.0
    return weighted_sum / total_volume


def compute_spread_bps(bid: float | None, ask: float | None) -> float | None:
    """Bid/ask spread in basis points of the mid: ``(ask − bid) / mid × 10 000``.

    Returns None for a missing, non-positive or crossed (ask < bid) quote — an
    unusable book is UNKNOWN, never a fabricated "tight" spread (invariant #5).
    """
    if bid is None or ask is None or bid <= 0 or ask <= 0 or ask < bid:
        return None
    mid = (bid + ask) / 2.0
    return (ask - bid) / mid * 10_000.0


def compute_change_pct(current: float, reference: float) -> float:
    """Percent change from ``reference`` to ``current``: (cur-ref)/ref*100.

    Guards divide-by-zero (reference == 0 → 0.0) for graceful degradation.
    """
    if reference == 0:
        return 0.0
    return (current - reference) / reference * 100.0


def build_sparkline(klines: list[Kline], n: int) -> list[float]:
    """Last ``n`` closes, oldest→newest, for the dashboard mini-chart.

    Returns up to ``n`` points; if fewer than ``n`` candles are held it returns all
    of them (still oldest→newest). Klines are stored chronologically, so order is
    preserved without sorting.
    """
    return [k["close"] for k in klines[-n:]]


def retry_delay(attempt: int, base: float, cap: float) -> float:
    """Exponential backoff for reconnects: min(cap, base * 2**attempt).

    attempt 0 → base; doubles each attempt; clamps at ``cap``. Pure, hence testable
    without touching the socket.
    """
    return min(cap, base * (2 ** attempt))


def _seed_limit(symbol: str) -> int:
    """Per-symbol kline window size (absent symbol → KLINE_SEED_LIMIT).

    Drives BOTH the REST seed ``limit`` and the rolling deque ``maxlen``, so gold
    (PAXG) can hold a longer, less-noisy window than BTC (T6). Pure.
    """
    return KLINE_SEED_LIMIT_BY_SYMBOL.get(symbol, KLINE_SEED_LIMIT)


def _rest_host_label(url: str) -> str:
    """Netloc of a REST URL for readable log lines (e.g. 'data-api.binance.vision').

    Falls back to the whole URL if it has no parseable netloc. Pure.
    """
    return urlsplit(url).netloc or url


# ── Pure helper: rolling ATR distribution used for the percentile ────────────
def _rolling_atr_series(klines: list[Kline], period: int) -> list[float]:
    """ATR sampled over each trailing (period+1)-candle window across history.

    Produces one ATR value per window position so compute_atr_percentile has a
    real distribution to rank the current ATR against. Pure; no I/O.
    """
    series: list[float] = []
    # Each window needs period+1 candles (period TRs). Slide it across the history.
    for end in range(period, len(klines)):
        window = klines[end - period : end + 1]
        series.append(compute_atr(window, period))
    return series


# ═════════════════════════════════════════════════════════════════════════════
# LAYER B — async PriceCollector (owns the connection; calls the pure funcs)
# ═════════════════════════════════════════════════════════════════════════════
def _dhaka_tz() -> tzinfo:
    """Return the Asia/Dhaka tzinfo (pytz is bundled — Windows-safe)."""
    return pytz.timezone(DHAKA_TZ)


def _now_dhaka() -> datetime:
    """Current Dhaka-aware time (CLAUDE.md §2 — always tz-aware)."""
    return datetime.now(_dhaka_tz())


def _parse_rest_kline(row: list) -> Kline:
    """Normalise one Binance REST /api/v3/klines row into our Kline shape.

    Row layout: [open_time, open, high, low, close, volume, close_time, ...].
    REST rows are always finalised candles → closed=True.
    """
    return {
        "open_time": int(row[0]),
        "open": float(row[1]),
        "high": float(row[2]),
        "low": float(row[3]),
        "close": float(row[4]),
        "volume": float(row[5]),
        "taker_buy_base": float(row[9]),   # aggressive-buy base volume → CVD (Option C)
        "closed": True,
    }


def _parse_ws_kline(k: dict) -> Kline:
    """Normalise a Binance WS kline payload (the inner ``k`` object) into a Kline."""
    return {
        "open_time": int(k["t"]),
        "open": float(k["o"]),
        "high": float(k["h"]),
        "low": float(k["l"]),
        "close": float(k["c"]),
        "volume": float(k["v"]),
        "taker_buy_base": float(k["V"]),   # aggressive-buy base volume → CVD (Option C)
        "closed": bool(k["x"]),
    }


def _upsert_kline(klines: Deque[Kline], kline: Kline) -> None:
    """Insert or replace the latest candle by open_time.

    Binance streams many updates for the in-progress candle (x=false) and a final
    update on close (x=true), all sharing one open_time. We keep exactly one entry
    per candle: replace the tail if open_time matches, else append. The deque's
    maxlen drops the oldest candle automatically (the rolling-window invariant).
    """
    if klines and klines[-1]["open_time"] == kline["open_time"]:
        klines[-1] = kline
    else:
        klines.append(kline)


@dataclass
class AssetState:
    """Rolling per-asset state. ``klines`` is a bounded deque (~24h of 5m bars)."""

    symbol: str
    klines: Deque[Kline] = field(default_factory=lambda: deque(maxlen=KLINE_SEED_LIMIT))
    last_price: float | None = None
    # NOTE: CVD is NOT stored — it is derived on demand in snapshot() from the klines'
    # taker-buy volume (compute_kline_cvd, Option C), so it is gap-proof across a WS
    # reconnect (the re-seed reconstructs it) and session-anchored by window filtering.
    # Set on ANY message for this symbol (trade OR kline) and on a successful seed.
    # Drives the staleness guard so quiet PAXG periods aren't falsely flagged: kline
    # messages keep proving liveness even when no trade prints.
    last_message_time: datetime | None = None
    # Audit A3: bumped ONLY by streamed WS frames (never a REST seed), so a dead
    # tick-stream surfaces even while re-seeds keep last_message_time fresh. None until
    # the first live frame — a fresh-seeded-but-not-yet-streaming symbol is NOT flagged
    # (that's the honest startup state); it only trips once the tape was alive then went
    # silent > WS_STALE_SECONDS.
    last_ws_message_time: datetime | None = None
    # Invariant #5: best bid/ask from <sym>@bookTicker (SPREAD_SYMBOLS only) + when it
    # last updated, so a frozen quote is never reported as a current spread.
    best_bid: float | None = None
    best_ask: float | None = None
    book_time: datetime | None = None
    # Accuracy #3: 1h candles (REST, refreshed every HTF_REFRESH_SECONDS) for the 1h/4h
    # trend + previous-day levels. Empty until the first fetch → htf None (honest).
    htf_klines: list = field(default_factory=list)


class PriceCollector:
    """Async collector for Binance BTCUSDT + PAXGUSDT over one combined stream.

    Lifecycle:
        collector = PriceCollector()
        asyncio.create_task(collector.run())   # seeds, then maintains forever
        snap = collector.snapshot(BTC_SYMBOL)   # sync, readable at any time
        collector.stop()                        # request graceful shutdown

    ``run`` seeds both symbols via REST (so 24h change and the ATR distribution are
    available immediately), opens the combined WebSocket, and reconnects with
    exponential backoff on any failure — RE-SEEDING before each resume.
    """

    def __init__(self, symbols: list[str] | None = None) -> None:
        self._symbols: list[str] = symbols or [BTC_SYMBOL, XAU_SYMBOL]
        # Per-symbol rolling window: gold holds a longer deque than BTC (T6).
        self._assets: dict[str, AssetState] = {
            sym: AssetState(symbol=sym, klines=deque(maxlen=_seed_limit(sym)))
            for sym in self._symbols
        }
        self._attempt = 0       # current backoff attempt; reset on a sustained read
        self._stop = False      # set by stop() to break the reconnect loop

    # ── Public control ───────────────────────────────────────────────────────
    @property
    def symbols(self) -> list[str]:
        return list(self._symbols)

    def closes(self, symbol: str) -> list[tuple[int, float]]:
        """[(open_time ms, close)] of the held 5m candles (read-only copy; accuracy #8)."""
        state = self._assets.get(symbol)
        if state is None:
            return []
        return [(int(k["open_time"]), float(k["close"])) for k in list(state.klines)]

    def stop(self) -> None:
        """Request a graceful stop of the run loop (checked between reconnects)."""
        self._stop = True

    async def run(self) -> None:
        """Seed + maintain the connection forever (until stop()).

        Each iteration: (re)seed via REST, then consume the stream until it drops.
        On drop, back off (retry_delay) and loop — the re-seed at the top of the
        next iteration repairs any gap the outage left in the rolling windows.

        Alongside this, a background ``_seed_repair_loop`` self-heals a symbol whose
        INITIAL seed failed while the WS stayed up (the reconnect re-seed only fires
        on a drop, so without it that symbol would stay cold until one happened).
        """
        repair = asyncio.create_task(self._seed_repair_loop())
        htf = asyncio.create_task(self._htf_refresh_loop())
        try:
            while not self._stop:
                try:
                    await self._seed_all()
                    await self._consume()
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001 — resilience: never die on errors
                    # %r so empty-str network exceptions still name their type (see _seed_all).
                    logger.warning(
                        "Price stream error (attempt %d): %r", self._attempt, exc
                    )
                if self._stop:
                    break
                delay = retry_delay(self._attempt, WS_BACKOFF_BASE, WS_BACKOFF_MAX)
                self._attempt += 1
                logger.warning("Reconnecting to Binance in %.1fs (re-seed first)…", delay)
                await asyncio.sleep(delay)
        finally:
            repair.cancel()
            htf.cancel()
            await asyncio.gather(repair, htf, return_exceptions=True)

    async def _seed_repair_loop(self) -> None:
        """Background self-heal for a symbol left COLD by a failed initial REST seed.

        The reconnect re-seed at the top of ``run`` only fires when the WS DROPS. If
        the socket connects but a symbol's REST seed failed, that symbol's rolling
        window stays under-seeded — atr_pct / vwap / change_24h degrade to 0 and the
        snapshot reads stale — potentially for hours, until a disconnect happens to
        trigger a re-seed. This loop closes that gap (CLAUDE.md §11): every
        SEED_REPAIR_INTERVAL it re-seeds any symbol still holding too few candles to
        even form an ATR (< ATR_PERIOD + 1). Once a host responds and a full window
        lands (hundreds of candles), the check passes and the loop goes quiet — it
        never touches a healthily-seeded symbol's live window.
        """
        import httpx

        min_klines = ATR_PERIOD + 1
        while not self._stop:
            await asyncio.sleep(SEED_REPAIR_INTERVAL)
            if self._stop:
                break
            cold = [s for s, st in self._assets.items() if len(st.klines) < min_klines]
            if not cold:
                continue
            logger.info("Seed-repair: re-seeding under-seeded symbol(s): %s", ", ".join(cold))
            try:
                async with httpx.AsyncClient(timeout=BINANCE_REST_TIMEOUT) as client:
                    for symbol in cold:
                        try:
                            await self._seed_symbol(client, symbol, self._assets[symbol])
                        except Exception as exc:  # noqa: BLE001 — still cold; retry next tick
                            logger.warning(
                                "Seed-repair failed for %s (all hosts): %r", symbol, exc
                            )
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 — the repair loop must never die
                logger.warning("Seed-repair cycle error: %r", exc)

    # ── Higher-timeframe series (accuracy #3) ────────────────────────────────
    async def _fetch_htf(self, client, symbol: str, state: AssetState) -> bool:
        """Fetch the 1h series for one symbol (walks the REST hosts). True on success.

        Never raises: a failure leaves the previous series in place (structure keeps
        working off slightly older 1h bars) or empty (htf None).
        """
        params = {"symbol": symbol, "interval": HTF_INTERVAL, "limit": HTF_KLINE_LIMIT}
        for url in BINANCE_REST_KLINES_URLS:
            try:
                resp = await client.get(url, params=params)
                resp.raise_for_status()
                rows = resp.json()
                state.htf_klines = [_parse_rest_kline(r) for r in rows]
                return True
            except Exception as exc:  # noqa: BLE001 — next host
                logger.debug("HTF host %s failed for %s: %r", _rest_host_label(url), symbol, exc)
        logger.warning("HTF (1h) fetch failed for %s on all hosts", symbol)
        return False

    async def _refresh_htf_all(self) -> None:
        import httpx

        try:
            async with httpx.AsyncClient(timeout=BINANCE_REST_TIMEOUT) as client:
                for symbol, state in self._assets.items():
                    await self._fetch_htf(client, symbol, state)
        except Exception as exc:  # noqa: BLE001 — structure is enrichment, never fatal
            logger.warning("HTF refresh cycle error: %r", exc)

    async def _htf_refresh_loop(self) -> None:
        """Fetch the 1h series now, then every HTF_REFRESH_SECONDS (never dies)."""
        while not self._stop:
            await self._refresh_htf_all()
            await asyncio.sleep(HTF_REFRESH_SECONDS)

    # ── Seeding (REST) ───────────────────────────────────────────────────────
    async def _seed_all(self) -> None:
        """Seed every symbol's kline history via REST before opening the socket.

        One symbol failing only degrades that symbol (its staleness guard will flag
        it) — the other still seeds (CLAUDE.md §11 graceful degradation). httpx is
        imported lazily so the pure layer carries no network dependency.
        """
        import httpx

        async with httpx.AsyncClient(timeout=BINANCE_REST_TIMEOUT) as client:
            for symbol, state in self._assets.items():
                try:
                    await self._seed_symbol(client, symbol, state)
                except Exception as exc:  # noqa: BLE001
                    # %r so an empty-str network exception (httpx timeouts stringify to
                    # "") still names its type in the log — otherwise this line is blank.
                    logger.warning("Seed failed for %s (all hosts): %r", symbol, exc)

    async def _seed_symbol(self, client, symbol: str, state: AssetState) -> None:
        """Seed one symbol's kline window, trying each REST host until one responds.

        api.binance.com is geo-/network-restricted in some regions while the public
        data-api.binance.vision mirror is not — so we walk BINANCE_REST_KLINES_URLS
        in order and seed from the first host that returns klines. If every host
        fails, the last exception is raised to the caller (which logs + degrades that
        one symbol — graceful degradation, CLAUDE.md §11).
        """
        limit = _seed_limit(symbol)  # per-symbol window (gold = longer) — T6
        params = {
            "symbol": symbol,
            "interval": KLINE_INTERVAL,
            "limit": limit,
        }
        last_exc: Exception | None = None
        for url in BINANCE_REST_KLINES_URLS:
            try:
                resp = await client.get(url, params=params)
                resp.raise_for_status()
                rows = resp.json()
            except Exception as exc:  # noqa: BLE001 — try the next host before giving up
                last_exc = exc
                logger.debug("Seed host %s failed for %s: %r",
                             _rest_host_label(url), symbol, exc)
                continue
            state.klines = deque(
                (_parse_rest_kline(r) for r in rows), maxlen=limit
            )
            if state.klines:
                # Seed last_price from the most recent close until a live trade arrives.
                state.last_price = state.klines[-1]["close"]
                # A successful seed is fresh data → proves liveness for the staleness guard.
                state.last_message_time = _now_dhaka()
            logger.info("Seeded %s with %d klines via %s",
                        symbol, len(state.klines), _rest_host_label(url))
            return
        # Every host failed — surface the last error so the caller logs + degrades.
        raise last_exc if last_exc is not None else RuntimeError(
            "no REST kline hosts configured"
        )

    # ── Streaming (WebSocket) ────────────────────────────────────────────────
    def _stream_url(self) -> str:
        """Build the combined-stream URL: <sym>@aggTrade/<sym>@kline_5m for each."""
        parts: list[str] = []
        for sym in self._symbols:
            low = sym.lower()
            parts.append(f"{low}@aggTrade")
            parts.append(f"{low}@kline_{KLINE_INTERVAL}")
            if sym in SPREAD_SYMBOLS:
                parts.append(f"{low}@bookTicker")   # invariant #5: gold spread
        return f"{BINANCE_WS_BASE}?streams={'/'.join(parts)}"

    async def _consume(self) -> None:
        """Open the combined stream and process messages until it closes/errors.

        Resets the backoff attempt to 0 after the first message of a fresh
        connection (a sustained read proves the link is healthy). websockets is
        imported lazily to keep the pure layer dependency-free.
        """
        import websockets

        url = self._stream_url()
        async with websockets.connect(url, ping_interval=20, ping_timeout=20) as ws:
            logger.info("Connected to Binance combined stream: %s", ", ".join(self._symbols))
            first = True
            async for raw in ws:
                self._handle_message(raw)
                if first:
                    self._attempt = 0  # sustained read → healthy → reset backoff
                    first = False
                if self._stop:
                    break

    def _handle_message(self, raw: str) -> None:
        """Route one combined-stream frame to the trade/kline handler.

        Graceful degradation (CLAUDE.md §11): a single malformed message for one
        symbol is logged and dropped — it must never kill the consume loop.
        """
        try:
            msg = json.loads(raw)
            stream = msg.get("stream", "")
            data = msg.get("data", {})
            sym_part, sep, kind = stream.partition("@")
            if not sep:
                return  # not a combined-stream frame we recognise
            state = self._assets.get(sym_part.upper())
            if state is None:
                return  # a symbol we don't track
            now = _now_dhaka()
            if kind == "aggTrade":
                self._on_trade(state, data)
            elif kind.startswith("kline"):
                self._on_kline(state, data)
            elif kind == "bookTicker":
                self._on_book(state, data, now)
            else:
                return
            # ANY successfully handled message (trade OR kline) proves liveness.
            state.last_message_time = now
            state.last_ws_message_time = now   # A3: live-tape clock (WS frames only)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Dropped malformed price message: %s", exc)

    def _on_trade(self, state: AssetState, data: dict) -> None:
        """aggTrade → update the last traded price.

        CVD is NOT accumulated here — it is derived from the klines' taker-buy volume
        in snapshot() (compute_kline_cvd, Option C), which is gap-proof across a
        reconnect. This handler only keeps last_price fresh from the live tape.
        """
        state.last_price = float(data["p"])

    def _on_kline(self, state: AssetState, data: dict) -> None:
        """kline_5m update/close → upsert the rolling candle window.

        ATR/VWAP/sparkline are recomputed lazily in snapshot() from this window, so
        a read always reflects the latest candle without recomputing on every tick.
        """
        _upsert_kline(state.klines, _parse_ws_kline(data["k"]))

    def _on_book(self, state: AssetState, data: dict, now: datetime) -> None:
        """bookTicker → best bid/ask (``b`` / ``a``) for the spread (invariant #5)."""
        state.best_bid = float(data["b"])
        state.best_ask = float(data["a"])
        state.book_time = now

    def _spread_bps(self, state: AssetState, now: datetime) -> float | None:
        """Current spread in bps, or None when untracked / no quote / quote too old."""
        if state.book_time is None or (
            (now - state.book_time).total_seconds() > SPREAD_STALE_SECONDS
        ):
            return None
        return compute_spread_bps(state.best_bid, state.best_ask)

    # ── Snapshot (sync, readable any time) ───────────────────────────────────
    def snapshot(self, symbol: str) -> dict:
        """Return the §5 per-asset price dict for ``symbol`` (computed on demand).

        Shape (CLAUDE.md §5 core) plus two additive EXTENSIONS the brain/dashboard
        genuinely need — flagged below; §5 stays canonical:
            price, change_1h, change_24h, atr_pct, vwap, above_vwap, spark,
            cvd        ← EXTENSION: kline-derived CVD (gap-proof), for Session 3 bias
            is_stale   ← EXTENSION: staleness guard (never show frozen as live)
            last_update← Dhaka-aware ISO timestamp of the last message/seed
        """
        state = self._assets[symbol]  # KeyError on an untracked symbol is intentional
        klines = list(state.klines)
        now = _now_dhaka()
        time_stale = (
            state.last_message_time is None
            or (now - state.last_message_time).total_seconds() > STALE_SECONDS
        )
        # A3: the live tape went dark (WS was alive, now silent > WS_STALE_SECONDS) even
        # though re-seeds may keep last_message_time fresh. None → never streamed yet →
        # not flagged here (the honest startup state; time_stale still governs a cold feed).
        ws_stale = (
            state.last_ws_message_time is not None
            and (now - state.last_ws_message_time).total_seconds() > WS_STALE_SECONDS
        )
        # M3: too few candles to support a true 24h change / a real ATR percentile — a
        # thin/truncated REST seed must not read as a healthy feed that could reach
        # AGGRESSIVE (change_24h would be mislabelled against a <24h-old candle).
        thin_history = 0 < len(klines) < _BARS_PER_DAY
        is_stale = time_stale or ws_stale or thin_history
        last_update = (
            state.last_message_time.isoformat()
            if state.last_message_time is not None
            else now.isoformat()
        )

        if not klines:
            # No data yet (seed not done / failed) → degraded but well-formed snapshot.
            return {
                "price": state.last_price or 0.0,
                "change_1h": 0.0,
                "change_24h": 0.0,
                "atr_pct": 0.0,
                "vwap": 0.0,
                "above_vwap": False,
                "spark": [],
                "cvd": 0.0,   # no candles yet → no derivable CVD
                "spread_bps": self._spread_bps(state, now),
                "htf": None,
                "levels": None,
                "flow": None,
                "is_stale": True,
                "last_update": last_update,
            }

        current = state.last_price if state.last_price is not None else klines[-1]["close"]

        # change_1h: vs the close 12 candles (1h) ago; fall back to oldest if short.
        if len(klines) > _BARS_PER_HOUR:
            ref_1h = klines[-(_BARS_PER_HOUR + 1)]["close"]
        else:
            ref_1h = klines[0]["close"]
        change_1h = compute_change_pct(current, ref_1h)
        # change_24h: vs the OPEN of the bar ~24h ago (fixed 288-bar offset). Falls back
        # to the oldest held candle when fewer than a day of bars exist. The fixed offset
        # (not klines[0]) keeps gold's 48h deque from reporting a 48h move under "24h".
        if len(klines) > _BARS_PER_DAY:
            ref_24h = klines[-(_BARS_PER_DAY + 1)]["open"]
        else:
            ref_24h = klines[0]["open"]
        change_24h = compute_change_pct(current, ref_24h)

        atr = compute_atr(klines, ATR_PERIOD)
        atr_pct = compute_atr_percentile(atr, _rolling_atr_series(klines, ATR_PERIOD))
        vwap = compute_vwap(klines)

        # CVD (Option C): derived from the klines' taker-buy volume — gap-proof across a
        # reconnect. Session-anchored when CVD_SESSION_ANCHOR: sum only candles from the
        # current §7 window's open (open_time in UTC ms); else the whole held window.
        if CVD_SESSION_ANCHOR:
            window_open_ms = int(current_window_open(now).timestamp() * 1000)
            cvd_klines = [k for k in klines if k["open_time"] >= window_open_ms]
        else:
            cvd_klines = klines
        cvd = compute_kline_cvd(cvd_klines)

        # Accuracy #3: 1h/4h trend + key levels (pure; None-safe without 1h bars).
        structure = build_structure(
            list(state.htf_klines), klines, current, now, current_window_open(now)
        )

        return {
            "price": current,
            "change_1h": change_1h,
            "change_24h": change_24h,
            "atr_pct": atr_pct,
            "vwap": vwap,
            "above_vwap": current > vwap,
            "spark": build_sparkline(klines, SPARK_POINTS),
            "cvd": cvd,                  # EXTENSION (§5-additive): kline-derived, gap-proof
            "spread_bps": self._spread_bps(state, now),  # EXTENSION: None = unknown/untracked
            "htf": structure["htf"],        # EXTENSION (#3): 1h/4h trend or None
            "levels": structure["levels"],  # EXTENSION (#3): PDH/PDL, Asia range, session open
            "flow": order_flow(klines),     # EXTENSION (#5): flow magnitude + CVD divergence
            "is_stale": is_stale,        # EXTENSION (§5-additive)
            "last_update": last_update,  # Dhaka-aware ISO
        }


# ═════════════════════════════════════════════════════════════════════════════
# Manual live demo:  python -m src.collectors.prices
# ═════════════════════════════════════════════════════════════════════════════
async def _demo() -> None:  # pragma: no cover — live network demo, not unit-tested
    from datetime import timedelta

    collector = PriceCollector()
    task = asyncio.create_task(collector.run())

    def _print_snaps(header: str) -> None:
        print(f"\n=== {header} ===")
        for sym in collector.symbols:
            s = collector.snapshot(sym)
            print(
                f"{sym:9} price={s['price']:>12.4f}  "
                f"1h={s['change_1h']:+6.2f}%  24h={s['change_24h']:+6.2f}%  "
                f"atr_pct={s['atr_pct']:5.1f}  vwap={s['vwap']:>12.4f}  "
                f"above_vwap={str(s['above_vwap']):5}  cvd={s['cvd']:+10.3f}  "
                f"stale={s['is_stale']}  spark={[round(x, 2) for x in s['spark']]}"
            )

    try:
        # Give run() time to seed + connect, then snapshot both symbols a few times.
        await asyncio.sleep(8)
        for i in range(4):
            _print_snaps(f"snapshot #{i + 1} (live, ~{8 + i * 10}s)")
            await asyncio.sleep(10)

        # Staleness guard demo: push last_message_time well into the past → is_stale.
        print("\n--- forcing staleness (last_message_time → past) ---")
        for state in collector._assets.values():
            state.last_message_time = _now_dhaka() - timedelta(seconds=STALE_SECONDS * 2)
        _print_snaps("snapshot after forced staleness (expect stale=True)")
    finally:
        collector.stop()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


if __name__ == "__main__":  # pragma: no cover
    import sys

    # Dhaka reasons / box-drawing are UTF-8; make Windows consoles safe.
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s - %(message)s",
    )
    try:
        asyncio.run(_demo())
    except KeyboardInterrupt:
        pass
