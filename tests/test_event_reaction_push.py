"""T4 follow-up — one-shot STRONG/SHOCK post-release push."""
import asyncio

from src.engine.surprise import compute_event_surprise
from src.outputs import telegram as tg


def _reaction(level="STRONG", eid="CPI_2027_01_13", dt="2027-01-13T19:30:00+06:00"):
    return {"name": "US CPI m/m", "time": "19:30", "level": level, "event_id": eid,
            "datetime_dhaka": dt, "divergence": True, "btc_dir": "bearish",
            "xau_dir": "bullish",
            "phrase": "US CPI m/m HOT +0.4pp beat → high conviction — BTC bearish / XAU bullish"}


def test_surprise_output_carries_identity():
    ev = {"event_id": "CPI_X", "name": "Core CPI m/m", "datetime_dhaka":
          "2027-01-13T19:30:00+06:00", "forecast": "0.3%", "actual": "0.8%"}
    r = compute_event_surprise(ev)
    assert r["event_id"] == "CPI_X" and r["datetime_dhaka"] == ev["datetime_dhaka"]


def test_only_strong_and_shock_push_once():
    sent = set()
    assert tg.should_push_event_reaction(_reaction("STRONG"), sent)
    assert tg.should_push_event_reaction(_reaction("SHOCK"), sent)
    assert not tg.should_push_event_reaction(_reaction("BEAT"), sent)
    sent.add(tg.reaction_key(_reaction()))
    assert not tg.should_push_event_reaction(_reaction(), sent)
    # Same event name next month is a DIFFERENT key → still pushes.
    assert tg.should_push_event_reaction(
        _reaction(eid="CPI_2027_02_11", dt="2027-02-11T19:30:00+06:00"), sent)


def test_format_flags_divergence_and_shock():
    text = tg.format_event_reaction_alert(_reaction("SHOCK"))
    assert "POST-RELEASE READ" in text and "SHOCK" in text
    assert "DIVERGENCE" in text and "3rd candle" in text


def test_check_and_send_pushes_new_and_dedups(monkeypatch):
    sends, logged = [], []

    async def fake_tg(text, *, label="x"):
        sends.append(text)
        return True

    async def fake_dc(content):
        return True

    monkeypatch.setattr(tg, "send_telegram_message", fake_tg)
    monkeypatch.setattr(tg, "send_discord_message", fake_dc)
    monkeypatch.setattr(tg, "record_alert", lambda r: logged.append(r))
    sent = set()
    rs = [_reaction("STRONG"), _reaction("BEAT", eid="NFP_1")]
    assert asyncio.run(tg.check_and_send_event_reactions(rs, sent)) == 1
    assert asyncio.run(tg.check_and_send_event_reactions(rs, sent)) == 0
    assert len(sends) == 1 and logged[0]["type"] == "EVENT_REACTION"


def test_check_and_send_never_raises(monkeypatch):
    async def boom(*a, **k):
        raise RuntimeError("x")

    monkeypatch.setattr(tg, "send_telegram_message", boom)
    assert asyncio.run(tg.check_and_send_event_reactions([_reaction()], set())) == 0
