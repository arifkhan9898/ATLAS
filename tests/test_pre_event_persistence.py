"""Audit LOW — pre-event dedup persistence (A6/LC5) + brief catch-up (A5).

A6: the Type-B dedup set was in-memory only, so a restart mid-warning-window re-sent
the warning. LC5: it also grew unbounded. Both fixed by a persisted {event_id:
event_dt} store that prunes past ids on load. A5: a host that boots after 06:00 with no
brief on record sends a catch-up brief.
"""
import asyncio
import json
from datetime import datetime, timedelta, timezone

import pytest

from src.outputs import telegram as tg

DHAKA = timezone(timedelta(hours=6))
NOW = datetime(2026, 6, 25, 18, 0, tzinfo=DHAKA)


def _write_store(monkeypatch, tmp_path, data: dict):
    p = tmp_path / "store.json"
    p.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(tg, "SENT_PRE_EVENTS_PATH", str(p))
    return p


# ═════════════════════════════════════════════════════════════════════════════
# A6/LC5 — load persists future ids, prunes past ids
# ═════════════════════════════════════════════════════════════════════════════
def test_load_keeps_future_prunes_past(monkeypatch, tmp_path):
    _write_store(monkeypatch, tmp_path, {
        "CPI_future": "2026-06-25T18:30:00+06:00",   # 30 min ahead → keep (A6)
        "FOMC_past": "2026-06-25T17:00:00+06:00",    # 1h ago → prune (LC5)
    })
    ids = tg.load_sent_pre_event_ids(NOW)
    assert ids == {"CPI_future"}


def test_load_missing_file_is_empty(monkeypatch, tmp_path):
    monkeypatch.setattr(tg, "SENT_PRE_EVENTS_PATH", str(tmp_path / "nope.json"))
    assert tg.load_sent_pre_event_ids(NOW) == set()


def test_persist_then_reload_survives(monkeypatch, tmp_path):
    monkeypatch.setattr(tg, "SENT_PRE_EVENTS_PATH", str(tmp_path / "s.json"))
    tg._persist_pre_event_sent("CPI_x", "2026-06-25T18:30:00+06:00")
    # A restart: a fresh load sees the warned id (no re-send).
    assert "CPI_x" in tg.load_sent_pre_event_ids(NOW)


def test_check_and_send_persists_the_warn(monkeypatch, tmp_path):
    monkeypatch.setattr(tg, "SENT_PRE_EVENTS_PATH", str(tmp_path / "s.json"))
    monkeypatch.setattr(tg, "_dhaka_now", lambda: NOW)
    monkeypatch.setattr(tg, "get_next_tier1_event",
                        lambda now: ({"name": "US CPI", "tier": 1, "event_id": "CPI_x",
                                      "datetime_dhaka": "2026-06-25T18:30:00+06:00"}, 30))

    async def _ok(*a, **k):
        return True
    monkeypatch.setattr(tg, "send_telegram_message", _ok)
    monkeypatch.setattr(tg, "send_discord_message", _ok)
    monkeypatch.setattr(tg, "record_alert", lambda rec: None)

    assert asyncio.run(tg.check_and_send_pre_event(set())) is True
    # The warn is now persisted → a restart won't re-send it.
    assert "CPI_x" in tg.load_sent_pre_event_ids(NOW)


# ═════════════════════════════════════════════════════════════════════════════
# A5 — brief catch-up
# ═════════════════════════════════════════════════════════════════════════════
def test_brief_delivered_today_reads_log(monkeypatch):
    today = datetime(2026, 6, 25, 6, 0, tzinfo=DHAKA)
    monkeypatch.setattr(tg, "read_alerts", lambda: [
        {"type": "MORNING_BRIEF", "delivered": True, "ts": "2026-06-25T06:00:03+06:00"},
    ])
    assert tg.brief_delivered_today(today) is True


def test_brief_not_delivered_when_only_failed(monkeypatch):
    today = datetime(2026, 6, 25, 8, 0, tzinfo=DHAKA)
    monkeypatch.setattr(tg, "read_alerts", lambda: [
        {"type": "MORNING_BRIEF", "delivered": False, "ts": "2026-06-25T06:00:03+06:00"},
    ])
    assert tg.brief_delivered_today(today) is False


def test_catchup_sends_when_past_0600_and_none_today(monkeypatch):
    monkeypatch.setattr(tg, "_dhaka_now", lambda: datetime(2026, 6, 25, 8, 0, tzinfo=DHAKA))
    monkeypatch.setattr(tg, "brief_delivered_today", lambda now: False)
    sent = {"n": 0}

    async def _gen(collector):
        sent["n"] += 1
        return True
    monkeypatch.setattr(tg, "generate_and_send_brief", _gen)

    assert asyncio.run(tg.maybe_send_catchup_brief(collector=object())) is True
    assert sent["n"] == 1


def test_catchup_skips_before_0600(monkeypatch):
    monkeypatch.setattr(tg, "_dhaka_now", lambda: datetime(2026, 6, 25, 5, 30, tzinfo=DHAKA))
    monkeypatch.setattr(tg, "brief_delivered_today", lambda now: False)

    async def _gen(collector):
        raise AssertionError("must not send before 06:00")
    monkeypatch.setattr(tg, "generate_and_send_brief", _gen)

    assert asyncio.run(tg.maybe_send_catchup_brief(collector=object())) is False


def test_catchup_skips_when_already_delivered(monkeypatch):
    monkeypatch.setattr(tg, "_dhaka_now", lambda: datetime(2026, 6, 25, 9, 0, tzinfo=DHAKA))
    monkeypatch.setattr(tg, "brief_delivered_today", lambda now: True)

    async def _gen(collector):
        raise AssertionError("must not double-send")
    monkeypatch.setattr(tg, "generate_and_send_brief", _gen)

    assert asyncio.run(tg.maybe_send_catchup_brief(collector=object())) is False
