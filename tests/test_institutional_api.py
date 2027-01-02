from datetime import datetime, timedelta, timezone

from institutional.api import RunRequest, create_app
from institutional.models import AssetType, PriceBar, SecurityRecord


def test_api_exposes_health_and_versioned_read_contracts(tmp_path):
    app = create_app(tmp_path / "api.db", api_token="secret")
    paths = {route.path for route in app.routes}
    assert {
        "/health",
        "/v1/status",
        "/v1/ingest/live",
        "/v1/runs",
        "/v1/universe",
        "/v1/signals",
        "/v1/outcomes",
        "/v1/source-health",
        "/v1/context",
    } <= paths
    protected = [route for route in app.routes if route.path.startswith("/v1/")]
    assert all(route.dependencies for route in protected)
    app.state.institutional_store.close()


def test_run_api_returns_technical_selection_with_explicit_missing_context_warnings(tmp_path):
    now = datetime(2026, 7, 21, 20, tzinfo=timezone.utc)
    app = create_app(tmp_path / "api-context.db", api_token="secret")
    store = app.state.institutional_store
    store.put_security_records([
        SecurityRecord(
            "AAA", AssetType.COMMON_STOCK, "NASDAQ", "USD", True,
            now - timedelta(days=500), None, now - timedelta(days=500),
            None, "Technology", "Software", "AAA", "TEST",
        )
    ])
    bars = []
    for index in range(240):
        session = now - timedelta(days=239 - index)
        close = 100 + index * 0.035 + ((index % 12) - 6) * 0.35
        bars.append(PriceBar(
            "AAA", session, close - 0.3, close + 0.8, close - 0.8, close,
            1_000_000 + index * 1000, session + timedelta(hours=4), "TEST", "SIP", True,
        ))
    store.put_price_bars(bars)
    endpoint = next(route.endpoint for route in app.routes if route.path == "/v1/runs")

    payload = endpoint(RunRequest(as_of=now, refresh=False))

    assert payload["selection_policy"] == "TECHNICAL_SETUP_ONLY_CONTEXT_ADVISORY"
    assert payload["signal_count"] == 1
    signal = payload["signals"][0]
    assert signal["metadata"]["context_warnings"] == [
        "Sin datos macro", "Sin datos fundamentales", "Sin datos de opciones"
    ]
    assert signal["metadata"]["eligibility_warnings"] == ["stock_market_cap_unavailable"]
    assert signal["state"] != "DATA_BLOCKED"
    store.close()


def test_import_does_not_create_database_until_app_requested(tmp_path, monkeypatch):
    import importlib

    import institutional.api as api_module

    target = tmp_path / "lazy.db"
    monkeypatch.setenv("ANALISTA_INSTITUTIONAL_DB", str(target))
    importlib.reload(api_module)

    assert not target.exists()
    app = api_module.__getattr__("app")
    assert target.exists()
    app.state.institutional_store.close()


def test_run_api_accepts_market_data_engine_publication(tmp_path):
    import sqlite3

    db = tmp_path / "mde.db"
    conn = sqlite3.connect(db)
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
        CREATE TABLE fundamentals_snapshot (ticker TEXT, as_of_date TEXT, market_cap REAL);
        CREATE TABLE reference_instruments (symbol TEXT, reference_type TEXT, canonical_sector TEXT);
        """
    )
    conn.execute(
        "INSERT INTO assets VALUES "
        "('TEST','Test Corp','stock','NASDAQ','Technology','Software','USD',1)"
    )
    conn.execute(
        "INSERT INTO daily_bars VALUES "
        "('TEST','2026-12-22',102.0,106.0,101.0,105.0,105.0,1200000)"
    )
    conn.commit()
    conn.close()

    app = create_app(tmp_path / "api-mde.db", api_token="secret")
    endpoint = next(route.endpoint for route in app.routes if route.path == "/v1/runs")
    payload = endpoint(
        RunRequest(
            as_of=datetime(2026, 12, 23, 14, 20, tzinfo=timezone.utc),
            refresh=False,
            source="mde",
            mde_db=str(db),
            mde_latest_bar_date="2026-12-22",
        )
    )

    assert payload["ingestion"]["source"] == "MARKET_DATA_ENGINE"
    assert payload["ingestion"]["securities"] == 1
    assert payload["ingestion"]["bars"] == 1
    app.state.institutional_store.close()


def _write_mde_db(path):
    import sqlite3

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
        CREATE TABLE fundamentals_snapshot (ticker TEXT, as_of_date TEXT, market_cap REAL);
        CREATE TABLE reference_instruments (symbol TEXT, reference_type TEXT, canonical_sector TEXT);
        """
    )
    conn.execute(
        "INSERT INTO assets VALUES "
        "('TEST','Test Corp','stock','NASDAQ','Technology','Software','USD',1)"
    )
    conn.execute(
        "INSERT INTO daily_bars VALUES "
        "('TEST','2026-12-22',102.0,106.0,101.0,105.0,105.0,1200000)"
    )
    conn.commit()
    conn.close()


def test_run_api_rebuilds_market_data_before_loading_publication(tmp_path):
    db = tmp_path / "mde.db"
    _write_mde_db(db)

    as_of = datetime(2026, 12, 23, 14, 20, tzinfo=timezone.utc)
    app = create_app(tmp_path / "api-rebuild.db", api_token="secret")
    store = app.state.institutional_store
    store.put_security_records([
        SecurityRecord(
            "TEST", AssetType.COMMON_STOCK, "NASDAQ", "USD", True,
            as_of - timedelta(days=500), None, as_of - timedelta(days=500),
            None, "Technology", "Software", "Test Corp", "ALPACA",
        )
    ])
    # Barra vieja de Alpaca: mismo día, disponible MÁS TARDE que la publicación MDE.
    store.put_price_bars([
        PriceBar(
            "TEST", datetime(2026, 12, 22, tzinfo=timezone.utc), 99.0, 101.0, 98.0, 100.0,
            900_000, datetime(2026, 12, 23, 12, 0, tzinfo=timezone.utc), "ALPACA", "SIP", True,
        )
    ])
    endpoint = next(route.endpoint for route in app.routes if route.path == "/v1/runs")

    payload = endpoint(
        RunRequest(
            as_of=as_of,
            refresh=False,
            source="mde",
            mde_db=str(db),
            mde_latest_bar_date="2026-12-22",
        )
    )

    assert payload["ingestion"]["source"] == "MARKET_DATA_ENGINE"
    bars = store.bars_as_of("TEST", as_of)
    assert [bar.close for bar in bars] == [105.0]
    assert store.table_counts()["bars"] == 1
    store.close()
