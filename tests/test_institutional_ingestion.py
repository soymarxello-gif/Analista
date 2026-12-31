from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

from institutional.ingestion import InstitutionalIngestor
from institutional.store import InstitutionalStore

NOW = datetime(2026, 7, 21, 20, tzinfo=timezone.utc)


class FakeClient:
    def request(self, url, **_kwargs):
        if "nasdaqlisted.txt" in url:
            return "Symbol|Security Name|Test Issue|Financial Status|Round Lot Size|ETF|NextShares\nAAA|AAA Corp|N|N|100|N|N\nETF1|ETF One|N|N|100|Y|N\nFile Creation Time: x"
        if "otherlisted.txt" in url:
            return "ACT Symbol|Security Name|Exchange|CQS Symbol|ETF|Round Lot Size|Test Issue|NASDAQ Symbol\nBADW|Bad Warrants|N|BADW|N|100|N|BADW\n"
        if "/v2/assets" in url:
            return [
                {"symbol": "AAA", "name": "AAA Corp", "exchange": "NASDAQ", "tradable": True},
                {"symbol": "ETF1", "name": "ETF One", "exchange": "NASDAQ", "tradable": True},
            ]
        if "api/screener/stocks" in url:
            return {"data": {"table": {"rows": [{"symbol": "AAA", "marketCap": "$5,000,000,000"}]}}}
        if "/v2/stocks/bars" in url:
            symbols = parse_qs(urlparse(url).query)["symbols"][0].split(",")
            rows = {}
            for symbol in symbols:
                rows[symbol] = []
                for index in range(240):
                    session = NOW - timedelta(days=239 - index)
                    close = 100 + index * 0.03 + ((index % 10) - 5) * 0.4
                    rows[symbol].append(
                        {"t": session.isoformat(), "o": close - 0.2, "h": close + 1, "l": close - 1, "c": close, "v": 1_000_000}
                    )
            return {"bars": rows, "next_page_token": None}
        if "api.stlouisfed.org" in url:
            return {"observations": [{"date": "2026-07-20", "value": "4.25", "realtime_start": "2026-07-21", "realtime_end": "2026-07-21"}]}
        if "company_tickers.json" in url:
            return {"0": {"ticker": "AAA", "cik_str": 1234, "title": "AAA Corp"}}
        if "companyfacts/CIK" in url:
            return {
                "facts": {
                    "us-gaap": {
                        "Revenues": {"units": {"USD": [{"end": "2026-03-31", "filed": "2026-05-01", "val": 100, "accn": "x", "form": "10-Q"}]}},
                        "NetIncomeLoss": {"units": {"USD": [{"end": "2026-03-31", "filed": "2026-05-01", "val": 20, "accn": "x", "form": "10-Q"}]}},
                    }
                }
            }
        if "/v1beta1/options/snapshots/" in url:
            return {
                "snapshots": {
                    "AAA260821C00100000": {"latestQuote": {"bp": 2.0, "ap": 2.2}},
                    "AAA260821P00100000": {"latestQuote": {"bp": 1.8, "ap": 2.0}},
                }
            }
        raise AssertionError(url)


class _ScreenerClient:
    def __init__(self, payload):
        self.payload = payload
        self.calls = 0

    def request(self, url, *, headers=None, timeout=30.0, attempts=3):
        self.calls += 1
        return self.payload


def test_nasdaq_screener_accepts_both_rows_shapes():
    from institutional.ingestion import InstitutionalIngestor
    from institutional.store import InstitutionalStore

    table_shape = {"data": {"table": {"rows": [{"symbol": "AAA", "marketCap": "$1,000,000"}]}}}
    plain_shape = {"data": {"rows": [{"symbol": "AAA", "marketCap": "$1,000,000"}]}}
    ingestor = InstitutionalIngestor(InstitutionalStore(), client=_ScreenerClient(table_shape))
    assert ingestor._nasdaq_market_caps() == {"AAA": 1_000_000.0}
    ingestor = InstitutionalIngestor(InstitutionalStore(), client=_ScreenerClient(plain_shape))
    assert ingestor._nasdaq_market_caps() == {"AAA": 1_000_000.0}


