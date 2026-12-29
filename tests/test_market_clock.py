from __future__ import annotations

from datetime import date, datetime, timezone

from engine.market_clock import is_daily_bar_final


def test_daily_bar_final_requires_session_close_plus_grace():
    # 2026-07-21 (martes): cierre 16:00 ET = 20:00 UTC
    assert not is_daily_bar_final(date(2026, 7, 21), datetime(2026, 7, 21, 19, 0, tzinfo=timezone.utc))
    assert not is_daily_bar_final(date(2026, 7, 21), datetime(2026, 7, 21, 20, 0, tzinfo=timezone.utc))
    assert not is_daily_bar_final(date(2026, 7, 21), datetime(2026, 7, 21, 20, 19, tzinfo=timezone.utc))
    assert is_daily_bar_final(date(2026, 7, 21), datetime(2026, 7, 21, 20, 20, tzinfo=timezone.utc))
    # fin de semana: no hay sesión que esperar
    assert is_daily_bar_final(date(2026, 7, 25), datetime(2026, 7, 25, 12, 0, tzinfo=timezone.utc))
