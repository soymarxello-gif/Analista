from datetime import datetime, timezone

from engine.market_clock import NEW_YORK_TZ, evaluate_scheduled_slot, is_nyse_session, session_open

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.market_clock import evaluate_scheduled_slot


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Analista once at 08:00 America/New_York")
    parser.add_argument("--scheduled-slot", default=None)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--config", default=None)
    parser.add_argument("--ingest-live", action="store_true")
    parser.add_argument("--source", choices=("alpaca", "auto", "mde"), default="alpaca")
    parser.add_argument("--mde-db", default=None)
    parser.add_argument("--mde-latest-bar-date", default=None)
    parser.add_argument("--refresh-candidates", action="store_true")
    parser.add_argument("--json-out", default=None)
    parser.add_argument("--json-out", default=None)
    parser.add_argument("--target-hour", type=int, default=8)
    parser.add_argument("--target-minute", type=int, default=0)
    parser.add_argument("--max-delay-minutes", type=int, default=30)
    args = parser.parse_args()
    gate = evaluate_scheduled_slot(args.scheduled_slot)
    gate = evaluate_scheduled_slot(
        args.scheduled_slot,
        target_hour=args.target_hour,
        target_minute=args.target_minute,
        max_delay_minutes=args.max_delay_minutes,
    )
    print(f"NYSE schedule gate: run={gate.should_run} reason={gate.reason} target={gate.scheduled_for_et}")
    if not gate.should_run and not args.force:
        return 0
    command = [sys.executable, str(ROOT / "run_scanner.py")]
    if args.config:
        command.extend(["--config", args.config])
    if args.ingest_live:
        command.append("--ingest-live")
    if args.source != "alpaca":
        command.extend(["--source", args.source])
    if args.mde_db:
        command.extend(["--mde-db", args.mde_db])
    if args.mde_latest_bar_date:
        command.extend(["--mde-latest-bar-date", args.mde_latest_bar_date])
    if args.refresh_candidates:
        command.append("--refresh-candidates")  
    if args.json_out:
        command.extend(["--json-out", args.json_out])
    code = subprocess.run(command, cwd=ROOT, check=False).returncode
    if not args.force and code == 0:
        now = datetime.now(timezone.utc)
        today = now.astimezone(NEW_YORK_TZ).date()
        if is_nyse_session(today) and now >= session_open(today):
            print("Report missed the opening deadline (XNYS session already open)")
            return 1
    return code


if __name__ == "__main__":
    raise SystemExit(main())
