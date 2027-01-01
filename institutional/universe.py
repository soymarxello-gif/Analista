from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time

import pandas as pd

from engine.market_clock import NEW_YORK_TZ, XNYS, session_close

from .models import AssetType, SecurityRecord
from .store import InstitutionalStore


@dataclass(frozen=True)
class UniversePolicy:
    minimum_price_usd: float = 10.0
    minimum_stock_market_cap_usd: float = 2_500_000_000.0
    minimum_average_dollar_volume_20d: float = 20_000_000.0
    minimum_history_sessions: int = 220
    maximum_latest_bar_age_days: int = 10
    allowed_exchanges: frozenset[str] = frozenset({"NASDAQ", "NYSE", "AMEX", "ARCA", "NYSEARCA", "BATS"})
    allowed_asset_types: frozenset[AssetType] = frozenset({AssetType.COMMON_STOCK, AssetType.ETF})
    allowed_currencies: frozenset[str] = frozenset({"USD"})
    excluded_name_contains: frozenset[tuple[str, ...]] = frozenset()


@dataclass(frozen=True)
class UniverseMember:
    security: SecurityRecord
    latest_price: float
    average_dollar_volume_20d: float
    history_sessions: int
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class UniverseExclusion:
    symbol: str
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class UniverseSnapshot:
    as_of: datetime
    members: tuple[UniverseMember, ...]
    exclusions: tuple[UniverseExclusion, ...]

    @property
    def funnel(self) -> dict[str, int]:
        counts: dict[str, int] = {"eligible": len(self.members), "excluded": len(self.exclusions)}
        for exclusion in self.exclusions:
            for reason in exclusion.reasons:
                counts[reason] = counts.get(reason, 0) + 1
        return counts


def expected_latest_session(as_of: datetime) -> date:
    """Latest XNYS session whose daily bar is available in the MDE publication.

    MDE sets each bar's available_at to 17:00 ET of its session
    (institutional/market_data_engine._available_at), so before that the
    previous session is the expected one.
    """
    local_date = as_of.astimezone(NEW_YORK_TZ).date()
    stamp = pd.Timestamp(local_date)
    if XNYS.is_session(stamp):
        available = datetime.combine(local_date, time(17, 0), tzinfo=NEW_YORK_TZ)
        if as_of >= available:
            return local_date
        return XNYS.previous_session(stamp).date()
    return XNYS.date_to_session(stamp, direction="previous").date()


def policy_from_config(config: dict[str, object] | None = None) -> UniversePolicy:
    """Build the universe policy from config.yaml (safe defaults when absent)."""
    settings = config if isinstance(config, dict) else {}
    filters = settings.get("filters")
    filters = filters if isinstance(filters, dict) else {}
    engine = settings.get("institutional_engine")
    engine = engine if isinstance(engine, dict) else {}
    universe = settings.get("universe")
    universe = universe if isinstance(universe, dict) else {}

    def _number(source: dict[str, object], key: str, default: float) -> float:
        try:
            return float(source.get(key, default))
        except (TypeError, ValueError):
            return default

    try:
        history = int(engine.get("required_history_sessions", 220))
    except (TypeError, ValueError):
        history = 220
    excluded_names = frozenset(
        tuple(re.findall(r"[a-z0-9]+", str(item).casefold()))
        for item in (universe.get("exclude_name_contains") or [])
        if str(item).strip()
    )
    return UniversePolicy(
        minimum_price_usd=_number(filters, "min_price", 10.0),
        minimum_stock_market_cap_usd=_number(filters, "min_market_cap_usd", 2_500_000_000.0),
        minimum_history_sessions=history,
        excluded_name_contains=excluded_names,
    )


class UniverseBuilder:
    """Builds the full eligible universe; it never applies an arbitrary top-N cap."""

    VERSION = "full-universe-point-in-time-1"

    def __init__(self, store: InstitutionalStore, policy: UniversePolicy = UniversePolicy()) -> None:
        self.store = store
        self.policy = policy

    def build(self, as_of: datetime) -> UniverseSnapshot:
        members: list[UniverseMember] = []
        exclusions: list[UniverseExclusion] = []
        expected_session = expected_latest_session(as_of)
        for security in self.store.securities_as_of(as_of):
            reasons = self._security_reasons(security)
            warnings = self._security_warnings(security)
            bars = self.store.bars_as_of(security.symbol, as_of)
            if len(bars) < self.policy.minimum_history_sessions:
                reasons.append("insufficient_history")
            latest_price = bars[-1].close if bars else 0.0
            if bars and (
                bars[-1].session.astimezone(NEW_YORK_TZ).date() < expected_session
                or (as_of.date() - bars[-1].session.date()).days > self.policy.maximum_latest_bar_age_days
            ):
                reasons.append("stale_price_history")
            if latest_price < self.policy.minimum_price_usd:
                reasons.append("price_below_minimum")
            recent = bars[-20:]
            adv = sum(bar.close * bar.volume for bar in recent) / len(recent) if recent else 0.0
            if adv < self.policy.minimum_average_dollar_volume_20d:
                reasons.append("dollar_volume_below_minimum")
            if reasons:
                exclusions.append(UniverseExclusion(security.symbol, tuple(dict.fromkeys(reasons))))
            else:
                members.append(UniverseMember(security, latest_price, adv, len(bars), tuple(warnings)))
        members.sort(key=lambda row: row.security.symbol)
        exclusions.sort(key=lambda row: row.symbol)
        return UniverseSnapshot(as_of, tuple(members), tuple(exclusions))

    def _security_reasons(self, security: SecurityRecord) -> list[str]:
        reasons: list[str] = []
        if not security.active:
            reasons.append("inactive_as_of")
        if security.currency.strip().upper() not in self.policy.allowed_currencies:
            reasons.append("non_usd")
        if security.exchange not in self.policy.allowed_exchanges:
            reasons.append("exchange_not_allowed")
        if security.asset_type not in self.policy.allowed_asset_types:
            reasons.append("asset_type_not_allowed")
        if (
            security.asset_type == AssetType.COMMON_STOCK
            and security.market_cap_usd is not None
            and security.market_cap_usd < self.policy.minimum_stock_market_cap_usd
        ):
            reasons.append("stock_market_cap_below_minimum")
        if security.asset_type != AssetType.ETF and self.policy.excluded_name_contains:
            tokens = tuple(re.findall(r"[a-z0-9]+", (security.name or "").casefold()))
            if any(self._contains_phrase(tokens, phrase) for phrase in self.policy.excluded_name_contains):
                reasons.append("excluded_name_contains")
        return reasons

    @staticmethod
    def _contains_phrase(tokens: tuple[str, ...], phrase: tuple[str, ...]) -> bool:
        size = len(phrase)
        if not size:
            return False
        return any(tokens[index : index + size] == phrase for index in range(len(tokens) - size + 1))

    @staticmethod
    def _security_warnings(security: SecurityRecord) -> list[str]:
        if security.asset_type == AssetType.COMMON_STOCK and security.market_cap_usd is None:
            return ["stock_market_cap_unavailable"]
        return []
