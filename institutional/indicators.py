"""Complete technical indicator set for Analista.

Analista is the single calculation engine: MDE provides the filtered dataset
(universe, adjusted daily bars, market cap, reference instruments) and this
module derives every technical indicator used for discovery, research and audit.

Formulas mirror the Market Data Engine set (RSI 6/14 EWM, SMA 20/50/150/200,
EMA 20/50/200, MACD 12/26/9, OBV, ATR14, momentum, relative volume, returns,
stochastic 14/3/3) so historical outputs remain comparable.
"""

from __future__ import annotations

import math
from functools import lru_cache

import exchange_calendars as xcals
import numpy as np
import pandas as pd

from .models import PriceBar

INDICATOR_VERSION = "technical-indicators-1"

XNYS = xcals.get_calendar("XNYS")
WEEKLY_MACD_KEYS = (
    "weekly_period_end",
    "weekly_macd_line",
    "weekly_macd_signal",
    "weekly_macd_hist",
    "weekly_macd_hist_delta",
)

RETURN_PERIODS = (1, 5, 21, 63, 126, 252)
SMA_PERIODS = (20, 50, 150, 200)
MOMENTUM_PERIODS = (10, 20, 63, 126, 252)


def _rsi(close: pd.Series, period: int) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    avg_loss = loss.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    rsi = 100 - (100 / (1 + rs))
    return rsi.mask((avg_loss == 0) & (avg_gain > 0), 100)