def test_live_ingestion_populates_store_and_excludes_non_common(monkeypatch):
    monkeypatch.setenv("APCA_API_KEY_ID", "key")
    monkeypatch.setenv("APCA_API_SECRET_KEY", "secret")
    monkeypatch.setenv("APCA_DATA_FEED", "sip")
    store = InstitutionalStore()
    result = InstitutionalIngestor(store, FakeClient()).ingest_live(as_of=NOW)

    assert result.status == "COMPLETE"
    assert result.securities_stored == 2
    assert result.bars_stored == 478
    assert store.table_counts()["securities"] == 2
    assert len(store.bars_as_of("AAA", NOW)) == 239
    assert store.securities_as_of(NOW)[0].market_cap_usd == 5_000_000_000


def test_late_context_ingestion_is_vintaged_and_does_not_claim_missing_oi(monkeypatch):
    monkeypatch.setenv("FRED_API_KEY", "fred")
    monkeypatch.setenv("SEC_CONTACT_EMAIL", "analista@example.com")
    monkeypatch.setenv("APCA_API_KEY_ID", "key")
    monkeypatch.setenv("APCA_API_SECRET_KEY", "secret")
    monkeypatch.setenv("APCA_OPTIONS_FEED", "opra")
    store = InstitutionalStore()

    result = InstitutionalIngestor(store, FakeClient()).ingest_context(["AAA"], as_of=NOW)

    assert result.fred_series == 7
    assert result.sec_companies == 1
    assert result.option_underlyings == 1
    rows = store.context_as_of(NOW)
    assert len(rows) == 9
    option = next(row for row in rows if row["source"] == "ALPACA_OPTIONS")
    assert option["payload"]["execution_grade"] is True
    assert option["payload"]["open_interest_available"] is False
    assert option["payload"]["dealer_gamma_claimed"] is False


def test_live_ingestion_preserves_existing_security_metadata(monkeypatch):
    from datetime import timezone

    from institutional.models import AssetType, SecurityRecord

    monkeypatch.setenv("APCA_API_KEY_ID", "key")
    monkeypatch.setenv("APCA_API_SECRET_KEY", "secret")
    monkeypatch.setenv("APCA_DATA_FEED", "sip")
    store = InstitutionalStore()
    store.put_security_records([
        SecurityRecord(
            symbol="AAA",
            asset_type=AssetType.ETF,
            exchange="NASDAQ",
            currency="USD",
            active=True,
            valid_from=datetime(2026, 7, 20, 4, tzinfo=timezone.utc),
            valid_to=None,
            available_at=datetime(2026, 7, 20, 21, tzinfo=timezone.utc),
            market_cap_usd=10_000_000_000,
            sector="Technology",
            industry="Software",
            name="AAA Corp",
            source="MARKET_DATA_ENGINE",
        )
    ])
    InstitutionalIngestor(store, FakeClient()).ingest_live(as_of=NOW)
    record = next(row for row in store.securities_as_of(NOW) if row.symbol == "AAA")
    assert record.asset_type == AssetType.ETF
    assert record.sector == "Technology"
    assert record.industry == "Software"
    assert record.market_cap_usd == 10_000_000_000


def test_load_market_caps_normalizes_dotted_symbols(tmp_path):
    path = tmp_path / "market_caps.json"
    path.write_text(
        json.dumps({"BRK.B": 1_000_000_000, "AAA": None}),
        encoding="utf-8",
    )

    assert InstitutionalIngestor._load_market_caps(str(path)) == {"BRK-B": 1_000_000_000}


class _BarsOnlyClient:
    def request(self, url, **_kwargs):
        if "/v2/assets" in url:
            return [{"symbol": "AAA", "name": "AAA Corp", "exchange": "NASDAQ", "tradable": True}]
        if "/v2/stocks/bars" in url:
            return {
                "bars": {
                    "AAA": [
                        {"t": "2026-07-20T04:00:00Z", "o": 1.0, "h": 1.2, "l": 0.9, "c": 1.1, "v": 1000},
                        {"t": "2026-07-21T04:00:00Z", "o": 1.1, "h": 1.3, "l": 1.0, "c": 1.2, "v": 300},
                    ]
                },
                "next_page_token": None,
            }
        raise AssertionError(url)


