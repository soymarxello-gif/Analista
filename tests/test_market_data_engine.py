from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

from institutional.market_data_engine import load_publication, sector_benchmarks
from institutional.models import AssetType
from institutional.store import InstitutionalStore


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


def _mde_database(path) -> None:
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
    conn.executemany(
        "INSERT INTO assets VALUES (?,?,?,?,?,?,?,?)",
        [
            ("TEST", "Test Corp", "stock", "NASDAQ", "Technology", "Software", "USD", 1),
            ("BRK.B", "Berkshire Hathaway", "stock", "NYSE", None, None, "USD", 1),
            ("XLK", "Technology Select Sector SPDR", "etf", "ARCA", "Technology", None, "USD", 1),
        ],
    )
    conn.executemany(
        "INSERT INTO daily_bars VALUES (?,?,?,?,?,?,?,?)",
        [
            ("TEST", "2026-12-21", 100.0, 104.0, 99.0, 102.0, 102.0, 1_000_000),
            ("TEST", "2026-12-22", 102.0, 106.0, 101.0, 105.0, 105.0, 1_200_000),
            ("TEST", "2026-12-22", 102.0, 103.0, 105.0, 104.0, 104.0, 10),
            ("XLK", "2026-12-22", 200.0, 203.0, 199.0, 202.0, 101.0, 500_000),
            ("BRK.B", "2026-12-22", 400.0, 405.0, 398.0, 404.0, 404.0, 300_000),
        ],
    )
    conn.executemany(
        "INSERT INTO fundamentals_snapshot VALUES (?,?,?)",
        [
            ("TEST", "2026-12-01", 4_000_000_000),
            ("TEST", "2026-12-20", 5_000_000_000),
            ("XLK", "2026-12-20", 60_000_000_000),
        ],
    )
    conn.execute("INSERT INTO reference_instruments VALUES ('XLK', 'SECTOR_ETF', 'Technology')")
    conn.commit()
    conn.close()


def test_load_publication_maps_assets_bars_and_fundamentals(tmp_path):
    db = tmp_path / "mde.db"
    _mde_database(db)
    store = InstitutionalStore()
    as_of = datetime(2026, 12, 23, 14, 20, tzinfo=timezone.utc)

    counts = load_publication(db, store, latest_bar_date="2026-12-22")

    assert counts == {"securities": 3, "bars": 4}

    securities = {record.symbol: record for record in store.securities_as_of(as_of)}
    assert set(securities) == {"TEST", "BRK-B", "XLK"}
    assert securities["TEST"].sector == "Technology"
    assert securities["TEST"].industry == "Software"
    assert securities["TEST"].market_cap_usd == 5_000_000_000
    assert securities["TEST"].asset_type == AssetType.COMMON_STOCK
    assert securities["TEST"].source == "MARKET_DATA_ENGINE"
    assert securities["BRK-B"].sector is None
    assert securities["BRK-B"].market_cap_usd is None
    assert securities["XLK"].asset_type == AssetType.ETF
    assert securities["XLK"].market_cap_usd == 60_000_000_000

    bars = store.bars_as_of("TEST", as_of)
    assert [bar.session.date().isoformat() for bar in bars] == ["2026-12-21", "2026-12-22"]
    assert bars[-1].close == 105.0
    assert bars[-1].feed == "MDE"
    assert bars[-1].source == "MARKET_DATA_ENGINE"
    assert bars[-1].adjusted is True

    xlk = store.bars_as_of("XLK", as_of)
    assert xlk[-1].close == 101.0

    counts_after = store.table_counts()
    assert counts_after["securities"] == 3
    assert counts_after["bars"] == 4

    early = datetime(2026, 12, 22, 15, 0, tzinfo=timezone.utc)
    assert store.securities_as_of(early) == []
    assert len(store.bars_as_of("TEST", early)) == 1
    store.close()


def test_load_publication_ignores_bars_after_latest_bar_date(tmp_path):
    db = tmp_path / "mde.db"
    _mde_database(db)
    conn = sqlite3.connect(db)
    conn.execute(
        "INSERT INTO daily_bars VALUES ('TEST','2026-12-23',105.0,110.0,104.0,108.0,108.0,900000)"
    )
    conn.commit()
    conn.close()

    store = InstitutionalStore()
    as_of = datetime(2026, 12, 24, 14, 20, tzinfo=timezone.utc)

    counts = load_publication(db, store, latest_bar_date="2026-12-22")

    assert counts == {"securities": 3, "bars": 4}
    assert all(
        bar.session.date().isoformat() <= "2026-12-22"
        for bar in store.bars_as_of("TEST", as_of)
    )
    store.close()


def test_load_publication_matches_market_cap_across_ticker_formats(tmp_path):
    db = tmp_path / "mde.db"
    _mde_database(db)
    # assets usa "BRK.B"; fundamentals llega con "BRK-B": debe emparejar tras normalizar
    conn = sqlite3.connect(db)
    conn.execute("INSERT INTO fundamentals_snapshot VALUES ('BRK-B','2026-12-20',900000000000)")
    conn.commit()
    conn.close()

    store = InstitutionalStore()
    as_of = datetime(2026, 12, 23, 14, 20, tzinfo=timezone.utc)
    load_publication(db, store, latest_bar_date="2026-12-22")

    securities = {record.symbol: record for record in store.securities_as_of(as_of)}
    assert securities["BRK-B"].market_cap_usd == 900_000_000_000
    store.close()


