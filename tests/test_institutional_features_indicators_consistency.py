from __future__ import annotations

from datetime import datetime, timedelta, timezone

from institutional.features import (
    DiscoveryEngine,
    calendar_weekly_closes,
    ema,
    relative_return,
    weekly_trend,
)
from institutional.indicators import (
    calendar_weekly_closes as indicator_weekly_closes,
    compute_indicators,
    ema as indicator_ema,
    relative_return as indicator_relative_return,
    weekly_trend as indicator_weekly_trend,
)
from institutional.models import PriceBar

NOW = datetime(2026, 7, 21, 20, tzinfo=timezone.utc)


def _bars(count: int = 240) -> list[PriceBar]:
    rows = []
    for index in range(count):
        session = NOW - timedelta(days=count - 1 - index)
        close = 100.0 + index * 0.03 + ((index % 10) - 5) * 0.4
        rows.append(
            PriceBar(
                "AAA",
                session,
                close - 0.3,
                close + 0.8,
                close - 0.8,
                close,
                1_000_000 + index * 1000,
                session + timedelta(hours=4),
                "TEST",
                "SIP",
                True,
            )
        )
    return rows


def test_features_are_computed_from_the_indicator_engine() -> None:
    bars = _bars()
    features = DiscoveryEngine().evaluate("AAA", bars, NOW)
    last = compute_indicators(bars).iloc[-1]
    assert features.rsi6 == float(last["rsi_6"])
    assert features.rsi14 == float(last["rsi_14"])
    assert features.ema20 == float(last["ema_20"])
    assert features.ema50 == float(last["ema_50"])
    assert features.ema200 == float(last["ema_200"])
    assert features.relative_volume20 == float(last["rel_volume_20"])
    assert features.close == float(last["close"])
    assert features.weekly_trend == weekly_trend(bars)


def test_feature_helpers_are_the_indicator_implementations() -> None:
    assert ema is indicator_ema
    assert calendar_weekly_closes is indicator_weekly_closes
    assert weekly_trend is indicator_weekly_trend
    assert relative_return is indicator_relative_return
