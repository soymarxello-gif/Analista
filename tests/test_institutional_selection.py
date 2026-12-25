from __future__ import annotations

from datetime import datetime, timezone

from institutional.models import DecisionState, SignalEvent
from institutional.selection import SelectionPolicy, select_signals

NOW = datetime(2026, 7, 21, 20, tzinfo=timezone.utc)


def _signal(symbol: str, sector: str, state: DecisionState, quality: float) -> SignalEvent:
    return SignalEvent(
        signal_id=symbol, symbol=symbol, decision_time=NOW, available_at=NOW,
        setup_type="BREAKOUT", state=state, setup_quality=quality, data_confidence=100.0,
        regime_risk=10.0, execution_readiness=60.0, trigger_price=105.0, stop_price=100.0,
        target_price=110.0, maximum_entry=106.0, expiration_sessions=5, model_version="test",
        configuration_hash="cfg", universe_snapshot_hash="uni", feature_hash="feat",
        metadata={"sector": sector},
    )


def test_select_signals_prefers_ready_and_caps_per_sector():
    signals = [
        _signal("AAA", "Tech", DecisionState.READY_FOR_NEXT_SESSION, 90.0),
        _signal("BBB", "Tech", DecisionState.READY_FOR_NEXT_SESSION, 85.0),
        _signal("CCC", "Tech", DecisionState.READY_FOR_NEXT_SESSION, 84.0),
        _signal("DDD", "Tech", DecisionState.READY_FOR_NEXT_SESSION, 83.0),
        _signal("EEE", "Tech", DecisionState.READY_FOR_NEXT_SESSION, 82.0),
        _signal("FFF", "Energy", DecisionState.DATA_BLOCKED, 99.0),
    ]
    selected = select_signals(signals, SelectionPolicy(limit=20, max_per_sector=4))
    symbols = [signal.symbol for signal in selected]
    assert symbols[:4] == ["AAA", "BBB", "CCC", "DDD"]
    assert "EEE" not in symbols
    assert symbols[-1] == "FFF"


def test_select_signals_respects_limit():
    signals = [
        _signal(f"S{i:02d}", f"Sector{i % 5}", DecisionState.READY_FOR_NEXT_SESSION, 90.0 - i)
        for i in range(30)
    ]
    selected = select_signals(signals, SelectionPolicy(limit=20, max_per_sector=4))
    assert len(selected) == 20
    assert selected[0].symbol == "S00"


def test_select_signals_returns_empty_for_non_positive_limit():
    signals = [_signal("AAA", "Tech", DecisionState.READY_FOR_NEXT_SESSION, 90.0)]
    assert select_signals(signals, SelectionPolicy(limit=0)) == ()
