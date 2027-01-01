from __future__ import annotations

import sqlite3
from contextlib import closing
from datetime import date, datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

from .models import AssetType, PriceBar, SecurityRecord
from .store import InstitutionalStore

SOURCE = "MARKET_DATA_ENGINE"
FEED = "MDE"
NEW_YORK_TZ = ZoneInfo("America/New_York")


def _symbol(ticker: str) -> str:
    return ticker.strip().upper().replace(".", "-")


def _asset_type(value: str | None) -> AssetType:
    normalized = (value or "").strip().lower()
    if normalized == "etf":
        return AssetType.ETF
    if normalized in {"stock", "common_stock", "common stock", "equity", "adr"}:
        return AssetType.COMMON_STOCK
    return AssetType.UNKNOWN


def _session(value: str) -> datetime:
    return datetime.combine(date.fromisoformat(value), time.min, tzinfo=NEW_YORK_TZ)


def _available_at(session: datetime) -> datetime:
    """Barra diaria disponible tras el cierre de Nueva York (17:00 ET)."""
    return datetime.combine(session.date(), time(17, 0), tzinfo=NEW_YORK_TZ)


def _ohlc(row: sqlite3.Row) -> tuple[float, float, float, float, bool, float, float]:
    raw_close = float(row["close"])
    adjusted_close = row["adjusted_close"]
    scale, adjusted = 1.0, False
    if adjusted_close is not None and raw_close > 0 and float(adjusted_close) > 0:
        adjusted_close = float(adjusted_close)
        scale = adjusted_close / raw_close
        adjusted = True
    analysis_close = float(adjusted_close) if adjusted else raw_close
    return (
        float(row["open"]) * scale,
        float(row["high"]) * scale,
        float(row["low"]) * scale,
        analysis_close,
        adjusted,
        raw_close,
        scale,
    )


def load_publication(db_path: str | Path, store: InstitutionalStore, *, latest_bar_date: str) -> dict[str, int]:
    """Carga una publicación MDE ya validada en la store de Analista.

    Solo ingiere barras con `date <= latest_bar_date`; la disponibilidad point-in-time
    queda en 17:00 ET de cada sesión.
    """
    session = _session(latest_bar_date)
    available_at = _available_at(session)
    securities = 0
    bars = 0
    with closing(sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA query_only=ON")

        market_caps = {
            _symbol(row["ticker"]): row["market_cap"]
            for row in conn.execute(
                """
                SELECT ticker, market_cap FROM fundamentals_snapshot f
                WHERE market_cap IS NOT NULL AND as_of_date = (
                    SELECT MAX(as_of_date) FROM fundamentals_snapshot g
                    WHERE g.ticker = f.ticker AND g.as_of_date <= ?
                )
                """,
                (latest_bar_date,),
            )
        }

        asset_columns = {row["name"] for row in conn.execute("PRAGMA table_info(assets)")}
        has_universe_source = "universe_source" in asset_columns
        bar_columns = {row["name"] for row in conn.execute("PRAGMA table_info(daily_bars)")}
        source_rank = (
            "CASE source WHEN 'yahoo' THEN 2 WHEN 'stooq' THEN 1 ELSE 0 END"
            if "source" in bar_columns
            else "0"
        )
        batch: list[PriceBar] = []
        for row in conn.execute(
            "SELECT ticker, date, open, high, low, close, adjusted_close, volume "
            f"FROM daily_bars WHERE date <= ? ORDER BY ticker, date, {source_rank}",  # nosec B608
            (latest_bar_date,),
        ):

        records: list[SecurityRecord] = []
        if has_universe_source:
            asset_rows = conn.execute(
                "SELECT ticker, name, asset_type, exchange, sector, industry, currency, is_active, universe_source FROM assets"
            )
        else:
            asset_rows = conn.execute(
                "SELECT ticker, name, asset_type, exchange, sector, industry, currency, is_active FROM assets"
            )
        for row in asset_rows:
            symbol = _symbol(row["ticker"])
            if not symbol:
                continue
            if has_universe_source and (row["universe_source"] or "").strip().lower() == "reference_etf":
                # Los instrumentos de referencia conservan sus barras (benchmarks) pero no son securities operables.
                continue
            records.append(
                SecurityRecord(
                    symbol=symbol,
                    asset_type=_asset_type(row["asset_type"]),
                    exchange=(row["exchange"] or "").strip().upper(),
                    currency=(row["currency"] or "USD").strip().upper(),
                    active=bool(row["is_active"]),
                    valid_from=session,
                    valid_to=None,
                    available_at=available_at,
                    market_cap_usd=market_caps.get(symbol),
                    sector=row["sector"] or None,
                    industry=row["industry"] or None,
                    name=row["name"] or None,
                    source=SOURCE,
                )
            )
        store.put_security_records(records)
        securities = len(records)

        batch: list[PriceBar] = []
        for row in conn.execute(
            "SELECT ticker, date, open, high, low, close, adjusted_close, volume "
            "FROM daily_bars WHERE date <= ? "
            "ORDER BY ticker, date, "
            "CASE source WHEN 'yahoo' THEN 2 WHEN 'stooq' THEN 1 ELSE 0 END",
            (latest_bar_date,),
        ):
            open_, high_, low_, close_, adjusted, raw_close, adjustment_factor = _ohlc(row)
            if min(open_, high_, low_, close_) <= 0:
                continue
            tolerance = 1e-9 * max(1.0, abs(close_))
            if high_ < max(open_, close_, low_) - tolerance or low_ > min(open_, close_, high_) + tolerance:
                continue
            # Ruido de coma flotante al escalar por adjustment_factor: normaliza en vez de descartar.
            high_ = max(high_, open_, close_, low_)
            low_ = min(low_, open_, close_, high_)
            volume = int(round(float(row["volume"] or 0)))
            if volume < 0:
                continue
            batch.append(
                PriceBar(
                    symbol=_symbol(row["ticker"]),
                    session=_session(row["date"]),
                    open=open_, high=high_, low=low_, close=close_, volume=volume,
                    available_at=_available_at(_session(row["date"])),
                    source=SOURCE,
                    feed=FEED,
                    adjusted=adjusted,
                    raw_close=raw_close,
                    adjustment_factor=adjustment_factor,
                )
            )
            if len(batch) >= 10_000:
                store.put_price_bars(batch)
                bars += len(batch)
                batch = []
        if batch:
            store.put_price_bars(batch)
            bars += len(batch)

    return {"securities": securities, "bars": bars}


def sector_benchmarks(db_path: str | Path) -> dict[str, str]:
    """Map MDE canonical sectors to a reference ETF symbol.

    SECTOR_ETF wins; INDUSTRY_ETF is the fallback for canonical sectors
    without a sector ETF (Industrial Services, Transportation, Electronic
    Technology, Non-Energy Minerals, Consumer Durables, Retail Trade).
    """
    try:
        with closing(sqlite3.connect(Path(db_path).resolve().as_uri() + "?mode=ro", uri=True)) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT symbol, canonical_sector FROM reference_instruments "
                "WHERE reference_type IN ('SECTOR_ETF', 'INDUSTRY_ETF') "
                "AND canonical_sector IS NOT NULL "
                "ORDER BY CASE reference_type WHEN 'SECTOR_ETF' THEN 0 ELSE 1 END, symbol"
            )
            mapping: dict[str, str] = {}
            for row in rows:
                sector = str(row["canonical_sector"] or "").strip()
                symbol = str(row["symbol"] or "").strip().upper()
                if sector and symbol and sector not in mapping:
                    mapping[sector] = symbol
            return mapping
    except sqlite3.Error:
        return {}