def test_load_publication_excludes_reference_etfs_from_operable_securities(tmp_path):
    db = tmp_path / "mde.db"
    _mde_database(db)
    conn = sqlite3.connect(db)
    conn.execute("ALTER TABLE assets ADD COLUMN universe_source TEXT")
    conn.execute("UPDATE assets SET universe_source='reference_etf' WHERE ticker='XLK'")
    conn.execute("UPDATE assets SET universe_source='tradingview' WHERE ticker='TEST'")
    conn.commit()
    conn.close()

    store = InstitutionalStore()
    as_of = datetime(2026, 12, 23, 14, 20, tzinfo=timezone.utc)
    counts = load_publication(db, store, latest_bar_date="2026-12-22")

    assert counts["securities"] == 2
    assert {record.symbol for record in store.securities_as_of(as_of)} == {"TEST", "BRK-B"}
    # Las barras del ETF de referencia siguen disponibles para benchmarks/régimen.
    assert store.bars_as_of("XLK", as_of)[-1].close == 101.0
    assert counts["bars"] == 4
    store.close()


def test_load_publication_marks_unknown_asset_types_instead_of_common_stock(tmp_path):
    db = tmp_path / "mde.db"
    _mde_database(db)
    conn = sqlite3.connect(db)
    conn.execute("INSERT INTO assets VALUES ('WEIRD','Weird Instrument','etn','NYSE',NULL,NULL,'USD',1)")
    conn.execute("INSERT INTO daily_bars VALUES ('WEIRD','2026-12-22',50.0,51.0,49.0,50.0,50.0,1000)")
    conn.commit()
    conn.close()

    store = InstitutionalStore()
    as_of = datetime(2026, 12, 23, 14, 20, tzinfo=timezone.utc)
    load_publication(db, store, latest_bar_date="2026-12-22")

    securities = {record.symbol: record for record in store.securities_as_of(as_of)}
    assert securities["WEIRD"].asset_type == AssetType.UNKNOWN
    assert securities["TEST"].asset_type == AssetType.COMMON_STOCK
    store.close()


def test_load_publication_keeps_rounding_tight_bars_and_drops_broken_ones(tmp_path):
    db = tmp_path / "mde.db"
    _mde_database(db)
    conn = sqlite3.connect(db)
    # adjusted_close 3.5e-15 por encima de high*scale -> antes se descartaba
    conn.execute("INSERT INTO daily_bars VALUES ('TEST','2026-12-23',90.0,90.0,89.0,90.0,33.33333333333334,1000)")
    # high 80 < close 90 -> sigue siendo inválida y se descarta
    conn.execute("INSERT INTO daily_bars VALUES ('TEST','2026-12-24',90.0,80.0,89.0,90.0,90.0,1000)")
    conn.commit()
    conn.close()

    store = InstitutionalStore()
    as_of = datetime(2026, 12, 24, 14, 20, tzinfo=timezone.utc)
    load_publication(db, store, latest_bar_date="2026-12-24")

    bars = store.bars_as_of("TEST", as_of)
    dates = [bar.session.date().isoformat() for bar in bars]
    assert "2026-12-23" in dates
    assert "2026-12-24" not in dates
    store.close()


def test_sector_benchmarks_prefers_sector_etf_and_falls_back_to_industry_etf(tmp_path):
    db = tmp_path / "mde.db"
    conn = sqlite3.connect(db)
    conn.execute(
        "CREATE TABLE reference_instruments "
        "(symbol TEXT, reference_type TEXT, canonical_sector TEXT)"
    )
    conn.executemany(
        "INSERT INTO reference_instruments VALUES (?,?,?)",
        [
            ("XLF", "SECTOR_ETF", "Finance"),
            ("KRE", "INDUSTRY_ETF", "Finance"),
            ("OIH", "INDUSTRY_ETF", "Industrial Services"),
            ("SOXX", "INDUSTRY_ETF", "Electronic Technology"),
            ("TAN", "INDUSTRY_ETF", "Electronic Technology"),
            ("SPY", "FUTURES_REFERENCE", None),
            ("QQQ", "INDEX_ETF", None),
        ],
    )
    conn.commit()
    conn.close()

    assert sector_benchmarks(db) == {
        "Finance": "XLF",
        "Industrial Services": "OIH",
        "Electronic Technology": "SOXX",
    }


def test_asset_type_contract_stock_adr_etf_and_unknown():
    from institutional.market_data_engine import _asset_type

    assert _asset_type("stock") == AssetType.COMMON_STOCK
    assert _asset_type("adr") == AssetType.COMMON_STOCK
    assert _asset_type("etf") == AssetType.ETF
    assert _asset_type("warrant") == AssetType.UNKNOWN
    assert _asset_type(None) == AssetType.UNKNOWN


def test_target_session_date_uses_last_completed_xnys_session():
    from market_data_engine.pipeline import target_session_date

    # 00:30 UTC del 31/12 = 19:30 ET del 30/12 -> sesión 2026-12-30
    assert target_session_date(datetime(2026, 12, 31, 0, 30, tzinfo=timezone.utc)) == "2026-12-30"
    # 16:10 ET del 31/12 (antes de close+20) -> 2026-12-30
    assert target_session_date(datetime(2026, 12, 31, 21, 10, tzinfo=timezone.utc)) == "2026-12-30"
    # 16:30 ET del 31/12 -> 2026-12-31
    assert target_session_date(datetime(2026, 12, 31, 21, 30, tzinfo=timezone.utc)) == "2026-12-31"
