from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from institutional.indicators import INDICATOR_VERSION, compute_indicators, latest_indicators
from institutional.models import PriceBar

NOW = datetime(2026, 7, 21, 20, tzinfo=timezone.utc)

EXPECTED_COLUMNS = {
    "session", "close", "volume", "dollar_volume",
    "return_1d", "return_5d", "return_21d", "return_63d", "return_126d", "return_252d",
    "sma_20", "sma_50", "sma_150", "sma_200", "ema_20", "rsi_14", "obv",
    "rsi_6", "ema_50", "ema_200",
    "atr_14", "atr_pct_14", "mom_10", "mom_20", "mom_63", "mom_126", "mom_252",
    "rel_volume_20", "range_pct", "close_position_in_range",
    "macd_line", "macd_signal", "macd_hist",
    "stoch_k_14_3_3", "stoch_d_14_3_3", "price_basis",
    "stoch_k_14_3_3", "stoch_d_14_3_3", "price_basis", "adjustment_factor",
}


def _bars(count: int = 260, start: float = 100.0, step: float = 0.1, volume: int = 1_000_000):
    output = []
    for index in range(count):
        session = NOW - timedelta(days=count - index)
        price = start + step * index
        output.append(
            PriceBar(
                symbol="TEST",
                session=session,
                open=price,
                high=price + 1.0,
                low=price - 1.0,
                close=price,
                volume=volume,
                available_at=session + timedelta(hours=17),
                source="TEST",
                feed="MDE",
                adjusted=True,
            )
        )
    return output


def test_compute_indicators_returns_full_set():
    frame = compute_indicators(_bars())
    assert EXPECTED_COLUMNS <= set(frame.columns)
    assert len(frame) == 260
    assert INDICATOR_VERSION


def test_latest_indicators_matches_reference_formulas():
    bars = _bars()
    snapshot = latest_indicators(bars)
    closes = [bar.close for bar in bars]

    assert snapshot["sma_20"] == pytest.approx(sum(closes[-20:]) / 20)
    assert snapshot["sma_200"] == pytest.approx(sum(closes[-200:]) / 200)
    assert snapshot["rsi_14"] == pytest.approx(100.0)
    assert 0.0 <= snapshot["stoch_k_14_3_3"] <= 100.0
    assert snapshot["atr_14"] > 0
    assert snapshot["macd_hist"] == pytest.approx(snapshot["macd_line"] - snapshot["macd_signal"])
    assert snapshot["dollar_volume"] == pytest.approx(bars[-1].close * bars[-1].volume)
    assert snapshot["obv"] == pytest.approx(sum(bar.volume for bar in bars[1:]))
    assert snapshot["price_basis"] == "adjusted_close"


def test_latest_indicators_warmup_is_null_for_long_windows():
    snapshot = latest_indicators(_bars(count=60))
    assert snapshot["sma_200"] is None
    assert snapshot["return_252d"] is None
    assert snapshot["sma_20"] is not None


def test_compute_indicators_rejects_empty_input():
    with pytest.raises(ValueError):
        compute_indicators([])


def test_dollar_volume_uses_raw_close_when_available():
    from dataclasses import replace

    bars = _bars(count=30)
    last = replace(bars[-1], raw_close=50.0, adjustment_factor=2.0)
    bars[-1] = last
    frame = compute_indicators(bars)
    row = frame.iloc[-1]
    assert row["dollar_volume"] == pytest.approx(50.0 * last.volume)
    assert row["adjustment_factor"] == pytest.approx(2.0)


def test_latest_indicators_includes_weekly_macd():
    snapshot = latest_indicators(_bars(count=400))
    assert snapshot["weekly_period_end"] is not None
    assert snapshot["weekly_macd_line"] is not None
    assert snapshot["weekly_macd_hist"] == pytest.approx(
        snapshot["weekly_macd_line"] - snapshot["weekly_macd_signal"]
    )


def test_weekly_macd_is_blank_without_enough_weeks():
    snapshot = latest_indicators(_bars(count=60))
    assert snapshot["weekly_macd_line"] is None


def test_relative_return_aligned_uses_session_dates_when_a_bar_is_missing():
    from institutional.indicators import relative_return_aligned

    asset = _bars(count=30)
    benchmark = _bars(count=30)
    benchmark = benchmark[:-10] + benchmark[-9:]  # hueco intermedio en el benchmark
    assert relative_return_aligned(asset, benchmark, 20) == pytest.approx(0.0)


def test_relative_return_aligned_returns_none_when_benchmark_lacks_end_date():
    from institutional.indicators import relative_return_aligned

    assert relative_return_aligned(_bars(count=30), _bars(count=30)[:-1], 20) is None
