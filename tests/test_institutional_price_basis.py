from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from institutional.market_data_engine import _ohlc
from institutional.models import PriceBar
from institutional.store import InstitutionalStore

NOW = datetime(2026, 7, 21, 20, tzinfo=timezone.utc)


def _row(values):
    keys = ("open", "high", "low", "close", "adjusted_close")
    return dict(zip(keys, values))


def test_ohlc_returns_raw_close_and_adjustment_factor():
    open_, high_, low_, close_, adjusted, raw_close, factor = _ohlc(
        _row((100.0, 110.0, 90.0, 100.0, 50.0))
    )
    assert adjusted is True
    assert raw_close == 100.0
    assert factor == pytest.approx(0.5)
    assert close_ == pytest.approx(50.0)
    assert high_ == pytest.approx(55.0)
    assert open_ == pytest.approx(50.0)
    assert low_ == pytest.approx(45.0)


def test_ohlc_falls_back_to_raw_close_without_adjusted_close():
    open_, high_, low_, close_, adjusted, raw_close, factor = _ohlc(
        _row((100.0, 110.0, 90.0, 100.0, None))
    )
    assert adjusted is False
    assert raw_close == 100.0
    assert factor == pytest.approx(1.0)
    assert close_ == 100.0
    assert high_ == 110.0


def test_store_roundtrips_raw_close_and_adjustment_factor():
    store = InstitutionalStore()
    bar = PriceBar(
        "TEST",
        NOW,
        50.0,
        55.0,
        45.0,
        50.0,
        1_000_000,
        NOW + timedelta(hours=4),
        "MARKET_DATA_ENGINE",
        "MDE",
        True,
        raw_close=100.0,
        adjustment_factor=0.5,
    )
    store.put_price_bars([bar])
    loaded = store.bars_as_of("TEST", NOW + timedelta(days=1))
    assert len(loaded) == 1
    assert loaded[0].raw_close == 100.0
    assert loaded[0].adjustment_factor == 0.5
    store.close()
