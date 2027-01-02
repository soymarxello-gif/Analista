"""Persist Analista institutional state (signals/outcomes) in Drive between runs (H9/N1)."""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from pathlib import Path

STATE_TABLES = ("signal_events", "outcomes", "shadow_runs")
STATE_NAME = "institutional_state.db"


def _drive(publish: bool):
    """Create the Drive client; works both as a module and as `python tools/state_sync.py`."""
    root = str(Path(__file__).resolve().parents[1])
    if root not in sys.path:
        sys.path.insert(0, root)
    from tools.cloud_market_input import Drive

    return Drive(os.environ["ANALISTA_DRIVE_SERVICE_ACCOUNT"], publish=publish)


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


def _row_count(state_path: str | Path) -> int:
    path = Path(state_path)
    if not path.exists():
        return 0
    conn = sqlite3.connect(path)
    try:
        total = 0
        for table in STATE_TABLES:
            exists = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
            ).fetchone()
            if exists:
                total += conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]  # nosec B608
        return total
    finally:
        conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Persist Analista institutional state in Drive")
    parser.add_argument("action", choices=("download", "upload"))
    parser.add_argument("--store", default="cache/institutional.db")
    parser.add_argument("--state", default="state/institutional_state.db")
    parser.add_argument("--upload-file", default="state/upload/institutional_state.db")
    parser.add_argument("--folder", default=os.getenv("ANALISTA_MARKET_FOLDER_ID"))
    parser.add_argument("--force", action="store_true", help="Allow upload without a successful download")
    args = parser.parse_args()

    state = Path(args.state)
    marker = state.with_name(state.name + ".downloaded")
    drive = _drive(publish=args.action == "upload")

    if args.action == "download":
        item = drive.find(args.folder, STATE_NAME, optional=True)
        marker.parent.mkdir(parents=True, exist_ok=True)
        if not item:
            print("no prior state in Drive")
            marker.write_text("absent\n", encoding="utf-8")
            return 0
        drive.download(item, state)
        marker.write_text("ok\n", encoding="utf-8")
        print(f"downloaded state -> {args.state}")
        return 0

    if not marker.exists() and not args.force:
        print("refusing upload: state was not downloaded in this run", file=sys.stderr)
        return 3
    uploaded = Path(args.upload_file)
    exported = export_state(args.store, uploaded)
    previous = _row_count(state)
    if previous and exported < previous:
        print(f"refusing upload: {exported} rows < {previous} downloaded rows", file=sys.stderr)
        return 4
    drive.replace(args.folder, uploaded)
    print(f"uploaded state ({exported} rows) <- {args.store}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
