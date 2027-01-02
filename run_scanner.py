from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from config_loader import load_config
from institutional.context_advisory import ContextAdvisory
from institutional.ingestion import IngestionError, InstitutionalIngestor
from institutional.market_data_engine import load_publication, sector_benchmarks
from institutional.reporting import assess_report
from institutional.runtime import InstitutionalRuntime, discovery_candidates, serialize_signal
from institutional.selection import SelectionPolicy, select_signals
from institutional.store import InstitutionalStore
from tools.state_sync import import_state


def _ensure_parent_dir(path: str | Path) -> None:
    """Create the parent directory for a SQLite store file before opening it."""
    Path(path).parent.mkdir(parents=True, exist_ok=True)


def _write_json(payload: dict[str, object], path: str | None) -> None:
    rendered = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False, default=str)
    if path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)


def _selection_policy(config: dict[str, object]) -> SelectionPolicy:
    """Build the visibility policy from config.yaml (safe defaults if absent)."""
    block = config.get("selection_policy")
    settings = block if isinstance(block, dict) else {}
    return SelectionPolicy(
        limit=int(settings.get("limit", 20)),
        max_per_sector=int(settings.get("max_per_sector", 4)),
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Analista institutional swing scanner")
    parser.add_argument("--config", default=None)
    parser.add_argument("--db", default="cache/institutional.db")
    parser.add_argument("--as-of", default=None, help="ISO-8601 point-in-time boundary")
    parser.add_argument("--ingest-live", action="store_true", help="Ingest Nasdaq Trader + Alpaca before scanning")
    parser.add_argument("--source", choices=("alpaca", "auto", "mde"), default="alpaca")
    parser.add_argument("--mde-db", default=None, help="Staged market-data-engine SQLite publication")
    parser.add_argument("--mde-latest-bar-date", default=None, help="Manifest latest_bar_date (YYYY-MM-DD)")
    parser.add_argument(
        "--refresh-candidates",
        action="store_true",
        help="Hybrid: refresh with Alpaca SIP the tickers that pass discovery",
    )
    parser.add_argument("--import-bundle", default=None, help="Import a deterministic institutional JSON bundle")
    parser.add_argument("--symbols", default=None, help="Comma-separated live-ingestion scope; default is full universe")
    parser.add_argument("--json-out", default=None)
    args = parser.parse_args()

    if args.source == "mde" and not args.mde_db:
        parser.error("--mde-db is required with --source mde")

    as_of = datetime.fromisoformat(args.as_of) if args.as_of else datetime.now(timezone.utc)
    config = load_config(args.config)
    _ensure_parent_dir(args.db)
    store = InstitutionalStore(args.db)
    try:
        state_file = os.getenv("ANALISTA_STATE_FILE")
        if state_file:
            import_state(args.db, state_file)
        # H5: rebuild market data when this run loads new data; the persisted store keeps only signals/outcomes.
        rebuilds_market_data = bool(args.mde_db) or args.ingest_live or args.source == "alpaca" or bool(args.import_bundle)
        if rebuilds_market_data:
            store.clear_market_data()
        ingestion: dict[str, object] | None = None
        ingestor = InstitutionalIngestor(store)
        source_used: str | None = None
        if args.source in {"auto", "mde"} and args.mde_db:
            if not args.mde_latest_bar_date:
                parser.error("--mde-latest-bar-date is required when using --mde-db")
            try:
                counts = load_publication(
                    args.mde_db, store, latest_bar_date=args.mde_latest_bar_date
                )
                ingestion = {"status": "COMPLETE", "source": "MARKET_DATA_ENGINE", **counts}
                source_used = "mde"
                benchmarks = sector_benchmarks(args.mde_db)
                if benchmarks:
                    config = {**config, "sector_benchmarks": benchmarks}
            except Exception as exc:
                if args.source == "mde":
                    raise
                ingestion = {"status": "MDE_UNAVAILABLE", "error": f"{type(exc).__name__}: {exc}"}
        if source_used is None and args.import_bundle:
            ingestion = ingestor.import_bundle(args.import_bundle).__dict__
        if source_used is None and (args.ingest_live or args.source == "alpaca"):
            symbols = [value.strip().upper() for value in args.symbols.split(",")] if args.symbols else None
            fallback = ingestor.ingest_live(as_of=as_of, symbols=symbols).__dict__
            ingestion = {**fallback, "mde": ingestion} if ingestion is not None else fallback
        if source_used == "mde" and args.refresh_candidates:
            candidates = discovery_candidates(store, as_of, configuration=config)
            if candidates:
                refresh = ingestor.refresh_bars(candidates, as_of=as_of)
                ingestion = {**(ingestion or {}), "candidate_refresh": refresh.__dict__}
        if args.ingest_live:
            # FRED macro series (VIXCLS) must be stored before the regime evaluation.
            ingestor.ingest_macro_context(as_of=as_of)
        result = InstitutionalRuntime(store, configuration=config).run(as_of)
        context_ingestion = None
        if args.ingest_live:
            context_ingestion = ingestor.ingest_context(
                [signal.symbol for signal in result.signals], as_of=as_of
            ).__dict__
        annotated = ContextAdvisory(store).annotate(result.signals, as_of)
        policy = _selection_policy(config)
        visible = select_signals(annotated, policy)
        payload = {
            **result.to_dict(),
            "signals": [serialize_signal(signal) for signal in visible],
            "visible_signal_count": len(visible),
            "selection": {
                "limit": policy.limit,
                "max_per_sector": policy.max_per_sector,
                "total_signals": result.signal_count,
                "visible_signals": len(visible),
            },
            "ingestion": ingestion,
            "context_ingestion": context_ingestion,
            "selection_policy": "TECHNICAL_SETUP_ONLY_CONTEXT_ADVISORY",
            "store_counts": store.table_counts(),
        }
        payload["funnel"] = {**result.funnel, "signals_visible": len(visible)}
        payload["report"] = assess_report(payload)
        _write_json(payload, args.json_out)
        return 0 if result.status.startswith("COMPLETED") else 2
    except IngestionError as exc:
        payload = {"status": "DATA_BLOCKED_INGESTION", "error": str(exc), "store_counts": store.table_counts()}
        payload["report"] = assess_report(payload)
        _write_json(payload, args.json_out)
        return 2
    finally:
        store.close()


if __name__ == "__main__":
    raise SystemExit(main())
