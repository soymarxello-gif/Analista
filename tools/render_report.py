"""Render a self-contained HTML report from the institutional scan JSON."""

from __future__ import annotations

import argparse
import html
import json
from pathlib import Path

STYLE = """
body { font-family: system-ui, sans-serif; margin: 24px; background: #0b0f19; color: #e5e7eb; }
h1 { margin: 0 0 4px; }
h2 { margin-top: 24px; }
.meta { color: #9ca3af; margin-bottom: 16px; }
table { border-collapse: collapse; width: 100%; margin: 8px 0 16px; }
th, td { border-bottom: 1px solid #1f2937; padding: 6px 8px; text-align: left; font-size: 13px; }
th { color: #93c5fd; }
code { color: #cbd5e1; }
"""

SIGNAL_HEADERS = (
    "symbol", "state", "setup", "setup_quality", "data_confidence", "feed",
    "rsi14", "rvol20", "sector", "trigger", "stop", "target", "reasons",
)


def _cell(value: object) -> str:
    return html.escape("" if value is None else str(value))


def _rotation_section(payload: dict[str, object]) -> str:
    rotation = payload.get("sector_rotation") or []
    if not rotation:
        return ""
    rows = "".join(
        "<tr>"
        f"<td>{_cell(item.get('sector'))}</td>"
        f"<td>{_cell(item.get('score'))}</td>"
        f"<td>{_cell(item.get('return_5d_pct'))}</td>"
        f"<td>{_cell(item.get('return_21d_pct'))}</td>"
        f"<td>{_cell(item.get('breadth_pct'))}</td>"
        f"<td>{_cell(item.get('assets'))}</td>"
        "</tr>"
        for item in rotation[:10]
    )
    return (
        "<h2>Rotación sectorial (informativo)</h2>\n"
        "<table>\n<tr><th>sector</th><th>score</th><th>ret5 %</th><th>ret21 %</th>"
        "<th>breadth %</th><th>activos</th></tr>\n"
        f"{rows}\n</table>\n"
    )


def _regime_section(payload: dict[str, object]) -> str:
    regime = payload.get("market_regime") or {}
    if not isinstance(regime, dict) or not regime:
        return ""
    components = regime.get("components") or {}
    diagnostics = regime.get("diagnostics") or {}
    component_rows = "".join(
        f"<tr><td>{_cell(name)}</td><td>{'sí' if value else 'no'}</td></tr>"
        for name, value in sorted(components.items())
    )
    diagnostic_rows = "".join(
        f"<tr><td>{_cell(name)}</td><td>{_cell(value)}</td></tr>"
        for name, value in sorted(diagnostics.items())
        if value is not None
    )
    reasons = "; ".join(str(reason) for reason in regime.get("reasons") or [])
    reason_text = f" · {_cell(reasons)}" if reasons else ""
    return (
        "<h2>Régimen de mercado (informativo)</h2>\n"
        f"<p><strong>{_cell(regime.get('status'))}</strong> · score "
        f"<code>{_cell(regime.get('score'))}</code> · risk <code>{_cell(regime.get('risk'))}</code>"
        f"{reason_text}</p>\n"
        f"<table>\n<tr><th>componente</th><th>valor</th></tr>\n{component_rows}\n</table>\n"
        f"<table>\n<tr><th>diagnóstico</th><th>valor</th></tr>\n{diagnostic_rows}\n</table>\n"
    )


def _report_section(payload: dict[str, object]) -> str:
    report = payload.get("report") or {}
    if not isinstance(report, dict) or not report:
        return ""
    warnings = "; ".join(str(item) for item in report.get("warnings") or [])
    stage = report.get("failure_stage")
    stage_text = f" · etapa: {_cell(stage)}" if stage else ""
    warning_text = f" · avisos: {_cell(warnings)}" if warnings else ""
    return (
        "<h2>Estado del informe</h2>\n"
        f"<p><strong>{_cell(report.get('status'))}</strong>{stage_text}{warning_text}</p>\n"
    )


def render(payload: dict[str, object]) -> str:
    signals = list(payload.get("signals") or [])
    funnel = payload.get("funnel") or {}
    ingestion = payload.get("ingestion") or {}
    errors = list(payload.get("errors") or [])

    signal_rows = []
    for signal in signals:
        metadata = signal.get("metadata") or {}
        columns = (
            signal.get("symbol"),
            signal.get("state"),
            signal.get("setup_type"),
            signal.get("setup_quality"),
            signal.get("data_confidence"),
            metadata.get("feed"),
            metadata.get("rsi14"),
            metadata.get("relative_volume20"),
            metadata.get("sector"),
            signal.get("trigger_price"),
            signal.get("stop_price"),
            signal.get("target_price"),
            "; ".join(signal.get("reasons") or []),
        )
        signal_rows.append(
            "<tr>" + "".join(f"<td>{_cell(column)}</td>" for column in columns) + "</tr>"
        )

    funnel_rows = "".join(
        f"<tr><td>{_cell(key)}</td><td>{_cell(value)}</td></tr>"
        for key, value in sorted(funnel.items())
    )
    error_rows = "".join(
        f"<li>{_cell(error.get('symbol'))}: {_cell(error.get('error'))}</li>" for error in errors
    )
    header_cells = "".join(f"<th>{column}</th>" for column in SIGNAL_HEADERS)

    return (
        "<!DOCTYPE html>\n"
        '<html lang="es">\n<head>\n<meta charset="utf-8">\n'
        f"<title>Analista · {_cell(payload.get('run_id'))}</title>\n"
        f"<style>{STYLE}</style>\n</head>\n<body>\n"
        "<h1>Analista · Institutional scan</h1>\n"
        f"{_report_section(payload)}"
        f'<div class="meta">run_id <code>{_cell(payload.get("run_id"))}</code> · '
        f"status <code>{_cell(payload.get('status'))}</code> · "
        f'inicio <code>{_cell(payload.get("started_at"))}</code></div>\n'
        f"{_regime_section(payload)}"
        f"{_rotation_section(payload)}"
        "<table>\n"
        f"<tr><th>universe_count</th><td>{_cell(payload.get('universe_count'))}</td></tr>\n"
        f"<tr><th>discovery_count</th><td>{_cell(payload.get('discovery_count'))}</td></tr>\n"
        f"<tr><th>signal_count</th><td>{_cell(payload.get('signal_count'))}</td></tr>\n"
        f"<tr><th>ingestion.status</th><td>{_cell(ingestion.get('status'))}</td></tr>\n"
        f"<tr><th>ingestion.source</th><td>{_cell(ingestion.get('source'))}</td></tr>\n"
        "</table>\n"
        "<h2>Funnel</h2>\n"
        f"<table>\n<tr><th>clave</th><th>valor</th></tr>\n{funnel_rows}\n</table>\n"
        "<h2>Signals</h2>\n"
        f"<table>\n<tr>{header_cells}</tr>\n{''.join(signal_rows)}\n</table>\n"
        f"<tr><th>visible_signal_count</th><td>{_cell(payload.get('visible_signal_count'))}</td></tr>\n"
        "<h2>Errors</h2>\n"
        f"<ul>{error_rows}</ul>\n"
        "</body>\n</html>\n"
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Render an institutional scan JSON as a self-contained HTML report"
    )
    parser.add_argument("--input", type=Path, default=Path("reports/latest_scan.json"))
    parser.add_argument("--output", type=Path, default=Path("reports/latest_scan.html"))
    args = parser.parse_args()
    payload = json.loads(args.input.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise SystemExit("expected an institutional scan JSON object")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(render(payload), encoding="utf-8")
    print(f"HTML report written to {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
