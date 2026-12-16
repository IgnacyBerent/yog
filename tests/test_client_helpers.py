from __future__ import annotations

from datetime import UTC, date, datetime, time

import pandas as pd
import pytest

from yog.client import _as_date, _as_datetime, _bucket_shift_minutes, _session_rows
from yog.enums import TradingSession


def test_as_date_accepts_strings_dates_and_datetimes() -> None:
    assert _as_date("2024-01-02") == date(2024, 1, 2)
    assert _as_date(date(2024, 1, 2)) == date(2024, 1, 2)
    assert _as_date(datetime(2024, 1, 2, 15, 30, tzinfo=UTC)) == date(2024, 1, 2)
    assert _as_date(None) is None


def test_as_datetime_treats_date_only_as_start_of_eastern_day() -> None:
    # 00:00 EST is 05:00 UTC.
    assert _as_datetime("2024-01-02") == datetime(2024, 1, 2, 5, tzinfo=UTC)
    assert _as_datetime(date(2024, 1, 2)) == datetime(2024, 1, 2, 5, tzinfo=UTC)
    # 00:00 EDT is 04:00 UTC.
    assert _as_datetime(date(2024, 7, 2)) == datetime(2024, 7, 2, 4, tzinfo=UTC)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2024-01-02", datetime(2024, 1, 3, 4, 59, 59, 999999, tzinfo=UTC)),
        (date(2024, 1, 2), datetime(2024, 1, 3, 4, 59, 59, 999999, tzinfo=UTC)),
        (date(2024, 7, 2), datetime(2024, 7, 3, 3, 59, 59, 999999, tzinfo=UTC)),
    ],
)
def test_as_datetime_end_of_day_expands_to_end_of_eastern_day(
    value: str | date, expected: datetime
) -> None:
    assert _as_datetime(value, end_of_day=True) == expected


def test_as_datetime_keeps_explicit_timestamps() -> None:
    # Explicit times are never expanded even when end_of_day is requested.
    value = datetime(2024, 1, 2, 16, 0, tzinfo=UTC)
    assert _as_datetime(value, end_of_day=True) == value
    # A naive time is US/Eastern: 16:00 EST is 21:00 UTC.
    assert _as_datetime("2024-01-02T16:00:00", end_of_day=True) == datetime(
        2024, 1, 2, 21, 0, tzinfo=UTC
    )


def test_as_datetime_normalises_to_utc() -> None:
    assert _as_datetime("2024-01-02T16:00:00+01:00") == datetime(2024, 1, 2, 15, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("day_end", "expected"),
    [(time(0, 0), 0), (time(16, 0), 480), (time(20, 0), 240), (time(23, 30), 30)],
)
def test_bucket_shift_moves_day_end_to_midnight(day_end: time, expected: int) -> None:
    assert _bucket_shift_minutes(day_end) == expected


def _minute_bars(*local: str) -> pd.DataFrame:
    ts = pd.to_datetime(list(local)).tz_localize("America/New_York").tz_convert(UTC)
    return pd.DataFrame({"symbol": "SPY", "ts": ts, "close": range(len(ts))})


@pytest.mark.parametrize(
    ("session", "expected"),
    [
        (TradingSession.REGULAR, ["09:30", "15:59"]),
        (TradingSession.EXTENDED, ["04:00", "09:29", "09:30", "15:59", "16:00", "19:59"]),
    ],
)
def test_session_rows_keep_the_session_window(session: TradingSession, expected: list[str]) -> None:
    clocks = ("03:59", "04:00", "09:29", "09:30", "15:59", "16:00", "19:59", "20:00")
    bars = _minute_bars(*(f"2024-01-03 {clock}" for clock in clocks))
    kept = _session_rows(bars, session)
    clock = kept["ts"].dt.tz_convert("America/New_York").dt.strftime("%H:%M")
    assert clock.tolist() == expected


@pytest.mark.parametrize(
    ("session", "expected"),
    [
        (TradingSession.REGULAR, ["12:59"]),
        (TradingSession.EXTENDED, ["12:59", "13:00", "16:59"]),
    ],
)
def test_session_rows_use_the_early_close(session: TradingSession, expected: list[str]) -> None:
    # 2024-11-29 is the early-close day after Thanksgiving.
    bars = _minute_bars(*(f"2024-11-29 {clock}" for clock in ("12:59", "13:00", "16:59", "17:00")))
    kept = _session_rows(bars, session)
    clock = kept["ts"].dt.tz_convert("America/New_York").dt.strftime("%H:%M")
    assert clock.tolist() == expected
