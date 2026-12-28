from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
from math import isfinite
from uuid import NAMESPACE_URL, uuid5

from .decision import DecisionEngine, DecisionInput
from .features import DiscoveryEngine, DiscoveryFeatures, ema
from .indicators import INDICATOR_VERSION, latest_indicators
from .models import DataStatus, PriceBar, SignalEvent
from .outcomes import OutcomeEvaluator
from .regime import MarketRegime, MarketRegimeEngine
from .sector_rotation import SectorRotationEngine, SectorStrength
from .setups import assess_setup
from .source_adapters import validate_market_feed
from .store import InstitutionalStore
from .universe import UniverseBuilder, UniverseSnapshot, policy_from_config
from .walkforward import ResearchObservation, RollingWalkForward


def _r2(value: float | None) -> float | None:
    return None if value is None else round(float(value), 2)


def _r2_metadata(metadata: dict[str, object]) -> dict[str, object]:
    return {key: (round(value, 2) if isinstance(value, float) else value) for key, value in metadata.items()}


@dataclass(frozen=True)
class RunResult:
    run_id: str
    started_at: datetime
    finished_at: datetime
    status: str
    universe_count: int
    discovery_count: int
    signal_count: int
    outcome_count: int
    promotion_eligible: bool
    promotion_reasons: tuple[str, ...]
    funnel: dict[str, int]
    signals: tuple[SignalEvent, ...]
    errors: tuple[dict[str, str], ...]
    configuration_hash: str
    universe_hash: str
    market_regime: dict[str, object] = field(default_factory=dict)
    sector_rotation: tuple[dict[str, object], ...] = ()

    def to_dict(self) -> dict[str, object]:
        return {
            **asdict(self),
            "started_at": self.started_at.isoformat(),
            "finished_at": self.finished_at.isoformat(),
            "signals": [serialize_signal(signal) for signal in self.signals],
        }


def serialize_signal(signal: SignalEvent) -> dict[str, object]:
    return {
        **asdict(signal),
        "decision_time": signal.decision_time.isoformat(),
        "available_at": signal.available_at.isoformat(),
        "state": signal.state.value,
        "reasons": list(signal.reasons),
        "hard_vetoes": list(signal.hard_vetoes),
    }


def discovery_candidates(
    store: InstitutionalStore,
    as_of: datetime,
    *,
    configuration: dict[str, object] | None = None,
) -> list[str]:
    """Tickers that pass discovery on the primary (MDE) store, before the Alpaca SIP refresh."""
    snapshot = UniverseBuilder(store, policy_from_config(configuration)).build(as_of)
    discovery = DiscoveryEngine()
    candidates: list[str] = []
    for member in snapshot.members:
        bars = store.bars_as_of(member.security.symbol, as_of)
        try:
            features = discovery.evaluate(member.security.symbol, bars, as_of)
        except ValueError:
            continue
        if features.eligible:
            candidates.append(member.security.symbol)
    return candidates


