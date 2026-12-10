"""Run the audited scanner and produce the desk's premarket report."""

import argparse
import json
import os
import smtplib
import ssl
import subprocess
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pandas as pd

from engine.market_clock import NEW_YORK_TZ, XNYS
from tools.cloud_market_input import Drive, sector_context, stage_history


def market_window(now, force=False):
    session = pd.Timestamp(now.astimezone(NEW_YORK_TZ).date())
    if not XNYS.is_session(session):
        return None
    opens = XNYS.session_open(session).to_pydatetime()
    if not force and not opens - timedelta(minutes=100) <= now <= opens - timedelta(minutes=35):
        return None
    return session.date().isoformat(), XNYS.previous_session(session).date().isoformat(), opens


def summarize(scan):
    from contracts.scan_schema import assert_scan_schema

    frame = pd.read_json(scan, dtype={"ticker": str})
    if frame.empty:
        raise ValueError("Scanner ended without auditable rows")
    assert_scan_schema(frame)
    confirmed = frame["signal"].eq("TRIGGER_CONFIRMED")
    if (confirmed & (frame["quote_status"].ne("VALID") | frame["execution_quote_quality"].ne("HIGH"))).any():
        raise ValueError("Confirmed trigger failed quote quality gate")
    signal_counts = dict(Counter(frame["signal"]))
    trust = set(frame["run_trust_status"])
    if "UNUSABLE" in trust:
        return "FAIL", signal_counts, []
    eligible = frame["signal"].isin(["WATCHLIST", "READY_WAIT_TRIGGER", "TRIGGER_CONFIRMED"])
    review = frame.loc[eligible, ["ticker", "signal", "quote_status", "final_trade_score"]]
    review = review.sort_values(["final_trade_score", "ticker"], ascending=[False, True]).head(12)
    return ("PASS" if trust == {"TRUSTED"} else "WARN"), signal_counts, json.loads(review.to_json(orient="records"))


def run(output, force, publish):
    now = datetime.now(timezone.utc)
    window = market_window(now, force)
    if window is None:
        print("Skipped outside the XNYS premarket window")
        return 0
    session, previous, opens = window
    folder = os.getenv("ANALISTA_REPORTS_FOLDER_ID") if publish else None
    report_path = output / f"premarket-{session}.json"
    report = {"session": session, "expected_close": previous, "status": "FAIL",
              "started_at": now.isoformat(), "review": []}
    stage = "drive_input"
    writer = None
    try:
        credentials = os.environ["ANALISTA_DRIVE_SERVICE_ACCOUNT"]
        if publish:
            stage = "drive_report_setup"
            if not folder:
                raise ValueError("Missing report folder")
            writer = Drive(os.getenv("ANALISTA_REPORTS_SERVICE_ACCOUNT") or credentials, publish=True)
            if writer.find(folder, report_path.name, optional=True):
                print("A valid report for this session has already been published")
                return 0
        stage = "drive_input"
        with TemporaryDirectory() as name:
            db = stage_history(Drive(credentials), os.environ["ANALISTA_MARKET_FOLDER_ID"], Path(name), previous)
            report["sector_rotation_21d"] = sector_context(db, previous)
            report["validated_close"] = previous
        stage = "scanner"
        scan = output / "scan.json"
        scan.unlink(missing_ok=True)
        timeout = 35 * 60
        if not force:
            timeout = min(timeout, int((opens - datetime.now(timezone.utc)).total_seconds()) - 180)
        if timeout <= 0:
            raise TimeoutError("Session deadline reached")
        subprocess.run(
            [sys.executable, "run_scanner.py", "--json-out", str(scan.resolve()),
             "--csv-out", str((output / "scan.csv").resolve())],
            cwd=ROOT, check=True, timeout=timeout,
        )
        stage = "quality"
        status, counts, review = summarize(scan)
        if not force and datetime.now(timezone.utc) >= opens:
            raise TimeoutError("Report missed the opening deadline")
        report.update(status=status, signal_counts=counts, review=review)
        if status == "FAIL":
            report["failure_stage"] = "essential_source_health"
    except Exception as error:
        report.update(failure_stage=stage, error_type=type(error).__name__)
        print(f"Premarket failed at {stage} ({type(error).__name__})")
    report["finished_at"] = datetime.now(timezone.utc).isoformat()
    output.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if writer and report["status"] != "FAIL":
        try:
            writer.publish(folder, report_path)
        except Exception as error:
            report.update(status="FAIL", failure_stage="drive_report_publish", error_type=type(error).__name__, review=[])
            report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"Report publication failed ({type(error).__name__})")
    return int(report["status"] == "FAIL")


def email_report(report_path, run_url):
    report = json.loads(report_path.read_text(encoding="utf-8"))
    username = os.environ["ANALISTA_SMTP_USER"]
    recipient = os.environ["ANALISTA_REPORT_EMAIL"]
    password = os.environ["ANALISTA_SMTP_PASSWORD"]
    message = EmailMessage()
    message["From"] = username
    message["To"] = recipient
    message["Subject"] = f"Analista | Premercado {report['session']} | {report['status']}"
    lines = [
        f"Sesión NYSE {report['session']}",
        f"Último cierre verificado: {report.get('validated_close', 'pendiente')}",
        f"Estado: {report['status']}",
    ]
    if report.get("failure_stage"):
        lines.append(f"Etapa del fallo: {report['failure_stage']}")
    if report["status"] != "FAIL":
        lines += ["", "Candidatos para revisión manual"]
        lines += [f"{row['ticker']} | {row['signal']} | cotización {row['quote_status']}" for row in report["review"]]
        lines += ["", "Sectores con mayor retorno medio en 21 sesiones"]
        lines += [f"{row['sector']} | {row['return_21d']:.2%} | {row['assets']} activos"
                  for row in report["sector_rotation_21d"][:5]]
    lines += ["", f"Ejecución e informe completo: {run_url}"]
    message.set_content("\n".join(lines))
    with smtplib.SMTP_SSL(os.getenv("ANALISTA_SMTP_HOST") or "smtp.gmail.com",
                          int(os.getenv("ANALISTA_SMTP_PORT") or "465"),
                          context=ssl.create_default_context(), timeout=30) as smtp:
        smtp.login(username, password)
        smtp.send_message(message)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=Path("cloud-output"))
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--publish", action="store_true")
    parser.add_argument("--email", action="store_true")
    args = parser.parse_args()
    if not args.email:
        return run(args.output, args.force, args.publish)
    for report in sorted(args.output.glob("premarket-*.json")):
        try:
            email_report(report, os.environ["ANALISTA_RUN_URL"])
        except Exception as error:
            print(f"Email delivery failed ({type(error).__name__})")
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
