from __future__ import annotations

from datetime import datetime, timedelta, timezone

from institutional.features import DiscoveryEngine
from institutional.models import AssetType, PriceBar, SecurityRecord
from institutional.sector_rotation import SectorRotationEngine
from institutional.store import InstitutionalStore
from institutional.universe import UniverseBuilder

NOW = datetime(2026, 7, 21, 20, tzinfo=timezone.utc)


def _bars(symbol: str, slope: float) -> list[PriceBar]:
    rows = []
    for index in range(240):
        session = NOW - timedelta(days=239 - index)
        close = 100.0 + index * slope
        rows.append(
            PriceBar(
                symbol, session, close, close + 0.5, close - 0.5, close,
                1_000_000, session + timedelta(hours=4), "TEST", "SIP", True,
            )
        )
    return rows


def _store() -> InstitutionalStore:
    store = InstitutionalStore()
    for sector, slope in (("Tech", 0.4), ("Energy", -0.05)):
        for suffix in ("A", "B", "C", "D", "E"):
            symbol = f"{sector[:3].upper()}{suffix}"
            store.put_security_records([
                SecurityRecord(
                    symbol, AssetType.COMMON_STOCK, "NASDAQ", "USD", True,
                    NOW - timedelta(days=500), None, NOW - timedelta(days=500),
                    5_000_000_000, sector, sector, symbol, "TEST",
                )
            ])
            store.put_price_bars(_bars(symbol, slope))
    return store


def test_sector_rotation_ranks_leading_sector_first():
    store = _store()
    snapshot = UniverseBuilder(store).build(NOW)
    rotation = SectorRotationEngine().evaluate(store, snapshot, NOW)
    assert [item.sector for item in rotation][0] == "Tech"
    assert rotation[0].breadth_pct == 100.0
    assert rotation[0].return_21d_pct > 0
    assert rotation[0].score > rotation[-1].score


def test_discovery_computes_20_and_63_session_relative_strength():
    features = DiscoveryEngine().evaluate(
        "AAA",
        _bars("AAA", 0.05),
        NOW,
        market_bars=_bars("SPY", 0.02),
        sector_bars=_bars("XLK", 0.03),
    )
    assert features.market_rs20_pct is not None and features.market_rs20_pct > 0
    assert features.market_rs63_pct is not None and features.market_rs63_pct > 0
    assert features.sector_rs63_pct is not None and features.sector_rs63_pct > 0
