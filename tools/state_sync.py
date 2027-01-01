"""Persist Analista institutional state (signals/outcomes) in Drive between runs (H9)."""

from __future__ import annotations

import argparse
import os
import sqlite3
from pathlib import Path

from tools.cloud_market_input import Drive

STATE_TABLES = ("signal_events", "outcomes", "shadow_runs")
STATE_NAME = "analista_institutional_state.db"


def export_state(store_path: str | Path, state_path: str | Path) -> int:
    state = Path(state_path)
    state.parent.mkdir(parents=True, exist_ok=True)
    if state.exists():
        state.unlink()
    conn = sqlite3.connect(store_path)
    conn.execute("ATTACH DATABASE ? AS state_db", (str(state.resolve()),))
    total = 0
    for table in STATE_TABLES:
        conn.execute(f"CREATE TABLE state_db.{table} AS SELECT * FROM main.{table}")  # nosec B608
        total += conn.execute(f"SELECT COUNT(*) FROM state_db.{table}").fetchone()[0]  # nosec B608
    conn.commit()
    conn.execute("DETACH DATABASE state_db")
    conn.close()
    return total


def import_state(store_path: str | Path, state_path: str | Path) -> int:
    state = Path(state_path)
    if not state.exists():
        return 0
    conn = sqlite3.connect(store_path)
    conn.execute("ATTACH DATABASE ? AS state_db", (str(state.resolve()),))
    total = 0
    for table in STATE_TABLES:
        columns = [row[1] for row in conn.execute(f"PRAGMA state_db.table_info({table})")]  # nosec B608
        if not columns:
            continue
        col_list = ", ".join(columns)
        cur = conn.execute(
            f"INSERT OR REPLACE INTO main.{table} ({col_list}) SELECT {col_list} FROM state_db.{table}"  # nosec B608
        )
        total += cur.rowcount
    conn.commit()
    conn.execute("DETACH DATABASE state_db")
    conn.close()
    return total


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("download", "upload"))
    parser.add_argument("--store", default="cache/institutional.db")
    parser.add_argument("--state", default="state/institutional_state.db")
    parser.add_argument("--folder", default=os.getenv("ANALISTA_MARKET_FOLDER_ID"))
    args = parser.parse_args()
    drive = Drive(os.environ["ANALISTA_DRIVE_SERVICE_ACCOUNT"], publish=args.action == "upload")
    if args.action == "download":
        item = drive.find(args.folder, STATE_NAME, optional=True)
        if not item:
            print("no prior state in Drive")
            return 0
        Path(args.state).parent.mkdir(parents=True, exist_ok=True)
        drive.download(item, Path(args.state))
        print(f"downloaded state -> {args.state}")
    else:
        Path(args.state).parent.mkdir(parents=True, exist_ok=True)
        exported = export_state(args.store, args.state)
        drive.replace(args.folder, Path(args.state))
        print(f"uploaded state ({exported} rows) <- {args.store}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
