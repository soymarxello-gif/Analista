from __future__ import annotations

from dataclasses import dataclass

from .models import DecisionState, SignalEvent

STATE_PRIORITY = (
    DecisionState.TRIGGER_CONFIRMED,
    DecisionState.READY_FOR_NEXT_SESSION,
    DecisionState.LIVE_TRIGGER_PENDING,
    DecisionState.SETUP_DISCOVERED,
    DecisionState.DATA_BLOCKED,
    DecisionState.HARD_VETO,
)


@dataclass(frozen=True)
class SelectionPolicy:
    limit: int = 20
    max_per_sector: int = 4


def rank_key(signal: SignalEvent) -> tuple[int, float, float, str]:
    position = STATE_PRIORITY.index(signal.state) if signal.state in STATE_PRIORITY else len(STATE_PRIORITY)
    sector_score = signal.metadata.get("sector_score")
    sector_rank = float(sector_score) if isinstance(sector_score, (int, float)) else 0.0
    return (position, -float(signal.setup_quality), -sector_rank, signal.symbol)


def select_signals(
    signals: tuple[SignalEvent, ...] | list[SignalEvent],
    policy: SelectionPolicy = SelectionPolicy(),
) -> tuple[SignalEvent, ...]:
    """Return the best `limit` signals, capping sector concentration.

    Presentational only: the institutional store keeps every persisted signal for
    outcomes and walk-forward evaluation. Selection never filters the pipeline.
    """
    if policy.limit <= 0:
        return ()
    ordered = sorted(signals, key=rank_key)
    selected: list[SignalEvent] = []
    per_sector: dict[str, int] = {}
    for signal in ordered:
        sector = str(signal.metadata.get("sector") or "UNKNOWN")
        if policy.max_per_sector > 0 and per_sector.get(sector, 0) >= policy.max_per_sector:
            continue
        selected.append(signal)
        per_sector[sector] = per_sector.get(sector, 0) + 1
        if len(selected) >= policy.limit:
            break
    return tuple(selected)