def test_refresh_bars_skips_in_progress_session(monkeypatch):
    monkeypatch.setenv("APCA_API_KEY_ID", "key")
    monkeypatch.setenv("APCA_API_SECRET_KEY", "secret")
    monkeypatch.setenv("APCA_DATA_FEED", "sip")
    as_of = datetime(2026, 7, 21, 18, 0, tzinfo=timezone.utc)  # 14:00 ET: sesión abierta
    store = InstitutionalStore()

    result = InstitutionalIngestor(store, _BarsOnlyClient()).refresh_bars(["AAA"], as_of=as_of)

    assert result.bars_stored == 1
    sessions = [bar.session.astimezone(timezone.utc).date().isoformat() for bar in store.bars_as_of("AAA", as_of)]
    assert sessions == ["2026-07-20"]


def test_refresh_bars_keeps_session_after_close_grace(monkeypatch):
    monkeypatch.setenv("APCA_API_KEY_ID", "key")
    monkeypatch.setenv("APCA_API_SECRET_KEY", "secret")
    monkeypatch.setenv("APCA_DATA_FEED", "sip")
    as_of = datetime(2026, 7, 21, 20, 30, tzinfo=timezone.utc)  # 16:30 ET: cierre + 30 min
    store = InstitutionalStore()

    result = InstitutionalIngestor(store, _BarsOnlyClient()).refresh_bars(["AAA"], as_of=as_of)

    assert result.bars_stored == 2


class _FredDotClient:
    def request(self, url, *, headers=None, timeout=30.0, attempts=3):
        return {"observations": [
            {"date": "2026-12-30", "value": ".", "realtime_start": "2026-12-30", "realtime_end": "2026-12-30"},
            {"date": "2026-12-29", "value": "14.5", "realtime_start": "2026-12-29", "realtime_end": "2026-12-29"},
        ]}


def test_ingest_fred_skips_missing_dot_observation(monkeypatch):
    monkeypatch.setenv("FRED_API_KEY", "test-key")
    store = InstitutionalStore()
    ingestor = InstitutionalIngestor(store, client=_FredDotClient())
    as_of = datetime(2026, 12, 31, 0, 56, tzinfo=timezone.utc)
    assert ingestor.ingest_macro_context(as_of=as_of) == 7
    vix = [item for item in store.context_as_of(as_of, source="FRED_ALFRED") if item["series"] == "VIXCLS"]
    assert vix and vix[-1]["payload"]["value"] == 14.5


def test_refresh_filter_rejects_symbol_when_adjusted_close_disagrees():
    from institutional.ingestion import InstitutionalIngestor
    from institutional.models import PriceBar
    from institutional.store import InstitutionalStore

    as_of = datetime(2026, 12, 31, 1, 0, tzinfo=timezone.utc)
    session = datetime(2026, 12, 30, 5, 0, tzinfo=timezone.utc)  # 00:00 America/New_York
    store = InstitutionalStore()
    store.put_price_bars([
        PriceBar("AAA", session, 100, 101, 99, 100, 1_000_000,
                 datetime(2026, 12, 30, 22, 0, tzinfo=timezone.utc), "MARKET_DATA_ENGINE", "MDE", True),
    ])
    ingestor = InstitutionalIngestor(store)

    ok = PriceBar("AAA", session, 100, 101, 99, 100.4, 1_000_000, as_of, "ALPACA", "SIP", True)
    split = PriceBar("AAA", session, 50, 51, 49, 50.0, 1_000_000, as_of, "ALPACA", "SIP", True)

    errors: list[str] = []
    assert ingestor._filter_adjustment_mismatch([ok], as_of, errors) == [ok]
    assert errors == []

    errors = []
    assert ingestor._filter_adjustment_mismatch([split], as_of, errors) == []
    assert errors == ["ALPACA_BARS_REFRESH:AAA:adjustment_basis_mismatch"]
