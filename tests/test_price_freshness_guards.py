"""Audit fixes M3 (thin seed) + A3 (dead tick-stream) — the staleness guard hardened.

M3: a thin/truncated REST seed set last_message_time=now (is_stale=False) even with
only a handful of candles, so change_24h was computed against a <24h-old bar but
LABELLED 24h → a manufactured strong trend could reach AGGRESSIVE. Fix: a snapshot
with fewer than a full day of candles reads is_stale=True (blocks AGGRESSIVE via the
stale rung).

A3: last_message_time was bumped by BOTH WS frames AND REST re-seeds, so a dead
socket (re-seeding every backoff cycle) kept is_stale=False while the live tape was
dark. Fix: a SEPARATE last_ws_message_time bumped only by streamed frames — once the
tape was alive then went silent > WS_STALE_SECONDS, the snapshot reads stale.
"""
from datetime import timedelta

import pytest

from config import settings
from config.settings import WS_STALE_SECONDS
from src.collectors import prices

_BTC = settings.BTC_SYMBOL


def _bar(i: int) -> dict:
    """One well-formed kline dict (the shape snapshot() reads)."""
    return {
        "open_time": i * 300_000, "open": 100.0 + i, "high": 101.0 + i,
        "low": 99.0 + i, "close": 100.0 + i, "volume": 10.0,
        "taker_buy_base": 5.0, "closed": True,
    }


def _collector_with(n_bars: int):
    from collections import deque

    c = prices.PriceCollector(symbols=[_BTC])
    st = c._assets[_BTC]
    st.klines = deque((_bar(i) for i in range(n_bars)), maxlen=max(n_bars, 288))
    st.last_price = 100.0 + n_bars
    return c, st


def _fresh():
    return prices._now_dhaka()


def _old(seconds: int):
    return prices._now_dhaka() - timedelta(seconds=seconds)


# ═════════════════════════════════════════════════════════════════════════════
# M3 — thin history reads stale even with a fresh message clock
# ═════════════════════════════════════════════════════════════════════════════
def test_thin_seed_is_stale_even_when_message_clock_fresh():
    c, st = _collector_with(30)                # < 288 → can't support a true 24h change
    st.last_message_time = _fresh()
    st.last_ws_message_time = _fresh()
    assert c.snapshot(_BTC)["is_stale"] is True


def test_full_history_with_fresh_clocks_is_not_stale():
    c, st = _collector_with(288)               # a full day of candles
    st.last_message_time = _fresh()
    st.last_ws_message_time = _fresh()
    assert c.snapshot(_BTC)["is_stale"] is False


# ═════════════════════════════════════════════════════════════════════════════
# A3 — a dead WS tape reads stale even while re-seeds keep the message clock fresh
# ═════════════════════════════════════════════════════════════════════════════
def test_dead_ws_tape_is_stale_despite_fresh_reseed():
    c, st = _collector_with(288)
    st.last_message_time = _fresh()                       # a re-seed just refreshed this…
    st.last_ws_message_time = _old(WS_STALE_SECONDS + 30)  # …but the tape went dark
    assert c.snapshot(_BTC)["is_stale"] is True


def test_never_streamed_yet_is_not_flagged_by_ws_guard():
    # Fresh full seed, WS has NEVER delivered a frame (startup) → NOT flagged by A3;
    # the honest startup state, governed only by the message clock.
    c, st = _collector_with(288)
    st.last_message_time = _fresh()
    st.last_ws_message_time = None
    assert c.snapshot(_BTC)["is_stale"] is False


def test_live_ws_tape_is_fresh():
    c, st = _collector_with(288)
    st.last_message_time = _fresh()
    st.last_ws_message_time = _fresh()
    assert c.snapshot(_BTC)["is_stale"] is False
