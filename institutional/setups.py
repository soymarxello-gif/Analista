from __future__ import annotations

from dataclasses import dataclass

from .features import ema
from .models import PriceBar

BREAKOUT_TOLERANCE = 0.995
BREAKOUT_MIN_RVOL = 1.0
RECLAIM_MIN_RVOL = 1.0
PULLBACK_MAX_ATR = 1.0
VCP_MAX_COMPRESSION = 0.75
EXTENSION_MAX_ATR = 2.5


@dataclass(frozen=True)
class SetupAssessment:
    setup_type: str
    breakout: bool
    pullback: bool
    reclaim: bool
    volatility_contraction: bool
    extended: bool
    compression_ratio: float
    extension_atr14: float
    relative_volume: float
    prior_resistance: float
    atr14: float
    reasons: tuple[str, ...] = ()


def average_true_range(bars: list[PriceBar], period: int) -> float:
    if len(bars) < period + 1:
        raise ValueError(f"at least {period + 1} bars required")
    window = bars[-(period + 1):]
    ranges = [
        max(bar.high - bar.low, abs(bar.high - previous.close), abs(bar.low - previous.close))
        for previous, bar in zip(window, window[1:])
    ]
    return sum(ranges) / period


def assess_setup(
    bars: list[PriceBar],
    *,
    relative_volume20: float,
    ema20: float,
    ema50: float,
) -> SetupAssessment:
    if len(bars) < 21:
        raise ValueError("at least 21 bars required")
    prior_resistance = max(bar.high for bar in bars[-21:-1])
    atr14 = average_true_range(bars, 14)
    atr5 = average_true_range(bars, 5)
    atr20 = average_true_range(bars, 20)
    compression_ratio = atr5 / atr20 if atr20 > 0 else 1.0
    volatility_contraction = compression_ratio <= VCP_MAX_COMPRESSION

    close = bars[-1].close
    previous_close = bars[-2].close
    previous_ema20 = ema([bar.close for bar in bars[:-1]], 20)
    extension_atr14 = (close - ema20) / atr14 if atr14 > 0 else 0.0
    extended = extension_atr14 > EXTENSION_MAX_ATR

    breakout = close >= prior_resistance * BREAKOUT_TOLERANCE and relative_volume20 >= BREAKOUT_MIN_RVOL
    pullback = (
        close > ema50
        and ema20 > ema50
        and abs(close - ema20) <= PULLBACK_MAX_ATR * atr14
    )
    reclaim = (
        previous_close <= previous_ema20
        and close > ema20
        and relative_volume20 >= RECLAIM_MIN_RVOL
    )
    if breakout:
        setup_type = "BREAKOUT"
    elif pullback:
        setup_type = "PULLBACK"
    elif reclaim:
        setup_type = "MOMENTUM_RECLAIM"
    else:
        setup_type = "NO_VALID_SETUP"
    reasons: tuple[str, ...] = ("extended_from_ema20",) if extended else ()
    return SetupAssessment(
        setup_type=setup_type,
        breakout=breakout,
        pullback=pullback,
        reclaim=reclaim,
        volatility_contraction=volatility_contraction,
        extended=extended,
        compression_ratio=round(compression_ratio, 4),
        extension_atr14=round(extension_atr14, 4),
        relative_volume=relative_volume20,
        prior_resistance=prior_resistance,
        atr14=atr14,
        reasons=reasons,
    )
