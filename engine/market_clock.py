from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import exchange_calendars as xcals
import pandas as pd

NEW_YORK_TZ = ZoneInfo("America/New_York")
UTC = timezone.utc
XNYS = xcals.get_calendar("XNYS")


@dataclass(frozen=True)
class ScheduledGate:
    should_run: bool
    reason: str
    market_date: str
    scheduled_for_et: str


def is_nyse_session(day: date) -> bool:
    return bool(XNYS.is_session(pd.Timestamp(day)))


def scheduled_time_et(day: date, hour: int = 9, minute: int = 20) -> datetime:
    return datetime.combine(day, time(hour, minute), tzinfo=NEW_YORK_TZ)


def evaluate_scheduled_slot(
    slot: str | None,
    now_utc: datetime | None = None,
    *,
    target_hour: int = 9,
    target_minute: int = 20,
    max_delay_minutes: int | None = 30,
) -> ScheduledGate:
    now = (now_utc or datetime.now(UTC)).astimezone(UTC)
    market_day = now.astimezone(NEW_YORK_TZ).date()
    target = scheduled_time_et(market_day, target_hour, target_minute)
    target_utc = target.astimezone(UTC)
    if not is_nyse_session(market_day):
        return ScheduledGate(False, "nyse_closed", market_day.isoformat(), target.isoformat())
    expected_slot = f"{target_utc.minute} {target_utc.hour} * * 1-5"
    if slot and slot.strip() != expected_slot:
        return ScheduledGate(False, "inactive_dst_slot", market_day.isoformat(), target.isoformat())
    if max_delay_minutes is not None and now > target_utc + timedelta(minutes=max_delay_minutes):
        return ScheduledGate(False, "outside_window", market_day.isoformat(), target.isoformat())
    return ScheduledGate(True, "scheduled_nyse_premarket_run", market_day.isoformat(), target.isoformat())


def session_open(day: date) -> datetime:
    session = pd.Timestamp(day)
    return XNYS.session_open(session).to_pydatetime().astimezone(NEW_YORK_TZ)


DAILY_BAR_FINALIZE_GRACE_MINUTES = 20


def session_close(day: date) -> datetime:
    session = pd.Timestamp(day)
    return XNYS.session_close(session).to_pydatetime().astimezone(NEW_YORK_TZ)


def is_daily_bar_final(day: date, now: datetime) -> bool:
    """True when ``day``'s daily bar is final (session close + 20 min grace).

    Mirrors MDE's CLOSED_DAILY_ONLY policy: a session that has not closed yet
    yields a partial intraday bar that must not feed the indicators.
    Non-session days carry no intraday bar and are not filtered here.
    """
    if not is_nyse_session(day):
        return True
    close = session_close(day).astimezone(UTC)
    return now.astimezone(UTC) >= close + timedelta(minutes=DAILY_BAR_FINALIZE_GRACE_MINUTES)
