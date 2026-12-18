import json
import sqlite3
import zipfile
from datetime import datetime
from unittest.mock import patch

import pytest

from tools.cloud_market_input import digest, stage_history
from tools.cloud_premarket import email_report, market_window


@pytest.mark.parametrize(("now", "expected"), [
    ("2026-07-06T12:02:00Z", ("2026-07-06", "2026-07-02")),
    ("2026-12-10T13:02:00Z", ("2026-12-10", "2026-12-09")),
    ("2026-12-10T14:02:00Z", None),
    ("2026-12-25T13:02:00Z", None),
])
def test_nyse_window(now, expected):
    actual = market_window(datetime.fromisoformat(now))
    assert (actual[:2] if actual else None) == expected


def test_verified_drive_publication(tmp_path):
    inputs = tmp_path / "source"
    inputs.mkdir()
    db = inputs / "us_market_5y.db"
    conn = sqlite3.connect(db)
    with conn:
        conn.execute("CREATE TABLE daily_bars(date TEXT)")
        conn.execute("INSERT INTO daily_bars VALUES ('2026-12-09')")
    conn.close()
    part = inputs / "us_market_5y.db.zip.part000"
    with zipfile.ZipFile(part, "w") as archive:
        archive.write(db, db.name)
    manifest = inputs / "master_manifest.json"
    manifest.write_text(json.dumps({
        "validation_status": "ok", "latest_bar_date": "2026-12-09",
        "archive_parts": [{"file": part.name, "size_bytes": part.stat().st_size, "sha256": digest(part)}],
        "archive_size_bytes": part.stat().st_size, "archive_sha256": digest(part),
        "database_size_bytes": db.stat().st_size, "database_sha256": digest(db),
    }), encoding="utf-8")

    class FakeDrive:
        def find(self, parent, name):
            return {"id": name}

        def download(self, item, path):
            path.write_bytes((inputs / item["id"]).read_bytes())

    output = tmp_path / "work"
    output.mkdir()
    assert digest(stage_history(FakeDrive(), "root", output, "2026-12-09")) == digest(db)
    with pytest.raises(ValueError, match="Expected XNYS close"):
        stage_history(FakeDrive(), "root", output, "2026-12-10")
    part.write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="checksum"):
        stage_history(FakeDrive(), "root", output, "2026-12-09")


def test_failure_email_contains_status_and_no_candidates(tmp_path, monkeypatch):
    report = tmp_path / "premarket.json"
    report.write_text(json.dumps({"session": "2026-12-10", "status": "FAIL",
                                  "failure_stage": "drive_input"}), encoding="utf-8")
    monkeypatch.setenv("ANALISTA_SMTP_USER", "sender@example.com")
    monkeypatch.setenv("ANALISTA_SMTP_PASSWORD", "test-only")
    monkeypatch.setenv("ANALISTA_REPORT_EMAIL", "recipient@example.com")
    with patch("tools.cloud_premarket.smtplib.SMTP_SSL") as connect:
        email_report(report, "https://example.com/run")
    message = connect.return_value.__enter__.return_value.send_message.call_args.args[0]
    assert message["To"] == "recipient@example.com"
    assert "FAIL" in message["Subject"]
    assert "drive_input" in message.get_content()
    assert "Candidatos" not in message.get_content()


def test_premarket_failure_writes_report_without_running_scanner(tmp_path, monkeypatch):
    from tools import cloud_premarket

    opens = datetime.fromisoformat("2026-12-10T14:30:00Z")
    monkeypatch.setattr(cloud_premarket, "market_window", lambda *_: ("2026-12-10", "2026-12-09", opens))
    monkeypatch.delenv("ANALISTA_DRIVE_SERVICE_ACCOUNT", raising=False)
    with patch.object(cloud_premarket.subprocess, "run") as scanner:
        assert cloud_premarket.run(tmp_path, force=True, publish=False) == 1
    scanner.assert_not_called()
    report = json.loads((tmp_path / "premarket-2026-12-10.json").read_text(encoding="utf-8"))
    assert report["status"] == "FAIL"
    assert report["failure_stage"] == "drive_input"
    assert report["review"] == []
