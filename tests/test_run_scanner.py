from __future__ import annotations

import json
import sqlite3
import sys

import run_scanner
from institutional.ingestion import IngestionResult
from run_scanner import _ensure_parent_dir


def _mde_db(path) -> None:
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE assets (
            ticker TEXT, name TEXT, asset_type TEXT, exchange TEXT,
            sector TEXT, industry TEXT, currency TEXT, is_active INTEGER
        );
        CREATE TABLE daily_bars (
            ticker TEXT, date TEXT, open REAL, high REAL, low REAL,
            close REAL, adjusted_close REAL, volume REAL
        );
        CREATE TABLE fundamentals_snapshot (
            ticker TEXT, as_of_date TEXT, market_cap REAL
        );
        CREATE TABLE reference_instruments (
            symbol TEXT, reference_type TEXT, canonical_sector TEXT
        );
        """
    )
    conn.execute(
        "INSERT INTO assets VALUES "
        "('TEST','Test Corp','stock','NASDAQ','Technology','Software','USD',1)"
    )
    conn.executemany(
        "INSERT INTO daily_bars VALUES (?,?,?,?,?,?,?,?)",
        [
            ("TEST", "2026-12-21", 100.0, 104.0, 99.0, 102.0, 102.0, 1_000_000),
            ("TEST", "2026-12-22", 102.0, 106.0, 101.0, 105.0, 105.0, 1_200_000),
        ],
    )
    conn.execute("INSERT INTO fundamentals_snapshot VALUES ('TEST','2026-12-20',5000000000)")
    conn.execute("INSERT INTO reference_instruments VALUES ('XLK','SECTOR_ETF','Technology')")
    conn.commit()
    conn.close()


def test_ensure_parent_dir_creates_missing_parent(tmp_path):
    target = tmp_path / "nested" / "institutional.db"

    _ensure_parent_dir(target)

    assert target.parent.is_dir()


def test_auto_source_loads_market_data_engine_publication(tmp_path, monkeypatch):
    db = tmp_path / "mde.db"
    _mde_db(db)
    out = tmp_path / "scan.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "run_scanner.py",
            "--source", "auto",
            "--mde-db", str(db),
            "--mde-latest-bar-date", "2026-12-22",
            "--db", str(tmp_path / "store.db"),
            "--as-of", "2026-12-23T14:20:00+00:00",
            "--json-out", str(out),
        ],
    )

    code = run_scanner.main()

    payload = json.loads(out.read_text(encoding="utf-8"))
    assert code in (0, 2)
    assert payload["ingestion"]["source"] == "MARKET_DATA_ENGINE"
    assert payload["ingestion"]["securities"] == 1
    assert payload["ingestion"]["bars"] == 2


def test_auto_source_falls_back_to_alpaca_when_mde_is_unavailable(tmp_path, monkeypatch):
    calls = []

    def fake_ingest_live(self, *, as_of=None, history_sessions=320, batch_size=150, symbols=None):
        calls.append(as_of)
        return IngestionResult(
            status="COMPLETE",
            securities_received=0,
            securities_stored=0,
            symbols_requested=0,
            bars_stored=0,
            feed="SIP",
            errors=(),
        )

    monkeypatch.setattr(run_scanner.InstitutionalIngestor, "ingest_live", fake_ingest_live)
    out = tmp_path / "scan.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "run_scanner.py",
            "--source", "auto",
            "--mde-db", str(tmp_path / "missing.db"),
            "--mde-latest-bar-date", "2026-12-22",
            "--ingest-live",
            "--db", str(tmp_path / "store.db"),
            "--as-of", "2026-12-23T14:20:00+00:00",
            "--json-out", str(out),
        ],
    )

    code = run_scanner.main()

    payload = json.loads(out.read_text(encoding="utf-8"))
    assert code == 2
    assert calls, "alpaca fallback was not invoked"
    assert payload["ingestion"]["feed"] == "SIP"
    assert payload["ingestion"]["status"] == "COMPLETE"
    assert payload["ingestion"]["mde"]["status"] == "MDE_UNAVAILABLE"
