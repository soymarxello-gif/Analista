from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from statistics import median

from .features import ema
from .store import InstitutionalStore
from .universe import UniverseSnapshot


@dataclass(frozen=True)
class SectorStrength:
    sector: str
    assets: int
    return_5d_pct: float
    return_21d_pct: float
    breadth_pct: float
    score: float

    def to_dict(self) -> dict[str, object]:
        return {
            "sector": self.sector,
            "assets": self.assets,
            "return_5d_pct": self.return_5d_pct,
            "return_21d_pct": self.return_21d_pct,
            "breadth_pct": self.breadth_pct,
            "score": self.score,
        }


def _percentile_ranks(values: dict[str, float]) -> dict[str, float]:
    ordered = sorted(values, key=lambda name: (values[name], name))
    if len(ordered) == 1:
        return {ordered[0]: 0.5}
    return {name: index / (len(ordered) - 1) for index, name in enumerate(ordered)}


class SectorRotationEngine:
    """Informative sector rotation read over the eligible universe (never filters signals)."""

    VERSION = "sector-rotation-2"
    MIN_ASSETS = 5
    RETURN_SHORT = 5
    RETURN_MEDIUM = 21
    BREADTH_PERIOD = 20

    def evaluate(
        self, store: InstitutionalStore, snapshot: UniverseSnapshot, as_of: datetime
    ) -> tuple[SectorStrength, ...]:
        samples: dict[str, list[tuple[float, float, bool]]] = {}
        for member in snapshot.members:
            sector = member.security.sector
            if not sector:
                continue
            bars = store.bars_as_of(member.security.symbol, as_of)
            closes = [bar.close for bar in bars]
            if len(closes) <= self.RETURN_MEDIUM:
                continue
            ret5 = closes[-1] / closes[-1 - self.RETURN_SHORT] - 1.0
            ret21 = closes[-1] / closes[-1 - self.RETURN_MEDIUM] - 1.0
            above = closes[-1] > ema(closes, self.BREADTH_PERIOD)
            samples.setdefault(sector, []).append((ret5, ret21, above))

        rows: dict[str, tuple[int, float, float, float]] = {}
        for sector, values in samples.items():
            if len(values) < self.MIN_ASSETS:
                continue
            rows[sector] = (
                len(values),
                median(value[0] for value in values) * 100.0,
                median(value[1] for value in values) * 100.0,
                sum(1 for value in values if value[2]) / len(values) * 100.0,
            )
        if not rows:
            return ()
        rank5 = _percentile_ranks({name: row[1] for name, row in rows.items()})
        rank21 = _percentile_ranks({name: row[2] for name, row in rows.items()})
        rotation = [
            SectorStrength(
                sector=name,
                assets=row[0],
                return_5d_pct=round(row[1], 2),
                return_21d_pct=round(row[2], 2),
                breadth_pct=round(row[3], 2),
                score=round(0.30 * rank5[name] + 0.30 * rank21[name] + 0.40 * (row[3] / 100.0), 4),
            )
            for name, row in rows.items()
        ]
        rotation.sort(key=lambda item: (-item.score, item.sector))
        return tuple(rotation)
