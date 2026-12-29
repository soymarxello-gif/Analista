from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from engine.market_clock import evaluate_scheduled_slot

ROOT = Path(__file__).resolve().parents[1]


def test_dispatch_without_slot_uses_the_nyse_premarket_window():
    gate = evaluate_scheduled_slot(
        None, datetime(2026, 12, 28, 13, 0, tzinfo=timezone.utc), target_hour=8, target_minute=0
    )
    assert gate.should_run
    assert gate.reason == "scheduled_nyse_premarket_run"

    late = evaluate_scheduled_slot(
        None, datetime(2026, 12, 28, 15, 0, tzinfo=timezone.utc), target_hour=8, target_minute=0
    )
    assert not late.should_run
    assert late.reason == "outside_window"

    holiday = evaluate_scheduled_slot(
        None, datetime(2026, 12, 25, 13, 0, tzinfo=timezone.utc), target_hour=8, target_minute=0
    )
    assert not holiday.should_run
    assert holiday.reason == "nyse_closed"


def test_workflow_dispatch_forces_on_demand_while_crons_remain_gated():
    text = (ROOT / ".github/workflows/scheduled_scan.yml").read_text(encoding="utf-8")
    assert "workflow_dispatch:" in text
    assert "inputs:" not in text
    assert "FORCE_ARG: ${{ github.event_name == 'workflow_dispatch' && '--force' || '' }}" in text
    assert 'cron: "0 12 * * 1-5"' in text
    assert 'cron: "0 13 * * 1-5"' in text