def _atr(frame: pd.DataFrame, period: int) -> pd.Series:
    previous_close = frame["close"].shift(1)
    true_range = pd.concat(
        [
            frame["high"] - frame["low"],
            (frame["high"] - previous_close).abs(),
            (frame["low"] - previous_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return true_range.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()


def wilder_atr(bars: list[PriceBar], period: int) -> float:
    """Wilder's ATR (EWM alpha=1/period) over a bar list, latest value."""
    if len(bars) < period + 1:
        raise ValueError(f"at least {period + 1} bars required")
    frame = pd.DataFrame(
        {
            "high": [float(bar.high) for bar in bars],
            "low": [float(bar.low) for bar in bars],
            "close": [float(bar.close) for bar in bars],
        }
    )
    return float(_atr(frame, period).iloc[-1])


def _obv(close: pd.Series, volume: pd.Series) -> pd.Series:
    direction = np.sign(close.diff()).fillna(0)
    return (direction * volume).cumsum()


def ema(values: list[float], period: int) -> float:
    """Exponential moving average (pandas-EWM convention: first value seed)."""
    if len(values) < period:
        raise ValueError(f"at least {period} values required")
    alpha = 2.0 / (period + 1.0)
    value = float(values[0])
    for current in values[1:]:
        value = alpha * float(current) + (1.0 - alpha) * value
    return value


def calendar_weekly_closes(bars: list[PriceBar]) -> list[float]:
    """Weekly (W-FRI) last closes aligned to the session calendar weeks."""
    if not bars:
        return []
    frame = pd.DataFrame(
        {"close": [bar.close for bar in bars]},
        index=pd.DatetimeIndex([bar.session for bar in bars]),
    )
    return frame["close"].resample("W-FRI").last().dropna().astype(float).tolist()


def weekly_trend(bars: list[PriceBar], *, fast: int = 10, slow: int = 30) -> str:
    """Weekly trend from W-FRI closes vs EMA10/EMA30."""
    weekly = calendar_weekly_closes(bars)
    if len(weekly) < slow:
        return "UNKNOWN"
    fast_ema = ema(weekly, fast)
    slow_ema = ema(weekly, slow)
    if weekly[-1] > fast_ema > slow_ema:
        return "UP"
    if weekly[-1] < fast_ema < slow_ema:
        return "DOWN"
    return "SIDEWAYS"


def relative_return(asset: list[float], benchmark: list[float], sessions: int) -> float | None:
    """Return difference (%) versus a benchmark over a number of sessions."""
    if len(asset) <= sessions or len(benchmark) <= sessions:
        return None
    asset_return = asset[-1] / asset[-sessions - 1] - 1.0
    benchmark_return = benchmark[-1] / benchmark[-sessions - 1] - 1.0
    return (asset_return - benchmark_return) * 100.0


def relative_return_aligned(
    asset: list[PriceBar],
    benchmark: list[PriceBar],
    sessions: int,
) -> float | None:
    """Return difference (%) versus a benchmark over ``sessions``, aligned by session date.

    Positional indexing silently shifts the benchmark when one series is missing a bar.
    """
    if len(asset) <= sessions or len(benchmark) <= sessions:
        return None
    benchmark_by_date = {bar.session.date(): bar.close for bar in benchmark}
    end, start = asset[-1], asset[-sessions - 1]
    end_date, start_date = end.session.date(), start.session.date()
    if end_date not in benchmark_by_date or start_date not in benchmark_by_date:
        return None
    asset_return = end.close / start.close - 1.0
    benchmark_return = benchmark_by_date[end_date] / benchmark_by_date[start_date] - 1.0
    return (asset_return - benchmark_return) * 100.0


def compute_indicators(bars: list[PriceBar]) -> pd.DataFrame:
    """Return one row per session with the complete indicator set."""
    if not bars:
        raise ValueError("at least one bar is required")

    frame = pd.DataFrame(
        {
            "session": [bar.session for bar in bars],
            "open": [float(bar.open) for bar in bars],
            "high": [float(bar.high) for bar in bars],
            "low": [float(bar.low) for bar in bars],
            "close": [float(bar.close) for bar in bars],
            "volume": [float(bar.volume) for bar in bars],
            "adjusted": [bool(bar.adjusted) for bar in bars],
            "raw_close": [bar.raw_close for bar in bars],
            "adjustment_factor": [bar.adjustment_factor for bar in bars],
        }
    ).sort_values("session").reset_index(drop=True)

    close = frame["close"]
    volume = frame["volume"]
    out = pd.DataFrame({"session": frame["session"]})

    out["close"] = close
    out["volume"] = volume
    raw_close_series = pd.to_numeric(frame["raw_close"], errors="coerce")
    factor_series = pd.to_numeric(frame["adjustment_factor"], errors="coerce")
    effective_raw = raw_close_series.where(raw_close_series.gt(0), close)
    out["dollar_volume"] = effective_raw * volume
    for period in RETURN_PERIODS:
        out[f"return_{period}d"] = close.pct_change(period)
    for period in SMA_PERIODS:
        out[f"sma_{period}"] = close.rolling(period, min_periods=period).mean()
    out["ema_20"] = close.ewm(span=20, adjust=False, min_periods=20).mean()
    out["ema_50"] = close.ewm(span=50, adjust=False, min_periods=50).mean()
    out["ema_200"] = close.ewm(span=200, adjust=False, min_periods=200).mean()
    out["rsi_6"] = _rsi(close, 6)
    out["rsi_14"] = _rsi(close, 14)
    out["obv"] = _obv(close, volume)
    out["atr_14"] = _atr(frame, 14)
    out["atr_pct_14"] = out["atr_14"] / close.replace(0, np.nan)
    for period in MOMENTUM_PERIODS:
        out[f"mom_{period}"] = close.diff(period)
    out["rel_volume_20"] = volume / volume.rolling(20, min_periods=20).mean()
    out["range_pct"] = (frame["high"] - frame["low"]) / close.replace(0, np.nan)
    out["close_position_in_range"] = (close - frame["low"]) / (
        frame["high"] - frame["low"]
    ).replace(0, np.nan)

    ema_fast = close.ewm(span=12, adjust=False, min_periods=12).mean()
    ema_slow = close.ewm(span=26, adjust=False, min_periods=26).mean()
    out["macd_line"] = ema_fast - ema_slow
    out["macd_signal"] = out["macd_line"].ewm(span=9, adjust=False, min_periods=9).mean()
    out["macd_hist"] = out["macd_line"] - out["macd_signal"]

    low_14 = frame["low"].rolling(14, min_periods=14).min()
    high_14 = frame["high"].rolling(14, min_periods=14).max()
    fast_k = 100.0 * (close - low_14) / (high_14 - low_14).replace(0, np.nan)
    out["stoch_k_14_3_3"] = fast_k.rolling(3, min_periods=3).mean()
    out["stoch_d_14_3_3"] = out["stoch_k_14_3_3"].rolling(3, min_periods=3).mean()

    out["price_basis"] = [
        "adjusted_close" if flag else "raw_close_fallback" for flag in frame["adjusted"]
    ]
    out["adjustment_factor"] = factor_series.where(factor_series.gt(0), close / effective_raw)
    return out.replace([np.inf, -np.inf], np.nan)


def _clean(value: object) -> float | str | None:
    if value is None or isinstance(value, str):
        return value
    if isinstance(value, (int, float, np.integer, np.floating)):
        number = float(value)
        return None if math.isnan(number) or math.isinf(number) else number
    return value


@lru_cache(maxsize=32)
def last_completed_week_end(latest_market_date: str) -> pd.Timestamp:
    """Friday label of the latest fully completed XNYS week (mirrors MDE)."""
    latest = pd.Timestamp(latest_market_date).normalize()
    period = latest.to_period("W-FRI")
    sessions = XNYS.sessions_in_range(period.start_time.normalize(), period.end_time.normalize())
    if len(sessions):
        final_session = pd.Timestamp(sessions[-1]).tz_localize(None).normalize()
        if latest >= final_session:
            return period.end_time.normalize()
    return (period - 1).end_time.normalize()


def weekly_macd(
    bars: list[PriceBar],
    *,
    fast: int = 12,
    slow: int = 26,
    signal: int = 9,
) -> dict[str, float | str | None]:
    """Latest weekly MACD (W-FRI, completed weeks) over the adjusted close."""
    empty: dict[str, float | str | None] = {key: None for key in WEEKLY_MACD_KEYS}
    if not bars:
        return empty

    frame = pd.DataFrame(
        {
            "session": [bar.session for bar in bars],
            "close": [float(bar.close) for bar in bars],
        }
    ).sort_values("session").reset_index(drop=True)

    sessions = (
        pd.to_datetime(frame["session"])
        .dt.tz_convert("America/New_York")
        .dt.tz_localize(None)
    )
    dates = sessions.dt.normalize()
    week_end = dates.dt.to_period("W-FRI").dt.end_time.dt.normalize()

    cutoff = last_completed_week_end(dates.max().date().isoformat())
    work = pd.DataFrame({"close": frame["close"], "week_end": week_end})
    work = work.loc[work["week_end"] <= cutoff]
    if work.empty:
        return empty

    weekly = work.groupby("week_end", sort=True).tail(1).reset_index(drop=True)
    closes = weekly["close"].astype(float)
    line = (
        closes.ewm(span=fast, adjust=False, min_periods=fast).mean()
        - closes.ewm(span=slow, adjust=False, min_periods=slow).mean()
    )
    sig = line.ewm(span=signal, adjust=False, min_periods=signal).mean()
    hist = line - sig
    delta = hist.diff()
    return {
        "weekly_period_end": weekly["week_end"].iloc[-1].date().isoformat(),
        "weekly_macd_line": _clean(line.iloc[-1]),
        "weekly_macd_signal": _clean(sig.iloc[-1]),
        "weekly_macd_hist": _clean(hist.iloc[-1]),
        "weekly_macd_hist_delta": _clean(delta.iloc[-1]),
    }


def latest_indicators(bars: list[PriceBar]) -> dict[str, float | str | None]:
    """Return the indicator snapshot for the most recent session."""
    frame = compute_indicators(bars)
    row = frame.iloc[-1]
    snapshot: dict[str, float | str | None] = {"session": row["session"].isoformat()}
    for column in frame.columns:
        if column == "session":
            continue
        snapshot[column] = _clean(row[column])
    snapshot.update(weekly_macd(bars))
    return snapshot
