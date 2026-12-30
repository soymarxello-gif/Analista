from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from tools.mde_stage import expected_close

NY = ZoneInfo("America/New_York")


def test_expected_close_handles_nyse_holiday():
    # 2026-12-25 es feriado XNYS; la última sesión cerrada es 2026-12-24
    assert expected_close(datetime(2026, 12, 25, 10, 0, tzinfo=NY)) == "2026-12-24"


def test_expected_close_handles_weekend():
    # sábado 2026-07-18 -> viernes 2026-07-17 (sesión)
    assert expected_close(datetime(2026, 7, 18, 10, 0, tzinfo=NY)) == "2026-07-17"


def test_expected_close_returns_today_after_session_close():
    # 2026-12-24 es sesión (cierre temprano); a las 17:00 ET la barra ya está completa
    assert expected_close(datetime(2026, 12, 24, 17, 0, tzinfo=NY)) == "2026-12-24"


def test_expected_close_returns_previous_session_before_close():
    # 2026-12-24 a las 10:00 ET (antes del cierre) -> sesión previa 2026-12-23
    assert expected_close(datetime(2026, 12, 24, 10, 0, tzinfo=NY)) == "2026-12-23"


def test_expected_close_waits_for_finalize_grace_after_close():
    # 2026-12-30 es sesión (cierre 16:00 ET); a las 16:10 la barra aún no es final
    assert expected_close(datetime(2026, 12, 30, 16, 10, tzinfo=NY)) == "2026-12-29"


def test_expected_close_returns_today_after_finalize_grace():
    assert expected_close(datetime(2026, 12, 30, 16, 20, tzinfo=NY)) == "2026-12-30"
