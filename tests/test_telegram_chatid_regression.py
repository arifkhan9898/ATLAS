"""Audit-extension — regression guard for the TELEGRAM_CHAT_ID bug (invariant #8).

CLAUDE.md domain invariant #8 flags a Telegram chat id that is NOT a short integer:
because send_telegram_message never raises (§11), a malformed chat id makes every
alert silently no-op — an INVISIBLE failure that this guard converts into a LOUD,
tested one.

Covered here:
  • the SHAPE validator (is_valid_telegram_chat_id) accepts real chat ids and rejects
    the bug's fingerprint — an over-long / non-numeric value (e.g. a 75-char blob);
  • the strict startup assert fails FAST + LOUD on a bad id;
  • the loud startup check logs an ERROR banner (unmissable) yet stays non-fatal;
  • an END-TO-END send: with a VALID chat id and a stubbed transport, a message
    actually reaches the Bot API with the right chat_id (the "after the fix" case);
  • a live-config guard: the value the app actually uses (settings.get_secret, i.e.
    the dotenv-parsed .env — inline comments stripped) is a deliverable short integer.
"""
import asyncio
import logging

import pytest

from config import settings
from src.outputs import telegram as tg

# The bug's fingerprint from CLAUDE.md invariant #8: a 75-char value is not a chat id.
BUG_VALUE_75 = "x" * 75
BUG_VALUE_DIGITS_75 = "1" * 75          # even all-digits, 75 long is not a real id


# ═════════════════════════════════════════════════════════════════════════════
# is_valid_telegram_chat_id — accepts real ids, rejects the bug fingerprint
# ═════════════════════════════════════════════════════════════════════════════
@pytest.mark.parametrize("value", [
    "123456789",            # personal chat id (~9 digits)
    "1234567890",           # 10-digit id (the live .env value's shape)
    "-1001234567890",       # supergroup / channel id (-100 prefix)
    123456789,              # int form
    -1001234567890,         # negative int form
])
def test_valid_chat_ids_accepted(value):
    assert tg.is_valid_telegram_chat_id(value) is True


@pytest.mark.parametrize("value", [
    None,                   # unset
    "",                     # empty
    "   ",                  # whitespace only
    BUG_VALUE_75,           # the 75-char blob (invariant #8 fingerprint)
    BUG_VALUE_DIGITS_75,    # absurdly long even if numeric
    "abc123",               # alphanumeric (a bot-token-like value)
    "123.45",               # float-ish
    "@channelname",         # @username form (Bot API accepts it, but not our int guard)
    "https://t.me/x",       # a URL pasted by mistake
])
def test_invalid_chat_ids_rejected(value):
    assert tg.is_valid_telegram_chat_id(value) is False


def test_regression_75_char_value_is_rejected():
    # The exact failure the audit flagged: a 75-char chat id must NOT validate.
    assert len(BUG_VALUE_75) == 75
    assert tg.is_valid_telegram_chat_id(BUG_VALUE_75) is False


# ═════════════════════════════════════════════════════════════════════════════
# assert_valid_telegram_chat_id — fails FAST + LOUD on a bad id
# ═════════════════════════════════════════════════════════════════════════════
def test_assert_raises_on_bad_id():
    with pytest.raises(ValueError) as exc:
        tg.assert_valid_telegram_chat_id(BUG_VALUE_75)
    assert "TELEGRAM_CHAT_ID" in str(exc.value)


def test_assert_passes_on_good_id():
    # Must NOT raise.
    tg.assert_valid_telegram_chat_id("1234567890")


# ═════════════════════════════════════════════════════════════════════════════
# validate_telegram_config — (ok, reason) over token + chat id
# ═════════════════════════════════════════════════════════════════════════════
def test_config_ok_with_valid_pair():
    ok, reason = tg.validate_telegram_config(token="tok", chat_id="1234567890")
    assert ok is True


def test_config_missing_token():
    ok, reason = tg.validate_telegram_config(token=None, chat_id="1234567890")
    assert ok is False
    assert "TELEGRAM_BOT_TOKEN" in reason


def test_config_missing_chat_id():
    ok, reason = tg.validate_telegram_config(token="tok", chat_id=None)
    assert ok is False
    assert "TELEGRAM_CHAT_ID" in reason


