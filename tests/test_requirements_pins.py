"""Audit fix A1/A7 — requirements.txt must pin CVE-fixed, verified-working versions.

AUDIT_REPORT.md Addendum 8 A1/A7: the committed lockfile pinned `fastapi==0.115.6`
→ transitively `starlette==0.41.3`, which carries CVE-2025-62727 (an unauthenticated
Range-header CPU-exhaustion DoS reachable through ATLAS's own active StaticFiles
mount), while the actually-run environment had silently drifted to safe versions. A
fresh `pip install -r requirements.txt` would provision the vulnerable stack.

This guard parses the lockfile and asserts each security-relevant package is PINNED
(``==``) at or above its safe floor — including an EXPLICIT ``starlette`` pin, since
the CVE carrier is a transitive dep a bare fastapi bump wouldn't fully constrain.
Fails against the old pins; passes after the re-pin.
"""
import re
from pathlib import Path

import pytest

_REQS = Path(__file__).resolve().parents[1] / "requirements.txt"

# name → (major, minor, patch) safe floor. Floors sit ABOVE the old vulnerable pins
# (fastapi 0.115.6 / starlette 0.41.3 / websockets 13.1 / httpx 0.27.2 /
# uvicorn 0.32.1 / python-telegram-bot 21.9) and AT/below the verified-installed
# versions, so the old lockfile fails and the re-pinned one passes.
_SAFE_FLOORS = {
    "fastapi": (0, 116, 0),
    "starlette": (0, 47, 0),          # CVE-2025-62727 fixed on the 0.47+ line
    "websockets": (14, 0, 0),
    "httpx": (0, 28, 0),
    "uvicorn": (0, 34, 0),
    "python-telegram-bot": (22, 0, 0),
    "python-dotenv": (1, 2, 2),       # audit A9: CVE-2026-28684 fixed
}

_REQS_DEV = _REQS.with_name("requirements-dev.txt")


def _parse_requirements() -> dict:
    """{normalized_name: (major, minor, patch)} for every `name[extra]==x.y.z` line."""
    pins = {}
    for raw in _REQS.read_text(encoding="utf-8").splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or "==" not in line:
            continue
        name_part, ver = line.split("==", 1)
        name = re.sub(r"\[.*?\]", "", name_part).strip().lower()   # drop [standard] etc.
        nums = re.findall(r"\d+", ver.strip())
        version = tuple(int(n) for n in nums[:3]) + (0,) * (3 - len(nums[:3]))
        pins[name] = version
    return pins


def test_security_relevant_packages_are_pinned_at_or_above_safe_floors():
    pins = _parse_requirements()
    for name, floor in _SAFE_FLOORS.items():
        assert name in pins, f"{name} must be explicitly pinned in requirements.txt"
        assert pins[name] >= floor, (
            f"{name}=={pins[name]} is below the CVE-safe floor {floor} — re-pin it"
        )


def test_starlette_is_explicitly_pinned():
    # The CVE carrier is transitive; pin it directly so a fresh resolve can't pick an
    # old starlette even if fastapi's range would otherwise allow it.
    assert "starlette" in _parse_requirements(), "starlette must be explicitly pinned"


# ── A8: test tooling is split OUT of the production install ────────────────────
def test_pytest_not_in_production_requirements():
    # A production `pip install -r requirements.txt` must not pull pytest + its CVEs.
    assert "pytest" not in _parse_requirements(), (
        "pytest belongs in requirements-dev.txt, not requirements.txt (audit A8)"
    )


def test_dev_requirements_exists_and_has_pytest():
    assert _REQS_DEV.exists(), "requirements-dev.txt must exist (audit A8)"
    text = _REQS_DEV.read_text(encoding="utf-8")
    assert "pytest==" in text                     # dev tooling lives here
    assert "-r requirements.txt" in text          # …layered on the runtime deps
