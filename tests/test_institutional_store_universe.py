from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from institutional.models import AssetType, PriceBar, SecurityRecord
from institutional.runtime import InstitutionalRuntime
from institutional.store import InstitutionalStore
from institutional.universe import (
    UniverseBuilder,
    UniversePolicy,
    expected_latest_session,
    policy_from_config,
)

NOW = datetime(2026, 7, 21, 20, tzinfo=timezone.utc)


def security(symbol: str, *, asset_type: AssetType = AssetType.COMMON_STOCK, cap: float | None = 5e9, available_days: int = 400):
    return SecurityRecord(
        symbol=symbol,
        asset_type=asset_type,
        exchange="NASDAQ",
        currency="USD",
        active=True,
        valid_from=NOW - timedelta(days=500),
        valid_to=None,
        available_at=NOW - timedelta(days=available_days),
        market_cap_usd=cap,
        source="TEST",
    )


def bars(symbol: str, count: int = 240, price: float = 100, volume: int = 1_000_000):
    output = []
    for index in range(count):
        session = NOW - timedelta(days=count - index)
        close = price + index * 0.01
        output.append(
            PriceBar(
                symbol=symbol,
                session=session,
                open=close,
                high=close + 1,
                low=close - 1,
                close=close,
                volume=volume,
                available_at=session + timedelta(hours=8),
                source="TEST",
                feed="SIP",
                adjusted=True,
            )
        )
    return output


def test_point_in_time_store_hides_future_security_revision_and_future_bar_revision():
    store = InstitutionalStore()
    store.put_security_records(
        [
            security("AAA", cap=2e9),
            SecurityRecord(
                **{
                    **security("AAA", cap=9e9).__dict__,
                    "available_at": NOW + timedelta(days=1),
                }
            ),
        ]
    )
    base = bars("AAA", 1)[0]
    revised = PriceBar(**{**base.__dict__, "close": base.close + 10, "high": base.high + 10, "available_at": NOW + timedelta(days=1)})
    store.put_price_bars([base, revised])
    assert store.securities_as_of(NOW)[0].market_cap_usd == 2e9
    assert store.bars_as_of("AAA", NOW)[0].close == base.close


def test_universe_includes_all_eligible_symbols_without_top_n_and_etf_without_market_cap():
    store = InstitutionalStore()
    records = [security(f"S{index:03}") for index in range(125)]
    records.append(security("ETF1", asset_type=AssetType.ETF, cap=None))
    store.put_security_records(records)
    for record in records:
        store.put_price_bars(bars(record.symbol))
    snapshot = UniverseBuilder(store).build(NOW)
    assert len(snapshot.members) == 126
    assert "ETF1" in {row.security.symbol for row in snapshot.members}
    assert snapshot.funnel["eligible"] == 126


def test_universe_reports_every_exclusion_reason_instead_of_silent_fallback():
    store = InstitutionalStore()
    store.put_security_records([security("SMALL", cap=200e6), security("ILLIQUID")])
    store.put_price_bars(bars("SMALL"))
    store.put_price_bars(bars("ILLIQUID", volume=100))
    snapshot = UniverseBuilder(store, UniversePolicy()).build(NOW)
    assert not snapshot.members
    assert snapshot.funnel["stock_market_cap_below_minimum"] == 1
    assert snapshot.funnel["dollar_volume_below_minimum"] == 1


def test_missing_stock_market_cap_warns_but_does_not_remove_technical_candidate():
    store = InstitutionalStore()
    record = security("UNKNOWNCAP", cap=None)
    store.put_security_records([record])
    store.put_price_bars(bars(record.symbol))

    snapshot = UniverseBuilder(store).build(NOW)

    assert [member.security.symbol for member in snapshot.members] == ["UNKNOWNCAP"]
    assert snapshot.members[0].warnings == ("stock_market_cap_unavailable",)


def test_universe_currency_policy_defaults_to_usd_and_is_configurable():
    store = InstitutionalStore()
    usd = security("USD1")
    eur = SecurityRecord(**{**security("EUR1").__dict__, "currency": "EUR"})
    store.put_security_records([usd, eur])
    store.put_price_bars(bars("USD1"))
    store.put_price_bars(bars("EUR1"))

    default_snapshot = UniverseBuilder(store).build(NOW)
    assert [member.security.symbol for member in default_snapshot.members] == ["USD1"]
    assert default_snapshot.funnel["non_usd"] == 1

    relaxed = UniverseBuilder(
        store, UniversePolicy(allowed_currencies=frozenset({"USD", "EUR"}))
    ).build(NOW)
    assert {member.security.symbol for member in relaxed.members} == {"USD1", "EUR1"}


def test_universe_market_cap_default_matches_mde_and_config_wires_filters():
    assert UniversePolicy().minimum_stock_market_cap_usd == 2_500_000_000.0
    policy = policy_from_config(
        {
            "filters": {"min_price": 12, "min_market_cap_usd": 3_000_000_000},
            "institutional_engine": {"required_history_sessions": 220},
        }
    )
    assert policy.minimum_price_usd == 12.0
    assert policy.minimum_stock_market_cap_usd == 3_000_000_000.0
    assert policy.minimum_history_sessions == 220


