"""Stage a validated Market Data Engine publication from Drive for the scanner."""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pandas as pd  # noqa: E402

from engine.market_clock import NEW_YORK_TZ, XNYS, is_daily_bar_final  # noqa: E402
from tools.cloud_market_input import Drive, stage_history  # noqa: E402


def expected_close(now: datetime | None = None) -> str:
    """Date (ISO) of the last completed XNYS session, tolerating non-session days.

    Mirrors MDE's CLOSED_DAILY_ONLY policy: the session bar is only final after
    the close + 20 min grace; before that the last completed session is the
    previous one.
    """
    current = now or datetime.now(NEW_YORK_TZ)
    if current.tzinfo is None:
        current = current.replace(tzinfo=NEW_YORK_TZ)
    stamp = pd.Timestamp(current.astimezone(NEW_YORK_TZ))
    today = pd.Timestamp(stamp.date())
    if XNYS.is_session(today):
        if is_daily_bar_final(today.date(), current):
            return today.date().isoformat()
        return XNYS.previous_session(today).date().isoformat()
    # Feriado o fin de semana: la última sesión estrictamente anterior
    return XNYS.date_to_session(today, direction="previous").date().isoformat()

def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workdir", default=".mde")
    parser.add_argument("--folder", default=os.getenv("ANALISTA_MARKET_FOLDER_ID"))
    args = parser.parse_args()
    if not args.folder:
        raise SystemExit("ANALISTA_MARKET_FOLDER_ID is required")
    workdir = Path(args.workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    expected = expected_close()
    db = stage_history(Drive(os.environ["ANALISTA_DRIVE_SERVICE_ACCOUNT"]), args.folder, workdir, expected)
    print(json.dumps({"ok": True, "db": str(db), "latest_bar_date": expected}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
