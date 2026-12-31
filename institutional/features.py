from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from math import isfinite

from .indicators import (
    calendar_weekly_closes,
    compute_indicators,
    ema,
    relative_return,
    relative_return_aligned,
    weekly_trend,
)
from .models import PriceBar

__all__ = [
    "DiscoveryEngine",
    "DiscoveryFeatures",
    "calendar_weekly_closes",
    "ema",
    "relative_return",
    "relative_return_aligned",
    "weekly_trend",
]


@dataclass(frozen=True)
class DiscoveryFeatures:
    symbol: str
    as_of: datetime
    close: float
    rsi6: float
    rsi14: float
    ema20: float
    ema50: float
    ema200: float
    relative_volume20: float
    weekly_trend: str
    market_rs20_pct: float | None
    sector_rs20_pct: float | None
    eligible: bool
    reasons: tuple[str, ...]
    feature_hash: str
    market_rs63_pct: float | None = None
    sector_rs63_pct: float | None = None


class DiscoveryEngine:
    VERSION = "technical-discovery-2"

    def evaluate(
        self,
        symbol: str,
        bars: list[PriceBar],
        as_of: datetime,
        *,
        market_bars: list[PriceBar] | None = None,
        sector_bars: list[PriceBar] | None = None,
    ) -> DiscoveryFeatures:
        if len(bars) < 220:
            raise ValueError("at least 220 point-in-time bars are required")
        closes = [bar.close for bar in bars]
        last = compute_indicators(bars).iloc[-1]
        rsi6 = float(last["rsi_6"])
        rsi14 = float(last["rsi_14"])
        ema20 = float(last["ema_20"])
        ema50 = float(last["ema_50"])
        ema200 = float(last["ema_200"])
        relative_volume = float(last["rel_volume_20"])
        trend = weekly_trend(bars)

        reasons: list[str] = []
        if not 25.0 <= rsi14 <= 65.0:
            reasons.append("rsi14_outside_25_65")
        if rsi6 <= rsi14:
            reasons.append("rsi6_not_above_rsi14")
        if trend == "DOWN":
            reasons.append("weekly_downtrend_context")

        market_closes = [bar.close for bar in market_bars or []]
        sector_closes = [bar.close for bar in sector_bars or []]
        market_rs = relative_return_aligned(bars, market_bars or [], 20)
        sector_rs = relative_return_aligned(bars, sector_bars or [], 20)
        market_rs63 = relative_return_aligned(bars, market_bars or [], 63)
        sector_rs63 = relative_return_aligned(bars, sector_bars or [], 63)

        numeric = [rsi6, rsi14, relative_volume, closes[-1], ema20, ema50, ema200]
        if not all(isfinite(value) for value in numeric):
            raise ValueError("non-finite discovery feature")

        canonical = "|".join(
            [
                self.VERSION,
                symbol.upper(),
                as_of.isoformat(),
                f"{closes[-1]:.8f}",
                f"{rsi6:.8f}",
                f"{rsi14:.8f}",
                f"{relative_volume:.8f}",
                trend,
                "NONE" if market_rs63 is None else f"{market_rs63:.8f}",
                "NONE" if sector_rs63 is None else f"{sector_rs63:.8f}",
            ]
        )
        return DiscoveryFeatures(
            symbol=symbol.upper(),
            as_of=as_of,
            close=closes[-1],
            rsi6=rsi6,
            rsi14=rsi14,
            ema20=ema20,
            ema50=ema50,
            ema200=ema200,
            relative_volume20=relative_volume,
            weekly_trend=trend,
            market_rs20_pct=market_rs,
            sector_rs20_pct=sector_rs,
            market_rs63_pct=market_rs63,
            sector_rs63_pct=sector_rs63,
            eligible=not any(
                reason in reasons for reason in ("rsi14_outside_25_65", "rsi6_not_above_rsi14")
            ),
            reasons=tuple(reasons),
            feature_hash=sha256(canonical.encode()).hexdigest(),
        )
