"""Compose and email the institutional scan report (HTML + plain text)."""

from __future__ import annotations

import argparse
import html
import json
import os
import smtplib
import ssl
from email.message import EmailMessage
from pathlib import Path

MAX_SIGNALS = 20
PRIORITY_STATES = (
    "TRIGGER_CONFIRMED",
    "READY_FOR_NEXT_SESSION",
    "LIVE_TRIGGER_PENDING",
    "SETUP_DISCOVERED",
    "DATA_BLOCKED",
    "HARD_VETO",
)


def _text(value: object) -> str:
    return html.escape("" if value is None else str(value))


def compose(payload: dict[str, object], run_url: str = "") -> tuple[str, str, str]:
    signals = list(payload.get("signals") or [])
    visible_count = payload.get("visible_signal_count", len(signals))
    total_count = payload.get("signal_count", len(signals))
    ingestion = payload.get("ingestion") or {}
    funnel = payload.get("funnel") or {}
    status = str(payload.get("status") or "UNKNOWN")
    report = payload.get("report") or {}
    report_status = str(report.get("status") or status) if isinstance(report, dict) else status
    report_warnings = (
        "; ".join(str(item) for item in report.get("warnings") or []) if isinstance(report, dict) else ""
    )
    report_stage = str(report.get("failure_stage") or "") if isinstance(report, dict) else ""
    report_detail = report_status
    if report_stage:
        report_detail += f" · etapa: {report_stage}"
    if report_warnings:
        report_detail += f" · avisos: {report_warnings}"
    session = str(payload.get("started_at") or "")[:10] or "sin fecha"

    def rank(signal: dict[str, object]) -> tuple[int, float]:
        state = str(signal.get("state") or "")
        position = PRIORITY_STATES.index(state) if state in PRIORITY_STATES else len(PRIORITY_STATES)
        return position, -float(signal.get("setup_quality") or 0)

    ordered = sorted(signals, key=rank)
    shown = ordered[:MAX_SIGNALS]
    counts: dict[str, int] = {}
    for signal in signals:
        state = str(signal.get("state") or "UNKNOWN")
        counts[state] = counts.get(state, 0) + 1
    count_text = ", ".join(f"{state}: {count}" for state, count in sorted(counts.items())) or "sin señales"
    regime = payload.get("market_regime") or {}
    regime_text = (
        f"{regime.get('status')} (score {regime.get('score')}, riesgo {regime.get('risk')})"
        if isinstance(regime, dict) and regime
        else "sin datos"
    )
    rotation = list(payload.get("sector_rotation") or [])
    rotation_text = (
        "; ".join(
            f"{item.get('sector')} {item.get('score')} "
            f"(21d {item.get('return_21d_pct')}%, breadth {item.get('breadth_pct')}%)"
            for item in rotation[:5]
        )
        or "sin datos"
    )

    subject = f"Analista | Scan {session} | {report_status} | {visible_count} señales"

    lines = [
        f"Estado del informe: {report_detail}",
        f"Analista — scan de la sesión {session}",
        f"Régimen de mercado (informativo): {regime_text}",
        f"Rotación sectorial (top 5): {rotation_text}",
        f"Estado: {status}",
        f"Universo: {payload.get('universe_count')} · discovery: {payload.get('discovery_count')} · "
        f"Señales: {visible_count} visibles de {total_count} totales",
        f"Ingesta: {ingestion.get('source') or ingestion.get('feed') or '—'} · "
        f"estado: {ingestion.get('status', '—')}",
        f"Señales por estado: {count_text}",
    ]
    if funnel:
        lines.append("Funnel: " + ", ".join(f"{key}={value}" for key, value in sorted(funnel.items())))
    if run_url:
        lines.append(f"Run: {run_url}")
    lines.append("")
    lines.append(f"Top {len(shown)} de {visible_count} visibles ({total_count} totales):")
    for signal in shown:
        meta = signal.get("metadata") or {}
        lines.append(
            f"- {signal.get('symbol')} | {signal.get('state')} | {signal.get('setup_type')} | "
            f"setup_quality={signal.get('setup_quality')} | trigger={signal.get('trigger_price')} | "
            f"stop={signal.get('stop_price')} | target={signal.get('target_price')} | "
            f"sector={meta.get('sector')} | rsi14={meta.get('rsi14')} | "
            f"reasons={'; '.join(signal.get('reasons') or [])}"
        )
    text = "\n".join(lines)

    rows = []
    for signal in shown:
        meta = signal.get("metadata") or {}
        rows.append(
            "<tr>"
            f"<td style='padding:6px 8px;border-bottom:1px solid #e5e7eb;font-weight:600'>{_text(signal.get('symbol'))}</td>"
            f"<td style='padding:6px 8px;border-bottom:1px solid #e5e7eb'>{_text(signal.get('state'))}</td>"
            f"<td style='padding:6px 8px;border-bottom:1px solid #e5e7eb'>{_text(signal.get('setup_type'))}</td>"
            f"<td style='padding:6px 8px;border-bottom:1px solid #e5e7eb'>{_text(signal.get('setup_quality'))}</td>"
            f"<td style='padding:6px 8px;border-bottom:1px solid #e5e7eb'>{_text(signal.get('trigger_price'))}</td>"
            f"<td style='padding:6px 8px;border-bottom:1px solid #e5e7eb'>{_text(signal.get('stop_price'))}</td>"
            f"<td style='padding:6px 8px;border-bottom:1px solid #e5e7eb'>{_text(signal.get('target_price'))}</td>"
            f"<td style='padding:6px 8px;border-bottom:1px solid #e5e7eb'>{_text(meta.get('sector'))}</td>"
            f"<td style='padding:6px 8px;border-bottom:1px solid #e5e7eb'>{_text(meta.get('rsi14'))}</td>"
            "</tr>"
        )
    link = (
        f"<p style='margin:16px 0'><a href='{_text(run_url)}'>Ver corrida en GitHub Actions</a></p>"
        if run_url
        else ""
    )
    html_body = f"""<!DOCTYPE html>
<html lang="es">
<body style="font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;color:#111827;background:#f9fafb;padding:16px">
  <div style="max-width:760px;margin:0 auto;background:#ffffff;border:1px solid #e5e7eb;border-radius:12px;padding:20px">
    <h2 style="margin:0 0 4px">Analista · Scan {_text(session)}</h2>
    <p style="margin:0 0 12px"><strong>Estado del informe:</strong> {_text(report_detail)}</p>
    <p style="margin:0 0 12px"><strong>Régimen de mercado (informativo):</strong> {_text(regime_text)}</p>
    <p style="margin:0 0 12px"><strong>Rotación sectorial (top 5):</strong> {_text(rotation_text)}</p>
    <p style="margin:0 0 12px;color:#6b7280">Estado <strong>{_text(status)}</strong> · universo {_text(payload.get('universe_count'))} ·
      discovery {_text(payload.get('discovery_count'))} · señales {_text(visible_count)} visibles de {_text(total_count)}</p>
    <p style="margin:0 0 12px">Ingesta: <strong>{_text(ingestion.get('source') or ingestion.get('feed') or '—')}</strong>
      ({_text(ingestion.get('status', '—'))})</p>
    <p style="margin:0 0 12px">Señales por estado: {_text(count_text)}</p>
    <table style="border-collapse:collapse;width:100%;font-size:13px">
      <thead>
        <tr style="text-align:left;color:#374151">
          <th style="padding:6px 8px;border-bottom:2px solid #d1d5db">Ticker</th>
          <th style="padding:6px 8px;border-bottom:2px solid #d1d5db">Estado</th>
          <th style="padding:6px 8px;border-bottom:2px solid #d1d5db">Setup</th>
          <th style="padding:6px 8px;border-bottom:2px solid #d1d5db">Setup Q</th>
          <th style="padding:6px 8px;border-bottom:2px solid #d1d5db">Trigger</th>
          <th style="padding:6px 8px;border-bottom:2px solid #d1d5db">Stop</th>
          <th style="padding:6px 8px;border-bottom:2px solid #d1d5db">Target</th>
          <th style="padding:6px 8px;border-bottom:2px solid #d1d5db">Sector</th>
          <th style="padding:6px 8px;border-bottom:2px solid #d1d5db">RSI14</th>
        </tr>
      </thead>
      <tbody>
        {''.join(rows) or "<tr><td colspan='9' style='padding:12px;color:#6b7280'>Sin señales en esta corrida.</td></tr>"}
      </tbody>
    </table>
    <p style="margin:12px 0 0;color:#6b7280;font-size:12px">Mostrando {len(shown)} de {_text(visible_count)} visibles
      ({_text(total_count)} totales). El feed MDE no es execution-grade: sin refresco SIP los setups quedan en DATA_BLOCKED.</p>
    {link}
  </div>
</body>
</html>"""
    return subject, text, html_body


