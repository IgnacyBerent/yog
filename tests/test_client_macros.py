from __future__ import annotations

from datetime import date, datetime
from typing import TYPE_CHECKING

import pandas as pd

from yog.client import Client

if TYPE_CHECKING:
    import pytest

COLUMNS = ["code", "timestamp", "value"]
Call = tuple[object, object, object]


def _client(
    monkeypatch: pytest.MonkeyPatch, observations: pd.DataFrame
) -> tuple[Client, list[Call]]:
    """Return a client whose ``series`` gives ``observations``, and its calls."""
    client = Client("postgresql+psycopg://user@localhost/db")
    calls: list[Call] = []

    def series(
        codes: str | list[str],
        start: str | date | datetime | None = None,
        end: str | date | datetime | None = None,
    ) -> pd.DataFrame:
        calls.append((codes, start, end))
        return observations

    monkeypatch.setattr(client, "series", series)
    return client, calls


def _empty_observations() -> pd.DataFrame:
    return pd.DataFrame(columns=["provider", "code", "obs_date", "value"])


def test_macros_put_the_observation_date_at_eastern_midnight(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    observations = pd.DataFrame(
        {
            "provider": ["alpha_vantage", "fred"],
            "code": ["CPI", "VIXCLS"],
            "obs_date": pd.to_datetime(["2024-01-01", "2024-07-01"]),
            "value": [308.4, 12.5],
        }
    )
    client, _ = _client(monkeypatch, observations)
    macros = client.macros(["CPI", "VIXCLS"])

    assert macros.columns.tolist() == COLUMNS
    assert macros["code"].tolist() == ["CPI", "VIXCLS"]
    assert macros["value"].tolist() == [308.4, 12.5]
    # 00:00 EST is 05:00 UTC; 00:00 EDT is 04:00 UTC.
    assert macros["timestamp"].tolist() == [
        pd.Timestamp("2024-01-01 05:00", tz="UTC"),
        pd.Timestamp("2024-07-01 04:00", tz="UTC"),
    ]


def test_macros_give_an_empty_frame_without_observations(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _ = _client(monkeypatch, _empty_observations())
    macros = client.macros("CPI")

    assert macros.empty
    assert macros.columns.tolist() == COLUMNS
    assert str(macros["timestamp"].dt.tz) == "UTC"


def test_macros_pass_the_boundaries_to_series(monkeypatch: pytest.MonkeyPatch) -> None:
    client, calls = _client(monkeypatch, _empty_observations())
    client.macros(["CPI"], start="2020-01-01", end=date(2021, 1, 1))

    assert calls == [(["CPI"], "2020-01-01", date(2021, 1, 1))]
