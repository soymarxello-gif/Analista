from __future__ import annotations

from datetime import datetime, timedelta, timezone

from institutional.models import AssetType, PriceBar, SecurityRecord
from institutional.regime import MarketRegimeEngine
from institutional.store import InstitutionalStore

NOW = datetime(2026, 7, 21, 20, tzinfo=timezone.utc)


def _bars(symbol: str, slope: float, base: float = 100.0) -> list[PriceBar]:
    rows = []
    for index in range(240):
        session = NOW - timedelta(days=239 - index)
        close = base + index * slope
        rows.append(
            PriceBar(
                symbol, session, close - 0.2, close + 0.8, close - 0.8, close,
                1_000_000, session + timedelta(hours=4), "TEST", "SIP", True,
            )
        )
    return rows


def _store(index_slope: float, vix: float) -> InstitutionalStore:
    store = InstitutionalStore()
    for symbol in ("SPY", "QQQ", "IWM"):
        store.put_security_records([
            SecurityRecord(
                symbol, AssetType.ETF, "ARCA", "USD", True,
                NOW - timedelta(days=500), None, NOW - timedelta(days=500),
                None, None, None, symbol, "TEST",
            )
        ])
        store.put_price_bars(_bars(symbol, index_slope))
    store.put_price_bars(_bars("VIX", 0.0, base=vix))
    return store


def test_regime_unavailable_without_benchmarks():
    regime = MarketRegimeEngine().evaluate(InstitutionalStore(), NOW)
    assert regime.status == "UNAVAILABLE"
    assert regime.risk is None


def test_regime_risk_on_when_indices_above_ema_and_vix_low():
    regime = MarketRegimeEngine().evaluate(_store(0.2, 12.0), NOW)
    assert regime.status == "RISK_ON"
    assert regime.score == 100.0
    assert regime.risk == 0.0


def test_regime_risk_off_when_indices_below_ema_and_vix_high():
    regime = MarketRegimeEngine().evaluate(_store(-0.2, 30.0), NOW)
    assert regime.status == "RISK_OFF"
    assert regime.score == 0.0
    assert "market_regime_risk_off" in regime.reasons