class InstitutionalRuntime:
    """The only production scan path: point-in-time store -> discovery -> decision -> signal."""

    VERSION = "institutional-runtime-2-technical-selection"

    def __init__(
        self,
        store: InstitutionalStore,
        *,
        configuration: dict[str, object] | None = None,
        universe_builder: UniverseBuilder | None = None,
    ) -> None:
        self.store = store
        self.configuration = configuration or {}
        self.universe_builder = universe_builder or UniverseBuilder(store, policy_from_config(configuration))
        self.discovery = DiscoveryEngine()
        self.decision = DecisionEngine()

    def run(self, as_of: datetime | None = None) -> RunResult:
        started = datetime.now(timezone.utc)
        as_of = (as_of or started).astimezone(timezone.utc)
        snapshot = self.universe_builder.build(as_of)
        regime = MarketRegimeEngine().evaluate(self.store, as_of)
        rotation = SectorRotationEngine().evaluate(self.store, snapshot, as_of)
        rotation_by_sector = {item.sector: item for item in rotation}
        configuration_hash = self._hash(self.configuration)
        universe_hash = self._universe_hash(snapshot)
        run_id = f"{as_of:%Y%m%dT%H%M%SZ}-{universe_hash[:10]}"
        market_bars = self.store.bars_as_of("SPY", as_of)
        funnel = dict(snapshot.funnel)
        funnel.update({"discovery_evaluated": 0, "canonical_filter_passed": 0, "signals_persisted": 0})
        signals: list[SignalEvent] = []
        errors: list[dict[str, str]] = []

        for member in snapshot.members:
            symbol = member.security.symbol
            try:
                bars = self.store.bars_as_of(symbol, as_of)
                sector_bars = self._sector_bars(member.security.sector, as_of)
                features = self.discovery.evaluate(
                    symbol, bars, as_of, market_bars=market_bars, sector_bars=sector_bars
                )
                funnel["discovery_evaluated"] += 1
                if not features.eligible:
                    for reason in features.reasons:
                        funnel[f"discovery_{reason}"] = funnel.get(f"discovery_{reason}", 0) + 1
                    continue
                funnel["canonical_filter_passed"] += 1
                signal = self._signal(
                    member.security.sector,
                    member.warnings,
                    bars,
                    features,
                    regime,
                    rotation_by_sector.get(member.security.sector or ""),
                    as_of,
                    configuration_hash,
                    universe_hash,
                )
                self.store.put_signal(signal)
                if signal.setup_type == "NO_VALID_SETUP":
                    funnel["setup_no_valid_setup"] = funnel.get("setup_no_valid_setup", 0) + 1
                signals.append(signal)
                funnel["signals_persisted"] += 1
            except (ValueError, ArithmeticError) as exc:
                errors.append({"symbol": symbol, "error": str(exc)})
                funnel["discovery_error"] = funnel.get("discovery_error", 0) + 1

        status = "COMPLETED" if snapshot.members else "DATA_BLOCKED_EMPTY_UNIVERSE"
        if errors and signals:
            status = "COMPLETED_WITH_ERRORS"
        finished = datetime.now(timezone.utc)
        outcomes = OutcomeEvaluator(self.store).evaluate_all()
        outcome_by_id = {outcome.signal_id: outcome for outcome in outcomes}
        observations = []
        for signal in self.store.signals():
            outcome = outcome_by_id.get(signal.signal_id)
            observations.append(
                ResearchObservation(
                    observation_id=signal.signal_id,
                    decision_time=signal.decision_time,
                    setup_type=signal.setup_type,
                    regime=str(signal.metadata.get("regime_status") or "UNKNOWN"),
                    sector=str(signal.metadata.get("sector") or "UNKNOWN"),
                    return_r=outcome.return_r if outcome else None,
                    activated=bool(outcome and outcome.triggered),
                    p0_valid=not signal.hard_vetoes,
                )
            )
        walk_forward = RollingWalkForward().evaluate(observations)
        payload = {
            "runtime_version": self.VERSION,
            "as_of": as_of.isoformat(),
            "market_regime": regime.to_dict(),
            "sector_rotation": [item.to_dict() for item in rotation],
            "funnel": funnel,
            "errors": errors,
            "store_counts": self.store.table_counts(),
            "outcomes_evaluated": len(outcomes),
            "walk_forward_eligible": walk_forward.eligible_for_promotion,
            "walk_forward_reasons": list(walk_forward.reasons),
            "walk_forward_oos_closed": walk_forward.metrics.closed,
        }
        self.store.record_shadow_run(
            run_id, started, configuration_hash, universe_hash, len(signals), status, payload
        )
        return RunResult(
            run_id=run_id,
            started_at=started,
            finished_at=finished,
            status=status,
            universe_count=len(snapshot.members),
            discovery_count=funnel["discovery_evaluated"],
            signal_count=len(signals),
            outcome_count=len(outcomes),
            promotion_eligible=walk_forward.eligible_for_promotion,
            promotion_reasons=walk_forward.reasons,
            funnel=funnel,
            signals=tuple(signals),
            errors=tuple(errors),
            configuration_hash=configuration_hash,
            universe_hash=universe_hash,
            market_regime=regime.to_dict(),
            sector_rotation=tuple(item.to_dict() for item in rotation),
        )

    def _signal(
        self,
        sector: str | None,
        eligibility_warnings: tuple[str, ...],
        bars: list[PriceBar],
        features: DiscoveryFeatures,
        regime: MarketRegime,
        sector_strength: SectorStrength | None,
        as_of: datetime,
        configuration_hash: str,
        universe_hash: str,
    ) -> SignalEvent:
        assessment = assess_setup(
            bars,
            relative_volume20=features.relative_volume20,
            ema20=features.ema20,
            ema50=features.ema50,
        )
        atr = assessment.atr14
        prior_resistance = assessment.prior_resistance
        recent_low = min(bar.low for bar in bars[-10:])
        setup_type = assessment.setup_type
        quality = self._setup_quality(
            features,
            assessment.breakout,
            assessment.pullback,
            assessment.volatility_contraction,
            assessment.extended,
            sector_strength.score if sector_strength else None,
        )
        trigger = max(bars[-1].high, prior_resistance) * 1.001
        stop = min(trigger - atr, recent_low)
        if stop <= 0 or stop >= trigger:
            stop = trigger - max(atr, trigger * 0.02)
        risk = trigger - stop
        maximum_entry = trigger + risk * 0.25
        target = trigger + risk * 2.0
        if not all(isfinite(value) and value > 0 for value in (trigger, stop, maximum_entry, target)):
            raise ValueError("invalid non-finite trade geometry")
        feed_grade = validate_market_feed(bars[-1].feed, use_case="RELATIVE_VOLUME")
        data_status = DataStatus.COMPLETE if feed_grade == "EXECUTION_GRADE" else DataStatus.UNAVAILABLE
        closes = [bar.close for bar in bars]
        macd_series = [ema(closes[:index], 12) - ema(closes[:index], 26) for index in range(26, len(closes) + 1)]
        macd_value = macd_series[-1]
        macd_signal = ema(macd_series, 9)
        window = bars[-14:]
        stochastic = 100.0 * (closes[-1] - min(bar.low for bar in window)) / max(
            1e-12, max(bar.high for bar in window) - min(bar.low for bar in window)
        )
        trigger_price = round(trigger, 2)
        stop_price = round(stop, 2)
        if stop_price >= trigger_price:
            stop_price = round(trigger_price - 0.01, 2)
        maximum_entry_price = round(maximum_entry, 2)
        if maximum_entry_price < trigger_price:
            maximum_entry_price = trigger_price
        target_price = round(target, 2)
        if target_price <= maximum_entry_price:
            target_price = round(maximum_entry_price + 0.01, 2)
        extended_rs63 = any(
            value is not None and value > 40.0
            for value in (features.market_rs63_pct, features.sector_rs63_pct)
        )
        decision = self.decision.decide(
            DecisionInput(
                setup_valid=setup_type != "NO_VALID_SETUP",
                setup_quality=quality,
                required_data_statuses=(data_status,),
                market_session_open=False,
                quote_fresh=False,
                trigger_confirmed=False,
                risk_plan_valid=True,
                regime_risk=regime.risk,
            )
        )
        technical_indicators = latest_indicators(bars)
        identity = "|".join((features.symbol, as_of.isoformat(), features.feature_hash, configuration_hash))
        return SignalEvent(
            signal_id=str(uuid5(NAMESPACE_URL, identity)),
            symbol=features.symbol,
            decision_time=as_of,
            available_at=as_of,
            setup_type=setup_type,
            state=decision.state,
            setup_quality=round(quality, 2),
            data_confidence=round(decision.data_confidence, 2),
            regime_risk=decision.regime_risk,
            execution_readiness=round(decision.execution_readiness, 2),
            trigger_price=trigger_price,
            stop_price=stop_price,
            target_price=target_price,
            maximum_entry=maximum_entry_price,
            expiration_sessions=5,
            maximum_holding_sessions=20,
            model_version=f"{self.VERSION}+{self.discovery.VERSION}+{self.decision.VERSION}",
            configuration_hash=configuration_hash,
            universe_snapshot_hash=universe_hash,
            feature_hash=features.feature_hash,
            reasons=tuple(
                dict.fromkeys(
                    (
                        *features.reasons,
                        *decision.reasons,
                        *assessment.reasons,
                        *(("extended_rs63",) if extended_rs63 else ()),
                    )
                )
            ),
            metadata=_r2_metadata({
                "calibration_status": "UNCALIBRATED_RESEARCH_SCORE",
                "sector": sector,
                "close": features.close,
                "rsi6": features.rsi6,
                "rsi14": features.rsi14,
                "ema20": features.ema20,
                "ema50": features.ema50,
                "ema200": features.ema200,
                "relative_volume20": features.relative_volume20,
                "atr14": atr,
                "atr_compression_ratio": assessment.compression_ratio,
                "vcp": assessment.volatility_contraction,
                "extension_atr14": assessment.extension_atr14,
                "extended": assessment.extended,
                "macd": macd_value,
                "macd_signal": macd_signal,
                "stochastic14": stochastic,
                "weekly_trend": features.weekly_trend,
                "market_rs20_pct": features.market_rs20_pct,
                "sector_rs20_pct": features.sector_rs20_pct,
                "market_rs63_pct": features.market_rs63_pct,
                "sector_rs63_pct": features.sector_rs63_pct,
                "rs63_extended": extended_rs63,
                "sector_score": sector_strength.score if sector_strength else None,
                "sector_breadth_pct": sector_strength.breadth_pct if sector_strength else None,
                "sector_return_21d_pct": sector_strength.return_21d_pct if sector_strength else None,
                "sector_return_5d_pct": sector_strength.return_5d_pct if sector_strength else None,
                "feed": bars[-1].feed,
                "feed_grade": feed_grade,
                "regime_status": regime.status,
                "regime_score": regime.score,
                "regime_risk": regime.risk,
                "regime_components": regime.components,
                "regime_diagnostics": regime.diagnostics,
                "regime_reasons": list(regime.reasons),
                "eligibility_warnings": list(eligibility_warnings),
                "indicator_version": INDICATOR_VERSION,
                "technical_indicators": technical_indicators,
            }),
        )

    @staticmethod
    def _setup_quality(
        features: DiscoveryFeatures,
        breakout: bool,
        pullback: bool,
        volatility_contraction: bool = False,
        extended: bool = False,
        sector_score: float | None = None,
    ) -> float:
        score = 45.0
        maximum = 100.0
        score += 15.0 if features.weekly_trend == "UP" else 5.0 if features.weekly_trend == "SIDEWAYS" else 0.0
        if breakout:
            score += 12.0 if features.relative_volume20 >= 1.3 else 8.0
        elif pullback:
            score += 8.0
        else:
            score += 4.0
        if volatility_contraction and (breakout or pullback):
            score += 6.0
        score += min(12.0, max(0.0, (features.relative_volume20 - 0.8) * 15.0))
        score += 8.0 if features.close > features.ema20 > features.ema50 else 0.0
        if extended:
            score -= 8.0
        if features.market_rs20_pct is None:
            maximum -= 8.0
        elif features.market_rs20_pct > 0:
            score += 8.0
        for value in (features.market_rs63_pct, features.sector_rs63_pct):
            if value is None:
                maximum -= 4.0
            elif value > 40.0:
                continue
            elif value >= 5.0:
                score += 4.0
            elif value > 0.0:
                score += 2.0
        if sector_score is None:
            maximum -= 4.0
        elif sector_score >= 0.70:
            score += 4.0
        return round(min(100.0, max(0.0, score) * 100.0 / maximum), 2)
        
    def _sector_bars(self, sector: str | None, as_of: datetime) -> list[PriceBar] | None:
        mapping = self.configuration.get("sector_benchmarks", {})
        if not isinstance(mapping, dict) or not sector:
            return None
        symbol = mapping.get(sector)
        return self.store.bars_as_of(str(symbol), as_of) if symbol else None

    @staticmethod
    def _hash(value: object) -> str:
        return sha256(json.dumps(value, sort_keys=True, default=str, separators=(",", ":")).encode()).hexdigest()

    @staticmethod
    def _universe_hash(snapshot: UniverseSnapshot) -> str:
        canonical = "|".join(member.security.symbol for member in snapshot.members)
        return sha256(canonical.encode()).hexdigest()
