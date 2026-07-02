"""Tests for the persistent alert log store (src/outputs/alert_log.py).

Round-trip write/read, the summary aggregation, and — critically — the failure
isolation: record_alert must NEVER raise (a logging problem can't be allowed to
break the alert path), and readers degrade to empty on error. Each test points
ALERT_LOG_PATH at a tmp file so the real data/ log is never touched.
"""
from src.outputs import alert_log


def test_record_and_read_roundtrip(tmp_path, monkeypatch):
    p = tmp_path / "alerts.jsonl"
    monkeypatch.setattr(alert_log, "ALERT_LOG_PATH", str(p))

    alert_log.record_alert({"type": "BREAKING", "delivered": True, "headline": "hot cpi"})
    alert_log.record_alert({"type": "MORNING_BRIEF", "delivered": False})

    rows = alert_log.read_alerts()
    assert len(rows) == 2
    assert rows[0]["type"] == "BREAKING" and rows[0]["delivered"] is True
    assert rows[0]["headline"] == "hot cpi"
    assert "ts" in rows[0] and rows[0]["ts"].endswith("+06:00")   # Dhaka-stamped
    assert rows[1]["type"] == "MORNING_BRIEF"


def test_read_limit_returns_newest(tmp_path, monkeypatch):
    monkeypatch.setattr(alert_log, "ALERT_LOG_PATH", str(tmp_path / "a.jsonl"))
    for i in range(5):
        alert_log.record_alert({"type": "BREAKING", "n": i})
    last2 = alert_log.read_alerts(limit=2)
    assert [r["n"] for r in last2] == [3, 4]


def test_summary_counts_by_type_and_delivery(tmp_path, monkeypatch):
    monkeypatch.setattr(alert_log, "ALERT_LOG_PATH", str(tmp_path / "s.jsonl"))
    alert_log.record_alert({"type": "BREAKING", "delivered": True})
    alert_log.record_alert({"type": "BREAKING", "delivered": False})
    alert_log.record_alert({"type": "MORNING_BRIEF", "delivered": True})

    s = alert_log.alert_log_summary()
    assert s["total"] == 3
    assert s["by_type"] == {"BREAKING": 2, "MORNING_BRIEF": 1}
    assert s["delivered"] == 2 and s["failed"] == 1


def test_read_missing_file_is_empty(tmp_path, monkeypatch):
    monkeypatch.setattr(alert_log, "ALERT_LOG_PATH", str(tmp_path / "nope.jsonl"))
    assert alert_log.read_alerts() == []
    assert alert_log.alert_log_summary() == {"total": 0, "by_type": {}, "delivered": 0, "failed": 0}


def test_record_never_raises_on_bad_path(monkeypatch):
    # An unwritable path (embedded NUL) must be swallowed — record_alert never raises.
    monkeypatch.setattr(alert_log, "ALERT_LOG_PATH", "bad\x00/dir/x.jsonl")
    alert_log.record_alert({"type": "BREAKING", "delivered": True})   # must not raise


# ── P4: size-cap rotation + bounded cross-rotation read ───────────────────────
def test_log_rotates_at_size_cap_and_stays_bounded(tmp_path, monkeypatch):
    p = tmp_path / "rot.jsonl"
    monkeypatch.setattr(alert_log, "ALERT_LOG_PATH", str(p))
    monkeypatch.setattr(alert_log, "ALERT_LOG_MAX_BYTES", 200)   # tiny cap → forces rotation

    for i in range(40):
        alert_log.record_alert({"type": "BREAKING", "delivered": True, "n": i})

    # Disk is bounded: current + at most one .1 backup, each near the cap (+1 record).
    assert p.exists()
    assert p.stat().st_size <= 200 + 300           # cap + one over-cap record, generous
    assert alert_log._backup_path(p).exists()      # exactly one rotation backup kept

    # History survives across the rotation and the newest records are readable.
    recent = alert_log.read_alerts(limit=3)
    assert [r["n"] for r in recent] == [37, 38, 39]


def test_read_spans_backup_then_current(tmp_path, monkeypatch):
    p = tmp_path / "span.jsonl"
    monkeypatch.setattr(alert_log, "ALERT_LOG_PATH", str(p))
    monkeypatch.setattr(alert_log, "ALERT_LOG_MAX_BYTES", 120)

    for i in range(6):
        alert_log.record_alert({"type": "A", "delivered": True, "n": i})
    ns = [r["n"] for r in alert_log.read_alerts()]
    assert ns == sorted(ns)                         # oldest→newest, monotonic
    assert ns[-1] == 5                              # newest present
