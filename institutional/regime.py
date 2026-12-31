from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone

from .features import ema
from .store import InstitutionalStore


@dataclass(frozen=True)
class MarketRegime:
    status: str
    score: float
    components: dict[str, bool] = field(default_factory=dict)
    diagnostics: dict[str, float | str | None] = field(default_factory=dict)
    reasons: tuple[str, ...] = ()

    @property
    def risk(self) -> float | None:
        if self.status == "UNAVAILABLE":
            return None
        return round(100.0 - self.score, 2)

    def to_dict(self) -> dict[str, object]:
        return {
            "engine_version": MarketRegimeEngine.VERSION,
            "status": self.status,
            "score": self.score,
            "risk": self.risk,
            "components": dict(self.components),
            "diagnostics": dict(self.diagnostics),
            "reasons": list(self.reasons),
        }


class MarketRegimeEngine:
    """Informative market regime read; it never filters or blocks signals."""

    VERSION = "market-regime-1"
    INDEX_SYMBOLS = ("SPY", "QQQ", "IWM")
    VIX_SYMBOLS = ("VIX", "^VIX")
    RISK_ON_MIN = 70.0
    NEUTRAL_MIN = 40.0
    VIX_HIGH = 25.0
    VIX_LOW = 16.0
    CONTEXT_VIX_SOURCE = "FRED_ALFRED"
    CONTEXT_VIX_SERIES = "VIXCLS"
    CONTEXT_VIX_MAX_AGE_DAYS = 5

    def evaluate(self, store: InstitutionalStore, as_of: datetime) -> MarketRegime:
        components: dict[str, bool] = {}
        diagnostics: dict[str, float | None] = {}
        weights: dict[str, float] = {}
        reasons: list[str] = []

        for symbol in self.INDEX_SYMBOLS:
            bars = store.bars_as_of(symbol, as_of)
            closes = [bar.close for bar in bars]
            key = symbol.lower()
            if len(closes) < 50:
                reasons.append(f"{key}_history_unavailable")
                continue
            diagnostics[f"{key}_close"] = round(closes[-1], 2)
            ema50 = ema(closes, 50)
            diagnostics[f"{key}_ema50"] = round(ema50, 2)
            components[f"{key}_above_ema50"] = closes[-1] > ema50
            weights[f"{key}_above_ema50"] = 1.0
            if len(closes) >= 200:
                ema200 = ema(closes, 200)
                diagnostics[f"{key}_ema200"] = round(ema200, 2)
                components[f"{key}_above_ema200"] = closes[-1] > ema200
                weights[f"{key}_above_ema200"] = 1.0

        if "spy_above_ema50" not in components:
            return MarketRegime(
                "UNAVAILABLE", 0.0, components, diagnostics, ("spy_benchmark_unavailable",)
            )

        vix: float | None = None
        vix_source: str | None = None
        for symbol in self.VIX_SYMBOLS:
            vix_bars = store.bars_as_of(symbol, as_of)
            if vix_bars:
                vix = float(vix_bars[-1].close)
                vix_source = f"bars:{symbol}"
                break
        if vix is None:
            vix = self._fred_vix(store, as_of)
            if vix is not None:
                vix_source = f"{self.CONTEXT_VIX_SOURCE}:{self.CONTEXT_VIX_SERIES}"
        if vix is not None:
            diagnostics["vix"] = round(vix, 2)
            diagnostics["vix_source"] = vix_source
            components["vix_below_high"] = vix < self.VIX_HIGH
            weights["vix_below_high"] = 1.0
            components["vix_below_low"] = vix < self.VIX_LOW
            weights["vix_below_low"] = 1.0
        else:
            reasons.append("vix_unavailable")

        available = sum(weights.values())
        earned = sum(weight for name, weight in weights.items() if components.get(name))
        score = round(100.0 * earned / available, 2) if available else 0.0
        if score >= self.RISK_ON_MIN:
            status = "RISK_ON"
        elif score >= self.NEUTRAL_MIN:
            status = "NEUTRAL"
        else:
            status = "RISK_OFF"
            reasons.append("market_regime_risk_off")
        return MarketRegime(status, score, components, diagnostics, tuple(reasons))


    def _fred_vix(self, store: InstitutionalStore, as_of: datetime) -> float | None:
        """Point-in-time VIX fallback from the FRED VIXCLS context observation."""
        observations = [
            item
            for item in store.context_as_of(as_of, source=self.CONTEXT_VIX_SOURCE)
            if item.get("series") == self.CONTEXT_VIX_SERIES
        ]
        if not observations:
            return None
        latest = max(observations, key=lambda item: str(item.get("event_time", "")))
        try:
            observed = datetime.fromisoformat(str(latest.get("event_time")))
        except ValueError:
            return None
        if observed.tzinfo is None:
            observed = observed.replace(tzinfo=timezone.utc)
        if (as_of - observed).days > self.CONTEXT_VIX_MAX_AGE_DAYS:
            return None
        payload = latest.get("payload") or {}
        try:
            return float(payload.get("value"))
        except (TypeError, ValueError):
            return None
