from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from config_loader import load_config
from institutional.context_advisory import ContextAdvisory
from institutional.features import DiscoveryEngine
from institutional.ingestion import IngestionError, InstitutionalIngestor
from institutional.market_data_engine import load_publication, sector_benchmarks
from institutional.runtime import InstitutionalRuntime, serialize_signal
from institutional.store import InstitutionalStore
from institutional.universe import UniverseBuilder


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


def _legacy(args: argparse.Namespace) -> None:
    """Explicit research-only compatibility path; never selected automatically."""
    from loguru import logger

    import engine.scanner_engine as scanner_engine
    from contracts.scan_schema import SCHEMA_VERSION, assert_scan_schema
    from data.quote_context import normalize_scan_with_quote_context
    from engine.audit_postprocessor import normalize_scan as postprocess_scan
    from engine.report_engine import save_reports

    config = load_config(args.config)
    logger.warning("LEGACY_RESEARCH_ONLY: Yahoo scanner is not the institutional production engine")
    raw = scanner_engine.run_scan(config, max_candidates=args.max_candidates)
    if raw.empty:
        _write_json({"status": "LEGACY_EMPTY", "engine": "legacy_research_only"}, args.json_out)
        return
    frame = normalize_scan_with_quote_context(raw, config)
    frame = postprocess_scan(frame, config)
    frame["schema_version"] = SCHEMA_VERSION
    assert_scan_schema(frame)
    save_reports(frame, config, json_out=args.json_out, csv_out=args.csv_out)


def _warn_deprecated_flags(args: argparse.Namespace) -> None:
    active = []
    if args.max_candidates is not None:
        active.append("--max-candidates")
    if args.csv_out is not None:
        active.append("--csv-out")
    if args.verbose:
        active.append("--verbose")
    if args.no_intraday:
        active.append("--no-intraday")
    if active:
        print(
            f"WARNING: deprecated flags ignored by the institutional engine: {', '.join(active)}",
            file=sys.stderr,
        )


def _discovery_candidates(store: InstitutionalStore, as_of: datetime) -> list[str]:
    """Tickers that pass discovery on the primary (MDE) store, before the Alpaca SIP refresh."""
    snapshot = UniverseBuilder(store).build(as_of)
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
    parser.add_argument("--engine", choices=("institutional", "legacy"), default="institutional")
    parser.add_argument(
        "--max-candidates",
        type=int,
        default=None,
        help="Deprecated legacy-only flag; ignored by the institutional engine",
    )
    parser.add_argument(
        "--csv-out",
        default=None,
        help="Deprecated legacy-only flag; ignored by the institutional engine",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Deprecated no-op flag; retained for backward compatibility",
    )
    parser.add_argument(
        "--no-intraday",
        action="store_true",
        help="Deprecated no-op flag; retained for backward compatibility",
    )
    args = parser.parse_args()

    if args.source == "mde" and not args.mde_db:
        parser.error("--mde-db is required with --source mde")
    
    if args.engine == "legacy":
        _legacy(args)
        return 0

    _warn_deprecated_flags(args)

    as_of = datetime.fromisoformat(args.as_of) if args.as_of else datetime.now(timezone.utc)
    config = load_config(args.config)
    _ensure_parent_dir(args.db)
    store = InstitutionalStore(args.db)
    try:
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
            ingestion = ingestor.ingest_live(as_of=as_of, symbols=symbols).__dict__
        if source_used == "mde" and args.refresh_candidates:
            candidates = _discovery_candidates(store, as_of)
            if candidates:
                refresh = ingestor.refresh_bars(candidates, as_of=as_of)
                ingestion = {**(ingestion or {}), "candidate_refresh": refresh.__dict__}
        result = InstitutionalRuntime(store, configuration=config).run(as_of)       
        context_ingestion = None
        if args.ingest_live:
            context_ingestion = ingestor.ingest_context(
                [signal.symbol for signal in result.signals], as_of=as_of
            ).__dict__
        annotated = ContextAdvisory(store).annotate(result.signals, as_of)
        payload = {
            **result.to_dict(),
            "signals": [serialize_signal(signal) for signal in annotated],
            "ingestion": ingestion,
            "context_ingestion": context_ingestion,
            "selection_policy": "TECHNICAL_SETUP_ONLY_CONTEXT_ADVISORY",
            "store_counts": store.table_counts(),
        }
        _write_json(payload, args.json_out)
        return 0 if result.status.startswith("COMPLETED") else 2
    except IngestionError as exc:
        _write_json(
            {"status": "DATA_BLOCKED_INGESTION", "error": str(exc), "store_counts": store.table_counts()},
            args.json_out,
        )
        return 2
    finally:
        store.close()


if __name__ == "__main__":
    raise SystemExit(main())