def test_config_invalid_chat_id_explains_no_op():
    ok, reason = tg.validate_telegram_config(token="tok", chat_id=BUG_VALUE_75)
    assert ok is False
    assert "no-op" in reason.lower()   # the reason names the silent-failure symptom


# ═════════════════════════════════════════════════════════════════════════════
# check_telegram_config_loud — unmissable ERROR banner, non-fatal
# ═════════════════════════════════════════════════════════════════════════════
def test_loud_check_logs_error_and_returns_false_on_bad_config(monkeypatch, caplog):
    monkeypatch.setattr(tg, "get_secret",
                        lambda name: "tok" if name == "TELEGRAM_BOT_TOKEN" else BUG_VALUE_75)
    with caplog.at_level(logging.ERROR, logger="src.outputs.telegram"):
        ok = tg.check_telegram_config_loud()
    assert ok is False
    assert any(r.levelno == logging.ERROR for r in caplog.records)
    assert "MISCONFIGURED" in caplog.text


def test_loud_check_returns_true_and_no_error_on_good_config(monkeypatch, caplog):
    monkeypatch.setattr(tg, "get_secret",
                        lambda name: "tok" if name == "TELEGRAM_BOT_TOKEN" else "1234567890")
    with caplog.at_level(logging.ERROR, logger="src.outputs.telegram"):
        ok = tg.check_telegram_config_loud()
    assert ok is True
    assert not any(r.levelno == logging.ERROR for r in caplog.records)


# ═════════════════════════════════════════════════════════════════════════════
# END-TO-END — after the fix, a message actually reaches Telegram (mocked transport)
# ═════════════════════════════════════════════════════════════════════════════
class _CapturingClient:
    """httpx.AsyncClient stand-in capturing the POST and returning HTTP 200."""
    captured = None

    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, url, **kwargs):
        type(self).captured = {"url": url, "json": kwargs.get("json")}

        class _R:
            status_code = 200
            text = "ok"
        return _R()


def test_e2e_message_reaches_telegram_after_fix(monkeypatch):
    import httpx

    valid_chat_id = "1234567890"
    valid_token = "999:validtoken"
    monkeypatch.setattr(
        tg, "get_secret",
        lambda name: valid_token if name == "TELEGRAM_BOT_TOKEN" else valid_chat_id,
    )
    monkeypatch.setattr(httpx, "AsyncClient", _CapturingClient)

    ok = asyncio.run(tg.send_telegram_message("<b>hello</b>", label="regression e2e"))
    assert ok is True

    sent = _CapturingClient.captured
    assert sent is not None
    # the message was addressed to the VALID chat id and sent to the sendMessage endpoint
    assert sent["json"]["chat_id"] == valid_chat_id
    assert sent["url"].startswith(settings.TELEGRAM_API_BASE)
    assert valid_token in sent["url"] and sent["url"].endswith("/sendMessage")
    assert sent["json"]["text"] == "<b>hello</b>"


# ═════════════════════════════════════════════════════════════════════════════
# LIVE-CONFIG guard — the value the app actually uses must be deliverable
# ═════════════════════════════════════════════════════════════════════════════
def test_live_env_chat_id_is_deliverable():
    """The dotenv-PARSED chat id (settings.get_secret — what the app sends to) must
    be a valid short integer. This is the startup check as a standing regression:
    if .env ever regresses to a non-deliverable value, this fails loudly in CI.

    NOTE: CLAUDE.md invariant #8's "75 characters" measured the RAW .env line, which
    carries an inline `# comment`; python-dotenv strips it, so the value actually used
    is a valid 10-digit id. This guard asserts the *effective* value, not the raw line.

    Skipped only when NO Telegram config exists at all (no .env and neither secret in
    the environment — a fresh clone / CI without secrets). Any config that IS present
    is still validated, so a regressed .env keeps failing loudly.
    """
    env_file = settings._PROJECT_ROOT / ".env"
    if not env_file.exists() and not (
        settings.get_secret("TELEGRAM_BOT_TOKEN") or settings.get_secret("TELEGRAM_CHAT_ID")
    ):
        pytest.skip("no .env and no Telegram secrets in the environment — nothing to validate")
    ok, reason = tg.validate_telegram_config()   # reads the live token + chat id
    assert ok, f"Live Telegram config is not deliverable: {reason}"
