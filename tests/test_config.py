"""Session 0 config tests — settings + events_2026 sanity checks (no network)."""
import re
from datetime import date, datetime, timedelta, timezone

from config import events_2026, settings

# Fixed Dhaka offset (+06:00) for building deterministic test datetimes.
DHAKA = timezone(timedelta(hours=6))

# Strict 24-hour HH:MM matcher.
HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")

REQUIRED_EVENT_KEYS = {
    "event_id", "name", "datetime_dhaka", "tier", "affects",
    "btc_dir_if_hot", "xau_dir_if_hot", "forecast", "previous",
}
VALID_DIRECTIONS = {"bearish", "bullish", "mixed"}


def _mins(hhmm: str) -> int:
    """Minutes since midnight for an HH:MM string."""
    hours, minutes = hhmm.split(":")
    return int(hours) * 60 + int(minutes)


# ── settings.py ──────────────────────────────────────────────────────────────
def test_settings_core_constants():
    assert settings.DHAKA_TZ == "Asia/Dhaka"
    assert settings.BTC_SYMBOL == "BTCUSDT"
    assert settings.XAU_SYMBOL == "PAXGUSDT"
    assert settings.STANDDOWN_MINUTES == 30
    assert settings.CAUTION_MINUTES == 90
    assert settings.SESSION_RED_MINUTES == 45
    assert settings.BIAS_STRONG == 60
    assert settings.ATR_SPIKE_PERCENTILE == 80
    assert settings.ALERT_SCORE_MIN == 4


def test_session_windows_parse_and_are_coherent():
    assert settings.SESSION_WINDOWS, "session windows must not be empty"
    for name, window in settings.SESSION_WINDOWS.items():
        start, end, quality = window
        assert HHMM.match(start), f"{name}: bad start time {start!r}"
        assert HHMM.match(end), f"{name}: bad end time {end!r}"
        assert quality in settings.SESSION_QUALITIES, f"{name}: bad quality {quality!r}"
        # Windows must be coherent: end strictly after start, except the single
        # documented midnight-wrap window (… -> 00:00, e.g. "NY Close").
        if end != "00:00":
            assert _mins(end) > _mins(start), f"{name}: end {end} not after start {start}"


def test_tier_keyword_lists_present_and_classified():
    assert settings.TIER_1_KEYWORDS
    assert settings.TIER_2_KEYWORDS
    assert settings.TIER_3_KEYWORDS
    tier1 = " ".join(settings.TIER_1_KEYWORDS)
    for kw in ("fomc", "cpi", "nfp", "pce"):
        assert kw in tier1, f"{kw} should be a Tier 1 keyword"
    assert "ppi" in " ".join(settings.TIER_2_KEYWORDS)


def test_get_secret_optional_is_quiet_when_missing(monkeypatch, caplog):
    monkeypatch.delenv("FRED_API_KEY", raising=False)
    with caplog.at_level("WARNING"):
        value = settings.get_secret("FRED_API_KEY")
    assert value is None
    assert "FRED_API_KEY" not in caplog.text  # optional → no warning


def test_get_secret_required_warns_when_missing(monkeypatch, caplog):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    with caplog.at_level("WARNING"):
        value = settings.get_secret("TELEGRAM_BOT_TOKEN")
    assert value is None
    assert "TELEGRAM_BOT_TOKEN" in caplog.text  # required → warns


# ── events_2026.py: data integrity ───────────────────────────────────────────
def test_events_load_with_all_required_keys():
    assert len(events_2026.EVENTS_2026) > 0
    seen_ids = set()
    for e in events_2026.EVENTS_2026:
        missing = REQUIRED_EVENT_KEYS - set(e.keys())
        assert not missing, f"{e.get('event_id')} missing keys: {missing}"
        assert e["tier"] in (1, 2, 3), f"{e['event_id']}: bad tier {e['tier']}"
        assert set(e["affects"]) == {"BTCUSDT", "PAXGUSDT"}
        assert e["btc_dir_if_hot"] in VALID_DIRECTIONS
        assert e["xau_dir_if_hot"] in VALID_DIRECTIONS
        assert e["event_id"] not in seen_ids, f"duplicate event_id {e['event_id']}"
        seen_ids.add(e["event_id"])


def test_all_event_datetimes_are_timezone_aware_dhaka():
    for e in events_2026.EVENTS_2026:
        dt = datetime.fromisoformat(e["datetime_dhaka"])
        assert dt.tzinfo is not None, f"{e['event_id']} is timezone-naive"
        assert dt.utcoffset() == timedelta(hours=6), f"{e['event_id']} is not +06:00"


# ── events_2026.py: get_next_tier1_event ─────────────────────────────────────
def test_get_next_tier1_event_returns_soonest_with_exact_minutes():
    fixed = datetime(2026, 7, 1, 12, 0, tzinfo=DHAKA)
    event, minutes = events_2026.get_next_tier1_event(fixed)
    assert event is not None
    assert event["tier"] == 1
    # The soonest Tier-1 after 2026-07-01 12:00 is NFP on 2026-07-02 18:30 (audit L1:
    # moved a day early — Fri 07-03 is the observed Independence Day holiday).
    assert event["event_id"] == "NFP_2026_07_02"
    expected = int((datetime.fromisoformat(event["datetime_dhaka"]) - fixed).total_seconds() // 60)
    assert minutes == expected == 1830  # 1 day + 6h30m


def test_get_next_tier1_event_naive_input_matches_aware():
    naive = datetime(2026, 7, 1, 12, 0)               # assumed Dhaka-local
    aware = datetime(2026, 7, 1, 12, 0, tzinfo=DHAKA)
    e_naive, m_naive = events_2026.get_next_tier1_event(naive)
    e_aware, m_aware = events_2026.get_next_tier1_event(aware)
    assert e_naive["event_id"] == e_aware["event_id"]
    assert m_naive == m_aware


def test_get_next_tier1_event_default_now_does_not_raise():
    event, minutes = events_2026.get_next_tier1_event()   # default now = Dhaka now
    # Either a valid future Tier-1 event or clean exhaustion — never an exception.
    assert (event is None and minutes is None) or (event["tier"] == 1 and minutes > 0)


def test_get_next_tier1_event_none_when_calendar_exhausted():
    far_future = datetime(2027, 1, 1, 0, 0, tzinfo=DHAKA)
    event, minutes = events_2026.get_next_tier1_event(far_future)
    assert event is None
    assert minutes is None


# ── events_2026.py: get_events_for_day ───────────────────────────────────────
def test_get_events_for_day_finds_scheduled_cpi():
    todays = events_2026.get_events_for_day(date(2026, 7, 14))
    assert isinstance(todays, list)
    assert any(e["event_id"].startswith("CPI") for e in todays)


def test_get_events_for_day_accepts_aware_utc_boundary():
    # 2026-07-13 19:00 UTC == 2026-07-14 01:00 +06:00 → Dhaka day is Jul 14 (CPI).
    aware_utc = datetime(2026, 7, 13, 19, 0, tzinfo=timezone.utc)
    todays = events_2026.get_events_for_day(aware_utc)
    assert any(e["event_id"] == "CPI_2026_07_14" for e in todays)


def test_get_events_for_day_accepts_naive_datetime():
    naive = datetime(2026, 7, 14, 9, 0)               # assumed Dhaka-local
    todays = events_2026.get_events_for_day(naive)
    assert any(e["event_id"].startswith("CPI") for e in todays)


def test_get_events_for_day_empty_on_quiet_day():
    # A Sunday with nothing scheduled.
    assert events_2026.get_events_for_day(date(2026, 7, 5)) == []
