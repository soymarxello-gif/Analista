import pytest

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from institutional.indicators import compute_indicators
from institutional.models import PriceBar
from institutional.setups import assess_setup

NOW = datetime(2026, 7, 21, 20, tzinfo=timezone.utc)


def _bars(closes: list[float]) -> list[PriceBar]:
    rows = []
    for index, close in enumerate(closes):
        session = NOW - timedelta(days=len(closes) - 1 - index)
        rows.append(
            PriceBar(
                "AAA", session, close, close + 0.5, close - 0.5, close,
                1_000_000, session + timedelta(hours=4), "TEST", "SIP", True,
            )
        )
    return rows


def test_breakout_requires_relative_volume_of_at_least_one():
    bars = _bars([100.0] * 20 + [101.5])
    low = assess_setup(bars, relative_volume20=0.9, ema20=100.0, ema50=100.0)
    assert low.breakout is False
    high = assess_setup(bars, relative_volume20=1.0, ema20=100.0, ema50=100.0)
    assert high.breakout is True
    assert high.setup_type == "BREAKOUT"


def test_reclaim_is_a_true_cross_with_volume():
    bars = _bars([120.0] + [95.0] * 19 + [103.0])
    without_volume = assess_setup(bars, relative_volume20=0.9, ema20=99.0, ema50=98.0)
    assert without_volume.reclaim is False
    assert without_volume.setup_type == "NO_VALID_SETUP"
    with_volume = assess_setup(bars, relative_volume20=1.0, ema20=99.0, ema50=98.0)
    assert with_volume.reclaim is True
    assert with_volume.setup_type == "MOMENTUM_RECLAIM"


def test_volatility_contraction_flags_compression():
    rows = []
    for index in range(21):
        session = NOW - timedelta(days=20 - index)
        spread = 2.0 if index < 16 else 0.2
        rows.append(
            PriceBar(
                "AAA", session, 100.0, 100.0 + spread, 100.0 - spread, 100.0,
                1_000_000, session + timedelta(hours=4), "TEST", "SIP", True,
            )
        )
    assessment = assess_setup(rows, relative_volume20=1.0, ema20=100.0, ema50=100.0)
    assert assessment.compression_ratio <= 0.75
    assert assessment.volatility_contraction is True


def test_extended_from_ema20_is_flagged():
    bars = _bars([100.0] * 20 + [130.0])
    assessment = assess_setup(bars, relative_volume20=1.0, ema20=100.0, ema50=99.0)
    assert assessment.extension_atr14 > 2.5
    assert assessment.extended is True
    assert "extended_from_ema20" in assessment.reasons


def test_setup_atr_matches_indicator_atr():
    bars = _bars([100.0 + index * 0.5 for index in range(30)])
    assessment = assess_setup(bars, relative_volume20=1.0, ema20=100.0, ema50=99.0)
    frame = compute_indicators(bars)
    assert assessment.atr14 == pytest.approx(float(frame.iloc[-1]["atr_14"]))
