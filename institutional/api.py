from __future__ import annotations

import os
import secrets
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from pydantic import BaseModel, Field

from .context_advisory import ContextAdvisory
from .ingestion import IngestionError, InstitutionalIngestor
from .market_data_engine import load_publication, sector_benchmarks
from .providers import ProviderPolicy
from .runtime import InstitutionalRuntime, discovery_candidates, serialize_signal
from .store import InstitutionalStore
from .universe import UniverseBuilder


class RunRequest(BaseModel):
    as_of: datetime | None = None
    refresh: bool = True
    source: Literal["alpaca", "auto", "mde"] = "alpaca"
    mde_db: str | None = None
    mde_latest_bar_date: str | None = None
    refresh_candidates: bool = False


class IngestRequest(BaseModel):
    as_of: datetime | None = None
    history_sessions: int = Field(default=320, ge=220, le=1500)
    symbols: list[str] | None = None


def create_app(database_path: str | Path | None = None, api_token: str | None = None) -> FastAPI:
    path = Path(database_path or os.getenv("ANALISTA_INSTITUTIONAL_DB", "cache/institutional.db"))
    path.parent.mkdir(parents=True, exist_ok=True)
    store = InstitutionalStore(path)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        try:
            yield
        finally:
            store.close()

    app = FastAPI(title="Analista Institutional Engine", version="1.81.0", lifespan=lifespan)
    expected_token = api_token if api_token is not None else os.getenv("ANALISTA_API_TOKEN", "")

    def authorize(authorization: str | None = Header(default=None)) -> None:
        if not expected_token:
            raise HTTPException(503, "ANALISTA_API_TOKEN is required for institutional API access")
        supplied = authorization.removeprefix("Bearer ").strip() if authorization else ""
        if not supplied or not secrets.compare_digest(supplied, expected_token):
            raise HTTPException(401, "invalid bearer token")

    @app.get("/health")
    def health() -> dict[str, object]:
        return {
            "status": "ok",
            "store_schema": store.SCHEMA_VERSION,
            "provider_contracts": ProviderPolicy.VERSION,
            "time_utc": datetime.now(timezone.utc).isoformat(),
            "store_counts": store.table_counts(),
            "latest_signal_time": store.latest_signal_time(),
        }

    @app.get("/v1/status", dependencies=[Depends(authorize)])
    def status() -> dict[str, object]:
        counts = store.table_counts()
        return {
            "operational": counts["securities"] > 0 and counts["bars"] > 0,
            "store_counts": counts,
            "latest_signal_time": store.latest_signal_time(),
            "latest_runs": store.shadow_runs(limit=10),
            "source_health": store.source_health(),
        }

    @app.post("/v1/ingest/live", dependencies=[Depends(authorize)])
    def ingest_live(request: IngestRequest) -> dict[str, object]:
        try:
            return InstitutionalIngestor(store).ingest_live(
                as_of=request.as_of,
                history_sessions=request.history_sessions,
                symbols=request.symbols,
            ).__dict__
        except IngestionError as exc:
            raise HTTPException(503, str(exc)) from exc

    @app.post("/v1/runs", dependencies=[Depends(authorize)])
    def run(request: RunRequest) -> dict[str, object]:
        from config_loader import load_config

        configuration = load_config()
        effective_as_of = (request.as_of or datetime.now(timezone.utc)).astimezone(timezone.utc)
        # H5: rebuild market data every run; the persisted store keeps only signals/outcomes.
        state_file = os.getenv("ANALISTA_STATE_FILE")
        if state_file:
            from tools.state_sync import import_state

            import_state(path, state_file)
        rebuilds_market_data = bool(request.mde_db) or request.refresh
        if rebuilds_market_data:
            store.clear_market_data()
        ingestion: dict[str, object] | None = None
        source_used: str | None = None
        ingestor = InstitutionalIngestor(store)
        if request.source in {"auto", "mde"} and request.mde_db:
            if not request.mde_latest_bar_date:
                raise HTTPException(422, "mde_latest_bar_date is required with mde_db")
            try:
                counts = load_publication(
                    request.mde_db, store, latest_bar_date=request.mde_latest_bar_date
                )
                ingestion = {"status": "COMPLETE", "source": "MARKET_DATA_ENGINE", **counts}
                source_used = "mde"
                benchmarks = sector_benchmarks(request.mde_db)
                if benchmarks:
                    configuration = {**configuration, "sector_benchmarks": benchmarks}
            except Exception as exc:
                if request.source == "mde":
                    raise HTTPException(503, f"market data engine publication failed: {exc}") from exc
                ingestion = {"status": "MDE_UNAVAILABLE", "error": f"{type(exc).__name__}: {exc}"}
        if source_used is None and request.refresh:
            try:
                fallback = ingestor.ingest_live(as_of=effective_as_of).__dict__
            except IngestionError as exc:
                raise HTTPException(503, f"institutional refresh failed; stale fallback prohibited: {exc}") from exc
            ingestion = {**fallback, "mde": ingestion} if ingestion is not None else fallback
        if source_used == "mde" and request.refresh_candidates:
            candidates = discovery_candidates(store, effective_as_of)
            if candidates:
                refresh = ingestor.refresh_bars(candidates, as_of=effective_as_of)
                ingestion = {**(ingestion or {}), "candidate_refresh": refresh.__dict__}
        if request.refresh:
            ingestor.ingest_macro_context(as_of=effective_as_of)
        runtime_result = InstitutionalRuntime(store, configuration=configuration).run(effective_as_of)
        context_ingestion = None
        if request.refresh:
            symbols = [signal.symbol for signal in runtime_result.signals]
            context_ingestion = ingestor.ingest_context(
                symbols, as_of=effective_as_of
            ).__dict__
        annotated = ContextAdvisory(store).annotate(runtime_result.signals, effective_as_of)
        result = runtime_result.to_dict()
        result["signals"] = [serialize_signal(signal) for signal in annotated]
        result["ingestion"] = ingestion
        result["context_ingestion"] = context_ingestion
        result["selection_policy"] = "TECHNICAL_SETUP_ONLY_CONTEXT_ADVISORY"
        return result
        
    @app.get("/v1/universe", dependencies=[Depends(authorize)])
    def universe(as_of: datetime = Query(...)) -> dict[str, object]:
        if as_of.tzinfo is None or as_of.utcoffset() is None:
            raise HTTPException(400, "as_of must be timezone-aware")
        snapshot = UniverseBuilder(store).build(as_of)
        return {
            "as_of": snapshot.as_of,
            "engine_version": UniverseBuilder.VERSION,
            "funnel": snapshot.funnel,
            "members": [
                {
                    "symbol": row.security.symbol,
                    "asset_type": row.security.asset_type,
                    "sector": row.security.sector,
                    "industry": row.security.industry,
                    "latest_price": row.latest_price,
                    "average_dollar_volume_20d": row.average_dollar_volume_20d,
                    "history_sessions": row.history_sessions,
                }
                for row in snapshot.members
            ],
            "exclusions": [exclusion.__dict__ for exclusion in snapshot.exclusions],
        }

    @app.get("/v1/signals", dependencies=[Depends(authorize)])
    def signals() -> list[dict[str, object]]:
        return [serialize_signal(signal) for signal in store.signals()]

    @app.get("/v1/outcomes", dependencies=[Depends(authorize)])
    def outcomes() -> list[dict[str, object]]:
        return [
            {**outcome.__dict__, "evaluated_at": outcome.evaluated_at.isoformat()}
            for outcome in store.outcomes()
        ]

    @app.get("/v1/source-health", dependencies=[Depends(authorize)])
    def source_health() -> list[dict[str, object]]:
        return store.source_health()

    @app.get("/v1/context", dependencies=[Depends(authorize)])
    def context(as_of: datetime = Query(...), source: str | None = None) -> list[dict[str, object]]:
        if as_of.tzinfo is None or as_of.utcoffset() is None:
            raise HTTPException(400, "as_of must be timezone-aware")
        return store.context_as_of(as_of, source)

    app.state.institutional_store = store
    return app


_APP: FastAPI | None = None


def __getattr__(name: str) -> FastAPI:
    global _APP
    if name != "app":
        raise AttributeError(name)
    if _APP is None:
        _APP = create_app()
    return _APP
