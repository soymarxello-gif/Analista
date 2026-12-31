from __future__ import annotations

from typing import Any

PASS = "PASS"
WARN = "WARN"
FAIL = "FAIL"


def assess_report(payload: dict[str, Any]) -> dict[str, object]:
    """Summarize the scan payload into an operations-facing PASS/WARN/FAIL read."""
    status = str(payload.get("status") or "UNKNOWN")
    ingestion = payload.get("ingestion") or {}
    signals = list(payload.get("signals") or [])
    errors = list(payload.get("errors") or [])
    regime = payload.get("market_regime") or {}
    warnings: list[str] = []
    failure_stage: str | None = None

    ingestion_status = str(ingestion.get("status") or "") if isinstance(ingestion, dict) else ""
    if status.startswith("DATA_BLOCKED"):
        failure_stage = "ingestion" if status == "DATA_BLOCKED_INGESTION" else "universe"
        warnings.append(status)
    if ingestion_status.upper().startswith(("ERROR", "FAILED")):
        failure_stage = "ingestion"
        warnings.append(f"ingestion_{ingestion_status.lower()}")

    if failure_stage:
        return {"status": FAIL, "failure_stage": failure_stage, "warnings": sorted(set(warnings))}

    if status != "COMPLETED":
        warnings.append(f"run_status_{status.lower()}")
    if errors:
        warnings.append("scan_errors")
    if not isinstance(ingestion, dict) or not ingestion:
        warnings.append("ingestion_missing")
    elif ingestion_status.upper() != "COMPLETE":
        warnings.append(f"ingestion_{ingestion_status.lower() or 'unknown'}")
    if isinstance(regime, dict) and regime.get("status") == "UNAVAILABLE":
        warnings.append("market_regime_unavailable")
    if any(str(signal.get("state") or "") == "DATA_BLOCKED" for signal in signals):
        warnings.append("signals_data_blocked")
    if not signals:
        warnings.append("no_signals")
    source = str(ingestion.get("source") or "") if isinstance(ingestion, dict) else ""
    if source != "MARKET_DATA_ENGINE":
        warnings.append("market_data_engine_not_used")
    refresh = ingestion.get("candidate_refresh") if isinstance(ingestion, dict) else None
    if isinstance(refresh, dict) and (refresh.get("status") != "COMPLETE" or refresh.get("errors")):
        warnings.append("candidate_refresh_failed")
    if isinstance(regime, dict) and "vix_unavailable" in (regime.get("reasons") or []):
        warnings.append("vix_unavailable")
    
    return {
        "status": WARN if warnings else PASS,
        "failure_stage": None,
        "warnings": sorted(set(warnings)),
    }