def test_universe_excludes_stock_below_mde_market_cap_threshold():
    store = InstitutionalStore()
    record = security("MIDCAP", cap=2_000_000_000)
    store.put_security_records([record])
    store.put_price_bars(bars(record.symbol))

    snapshot = UniverseBuilder(store).build(NOW)

    assert not snapshot.members
    assert snapshot.funnel["stock_market_cap_below_minimum"] == 1


def test_runtime_uses_universe_policy_from_configuration():
    store = InstitutionalStore()
    store.put_security_records([security("AAA", cap=5_000_000_000)])
    store.put_price_bars(bars("AAA"))

    result = InstitutionalRuntime(
        store, configuration={"filters": {"min_market_cap_usd": 6_000_000_000}}
    ).run(NOW)

    assert result.universe_count == 0


def test_expected_latest_session_before_close_points_to_previous_session():
    # 2026-12-31 08:00 ET (premarket) -> 2026-12-30
    assert expected_latest_session(datetime(2026, 12, 31, 13, 0, tzinfo=timezone.utc)) == date(2026, 12, 30)


def test_expected_latest_session_waits_for_mde_availability_at_1700_et():
    # 16:20 ET: barra final, pero la publicación MDE la habilita a las 17:00 ET
    assert expected_latest_session(datetime(2026, 12, 31, 21, 20, tzinfo=timezone.utc)) == date(2026, 12, 30)
    assert expected_latest_session(datetime(2026, 12, 31, 22, 0, tzinfo=timezone.utc)) == date(2026, 12, 31)


def test_universe_excludes_security_missing_expected_session():
    store = InstitutionalStore()
    store.put_security_records([security("LAG")])
    store.put_price_bars([bar for bar in bars("LAG") if bar.session.date() < date(2026, 7, 20)])
    snapshot = UniverseBuilder(store).build(NOW)
    assert not snapshot.members
    assert snapshot.funnel["stale_price_history"] == 1


def test_universe_applies_exclude_name_contains_from_config():
    store = InstitutionalStore()
    record = SecurityRecord(**{**security("ETN1").__dict__, "name": "Acme 2x ETN Fund"})
    store.put_security_records([record])
    store.put_price_bars(bars("ETN1"))
    policy = policy_from_config({"universe": {"exclude_name_contains": ["ETN", "Fund"]}})
    snapshot = UniverseBuilder(store, policy).build(NOW)
    assert not snapshot.members
    assert snapshot.funnel["excluded_name_contains"] == 1


def test_exclude_name_contains_matches_whole_words_only():
    store = InstitutionalStore()
    records = [
        SecurityRecord(**{**security("UPS").__dict__, "name": "United Parcel Service"}),
        SecurityRecord(**{**security("BRT").__dict__, "name": "Bright Corp"}),
        SecurityRecord(**{**security("NTRS").__dict__, "name": "Northern Trust Corp"}),
    ]
    store.put_security_records(records)
    for record in records:
        store.put_price_bars(bars(record.symbol))
    policy = policy_from_config({"universe": {"exclude_name_contains": ["Unit", "Right"]}})
    snapshot = UniverseBuilder(store, policy).build(NOW)
    assert {member.security.symbol for member in snapshot.members} == {"UPS", "BRT", "NTRS"}

def test_exclude_name_contains_still_blocks_warrant_names():
    store = InstitutionalStore()
    record = SecurityRecord(**{**security("WRT").__dict__, "name": "Acme Corp Warrant"})
    store.put_security_records([record])
    store.put_price_bars(bars("WRT"))
    policy = policy_from_config({"universe": {"exclude_name_contains": ["Warrant", "Unit"]}})
    snapshot = UniverseBuilder(store, policy).build(NOW)
    assert not snapshot.members
    assert snapshot.funnel["excluded_name_contains"] == 1


def test_default_config_does_not_exclude_trust_names():
    from pathlib import Path

    import yaml

    config = yaml.safe_load(Path("config.yaml").read_text(encoding="utf-8"))
    assert "Trust" not in config["universe"]["exclude_name_contains"]


def test_clear_market_data_keeps_signals_and_outcomes():
    from institutional.models import DecisionState, SignalEvent

    store = InstitutionalStore()
    store.put_security_records([security("AAA")])
    store.put_price_bars(bars("AAA"))
    store.put_signal(
        SignalEvent(
            signal_id="sig-AAA",
            symbol="AAA",
            decision_time=NOW,
            available_at=NOW,
            setup_type="BREAKOUT",
            state=DecisionState.READY_FOR_NEXT_SESSION,
            setup_quality=80,
            data_confidence=100,
            regime_risk=30,
            execution_readiness=50,
            trigger_price=101,
            stop_price=98,
            target_price=107,
            maximum_entry=102,
            expiration_sessions=21,
            model_version="test",
            configuration_hash="c",
            universe_snapshot_hash="u",
            feature_hash="f",
        )
    )
    store.clear_market_data()
    counts = store.table_counts()
    assert counts["securities"] == 0
    assert counts["bars"] == 0
    assert counts["signals"] == 1
