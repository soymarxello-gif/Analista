from __future__ import annotations

import sqlite3

from institutional.market_data_engine import sector_benchmarks


def test_sector_benchmarks_reads_reference_instruments(tmp_path):
    db = tmp_path / "mde.db"
    conn = sqlite3.connect(db)
    conn.execute(
        "CREATE TABLE reference_instruments "
        "(symbol TEXT, reference_type TEXT, canonical_sector TEXT)"
    )
    conn.execute("INSERT INTO reference_instruments VALUES ('XLK', 'SECTOR_ETF', 'Technology')")
    conn.execute("INSERT INTO reference_instruments VALUES ('SPY', 'FUTURES_REFERENCE', NULL)")
    conn.commit()
    conn.close()

    assert sector_benchmarks(db) == {"Technology": "XLK"}