def send_email(
    subject: str,
    text: str,
    html_body: str,
    *,
    recipient: str,
    sender: str,
    password: str,
    host: str,
    port: int,
) -> None:
    message = EmailMessage()
    message["From"] = sender
    message["To"] = recipient
    message["Subject"] = subject
    message.set_content(text)
    message.add_alternative(html_body, subtype="html")
    if port == 465:
        with smtplib.SMTP_SSL(host, port, context=ssl.create_default_context(), timeout=30) as smtp:
            smtp.login(sender, password)
            smtp.send_message(message)
        return
    with smtplib.SMTP(host, port, timeout=30) as smtp:
        smtp.ehlo()
        smtp.starttls(context=ssl.create_default_context())
        smtp.ehlo()
        smtp.login(sender, password)
        smtp.send_message(message)


def main() -> int:
    parser = argparse.ArgumentParser(description="Email the institutional scan report")
    parser.add_argument("--input", type=Path, default=Path("reports/latest_scan.json"))
    parser.add_argument("--run-url", default=os.getenv("ANALISTA_RUN_URL", ""))
    parser.add_argument("--dry-run", action="store_true", help="print the email instead of sending it")
    args = parser.parse_args()
    payload = json.loads(args.input.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise SystemExit("expected an institutional scan JSON object")
    subject, text, html_body = compose(payload, args.run_url)
    if args.dry_run:
        print(subject)
        print()
        print(text)
        return 0
    recipient = os.getenv("ANALISTA_REPORT_EMAIL", "").strip()
    sender = os.getenv("ANALISTA_SMTP_USER", "").strip()
    password = os.getenv("ANALISTA_SMTP_PASSWORD", "").strip()
    host = os.getenv("ANALISTA_SMTP_HOST", "").strip() or "smtp.gmail.com"
    port = int(os.getenv("ANALISTA_SMTP_PORT", "") or 465)
    if not recipient or not sender or not password:
        raise SystemExit("ANALISTA_REPORT_EMAIL, ANALISTA_SMTP_USER and ANALISTA_SMTP_PASSWORD are required")
    try:
        send_email(
            subject,
            text,
            html_body,
            recipient=recipient,
            sender=sender,
            password=password,
            host=host,
            port=port,
        )
    except Exception as exc:  # noqa: BLE001 - surface actionable SMTP message
        raise SystemExit(
            f"Email delivery failed ({type(exc).__name__}: {exc}). "
            "Check ANALISTA_SMTP_HOST/PORT (465 = SSL, 587 = STARTTLS), "
            "ANALISTA_SMTP_USER (full email address) and "
            "ANALISTA_SMTP_PASSWORD (Gmail App Password, 16 chars, no spaces)."
        ) from exc
    print(f"Email sent to {recipient}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
