"""Session 9 — AWS deploy guards (all offline).

Three concerns:
1. Local behavior unchanged — the default bind stays loopback:8000 (CLAUDE.md §2
   rule 6: cloud needs must not leak into dev defaults).
2. The ATLAS_API_HOST / ATLAS_API_PORT env overrides actually reach settings —
   deploy/atlas.service depends on them for the 0.0.0.0 bind.
3. The committed systemd unit stays coherent with the code: right entry point,
   bind override present, Restart=always, and NO EnvironmentFile= (systemd does
   not strip inline "# comments", which would corrupt TELEGRAM_CHAT_ID — the
   invariant-#8 artifact).
"""
from __future__ import annotations

import importlib
import os
from pathlib import Path

import pytest

from config import settings

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_UNIT_PATH = _PROJECT_ROOT / "deploy" / "atlas.service"
_RUNBOOK_PATH = _PROJECT_ROOT / "deploy" / "README_AWS.md"


@pytest.fixture
def reload_settings_after():
    """Restore settings to the real environment after a reload-based test.

    monkeypatch's own teardown runs AFTER this fixture's (reverse setup order),
    so the env vars are popped explicitly here before the restoring reload.
    """
    yield
    for var in ("ATLAS_API_HOST", "ATLAS_API_PORT"):
        os.environ.pop(var, None)
    importlib.reload(settings)


# ── 1. Local defaults unchanged ───────────────────────────────────────────────

def test_default_bind_is_loopback_8000():
    assert settings.API_HOST == "127.0.0.1"
    assert settings.API_PORT == 8000
    assert isinstance(settings.API_PORT, int)


# ── 2. Env override reaches settings ─────────────────────────────────────────

def test_env_override_binds_all_interfaces(monkeypatch, reload_settings_after):
    monkeypatch.setenv("ATLAS_API_HOST", "0.0.0.0")
    monkeypatch.setenv("ATLAS_API_PORT", "9100")
    importlib.reload(settings)
    assert settings.API_HOST == "0.0.0.0"
    assert settings.API_PORT == 9100


def test_env_override_host_alone_keeps_default_port(monkeypatch, reload_settings_after):
    monkeypatch.setenv("ATLAS_API_HOST", "0.0.0.0")
    importlib.reload(settings)
    assert settings.API_HOST == "0.0.0.0"
    assert settings.API_PORT == 8000


# ── 3. systemd unit coherence ─────────────────────────────────────────────────

def test_unit_file_exists_and_targets_the_real_entry_point():
    text = _UNIT_PATH.read_text(encoding="utf-8")
    exec_lines = [l for l in text.splitlines() if l.startswith("ExecStart=")]
    assert len(exec_lines) == 1
    assert exec_lines[0].endswith("python -m src.main")


def test_unit_file_sets_the_bind_override_and_restart_policy():
    text = _UNIT_PATH.read_text(encoding="utf-8")
    assert "Environment=ATLAS_API_HOST=0.0.0.0" in text
    assert "Restart=always" in text
    assert "WantedBy=multi-user.target" in text


def test_unit_file_never_uses_environmentfile():
    """Invariant #8 guard: systemd EnvironmentFile= keeps inline '# comments' in
    values — loading .env that way would corrupt TELEGRAM_CHAT_ID into the
    75-char artifact. Secrets must load via python-dotenv only."""
    directives = [
        l for l in _UNIT_PATH.read_text(encoding="utf-8").splitlines()
        if not l.lstrip().startswith("#")
    ]
    assert not any("EnvironmentFile" in l for l in directives)


def test_runbook_covers_the_binance_region_dependency():
    text = _RUNBOOK_PATH.read_text(encoding="utf-8")
    assert "451" in text                      # the geo-block failure signature
    assert "us-east-1" in text                # names the regions that break
    assert "api/v3/ping" in text              # the verification command
