from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.market_clock import evaluate_scheduled_slot, is_nyse_session, session_open


def main() -> int:
    assert is_nyse_session(datetime(2026, 7, 17).date())
    assert not is_nyse_session(datetime(2026, 7, 4).date())
    summer = evaluate_scheduled_slot("20 13 * * 1-5", datetime(2026, 7, 20, 13, 20, tzinfo=timezone.utc))
    assert summer.should_run and summer.scheduled_for_et.startswith("2026-07-20T09:20")
    wrong_summer = evaluate_scheduled_slot("20 14 * * 1-5", datetime(2026, 7, 20, 14, 20, tzinfo=timezone.utc))
    assert not wrong_summer.should_run and wrong_summer.reason == "inactive_dst_slot"
    winter = evaluate_scheduled_slot("20 14 * * 1-5", datetime(2026, 1, 5, 14, 20, tzinfo=timezone.utc))
    assert winter.should_run and winter.scheduled_for_et.startswith("2026-01-05T09:20")
    summer_morning = evaluate_scheduled_slot(
        "0 12 * * 1-5", datetime(2026, 7, 20, 12, 0, tzinfo=timezone.utc),
        target_hour=8, target_minute=0,
    )
    assert summer_morning.should_run and summer_morning.scheduled_for_et.startswith("2026-07-20T08:00")
    winter_morning = evaluate_scheduled_slot(
        "0 13 * * 1-5", datetime(2026, 1, 5, 13, 0, tzinfo=timezone.utc),
        target_hour=8, target_minute=0,
    )
    assert winter_morning.should_run and winter_morning.scheduled_for_et.startswith("2026-01-05T08:00")
    late = evaluate_scheduled_slot("20 14 * * 1-5", datetime(2026, 1, 5, 16, 0, tzinfo=timezone.utc))
    assert not late.should_run and late.reason == "outside_window"
    holiday = evaluate_scheduled_slot("20 14 * * 1-5", datetime(2026, 12, 25, 14, 20, tzinfo=timezone.utc))
    assert not holiday.should_run and holiday.reason == "nyse_closed"
    opened = session_open(datetime(2026, 1, 5).date())
    assert opened.hour == 9 and opened.minute == 30
    print("OK: XNYS calendar, DST slots and 08:00 ET gate validated")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
