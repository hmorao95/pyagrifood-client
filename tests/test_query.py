"""This module tests :mod:`pyagrifood.query`: date bounds and year chunks."""

from __future__ import annotations  # For postponed evaluation of annotations

import datetime as dt  # For a date as a bound
from typing import Any  # For bounds of several types

import pandas as pd  # For the expected days and freezing today
import pytest  # For monkeypatching and expected errors

from pyagrifood import query  # For the query helpers under test


def test_bounds(monkeypatch: pytest.MonkeyPatch) -> None:
    """This function checks that period labels cover their period; no end means today."""
    day = pd.Timestamp
    assert query._bounds("2024", "2024") == (day("2024-01-01"), day("2024-12-31"))
    assert query._bounds("2024-Q2", "2024-06") == (
        day("2024-04-01"),
        day("2024-06-30"),
    )
    assert query._bounds(2024, "2024-03-15") == (day("2024-01-01"), day("2024-03-15"))
    assert query._bounds(None, None) is None
    assert query._bounds("", " ") is None
    monkeypatch.setattr(
        pd.Timestamp, "today", classmethod(lambda _cls: day("2025-02-03 10:00"))
    )
    assert query._bounds("2025", None) == (day("2025-01-01"), day("2025-02-03"))
    with pytest.raises(ValueError, match="Give a start"):
        query._bounds(None, "2024")
    with pytest.raises(ValueError, match="is after end"):
        query._bounds("2025", "2024")
    with pytest.raises(ValueError, match="Cannot parse"):
        query._bounds("soon", None)


@pytest.mark.parametrize(
    "text",
    [
        "01/09/2025",
        "05.10.2025",
        "1-9-2025",
        " 1 9 2025 ",
        "01/09/25",
        "01/09/2025 12:00",
    ],
)
def test_bounds_refuse_an_unclear_day(text: str) -> None:
    """This function checks that a day that can be read day first or month first is refused, as start and as end."""
    with pytest.raises(ValueError, match=r"day first or month first.*2025-09-30"):
        query._bounds(text, None)
    with pytest.raises(ValueError, match="day first or month first"):
        query._bounds("2024", text)


@pytest.mark.parametrize(
    ("bound", "first", "last"),
    [
        ("09/2025", "2025-09-01", "2025-09-30"),
        ("2025.09", "2025-09-01", "2025-09-30"),
        ("13/10/2025", "2025-10-13", "2025-10-13"),
        ("09.09.2025", "2025-09-09", "2025-09-09"),
        ("20250901", "2025-09-01", "2025-09-01"),
        ("2025/09/01", "2025-09-01", "2025-09-01"),
        ("2025-09-01T12:00", "2025-09-01", "2025-09-01"),
        (dt.date(2025, 9, 1), "2025-09-01", "2025-09-01"),
        (pd.Timestamp("2025-09-01 12:00"), "2025-09-01", "2025-09-01"),
        (pd.Period("2025-09", "M"), "2025-09-01", "2025-09-30"),
    ],
)
def test_bounds_with_one_reading(bound: Any, first: str, last: str) -> None:
    """This function checks that months and days with a single reading are still taken, the end day whole."""
    assert query._bounds(bound, bound) == (pd.Timestamp(first), pd.Timestamp(last))


def test_year_chunks() -> None:
    """This function checks that ranges split on calendar years and cover the range exactly."""
    day = pd.Timestamp
    assert query._year_chunks(day("2023-06-15"), day("2025-02-01"), 1) == [
        (day("2023-06-15"), day("2023-12-31")),
        (day("2024-01-01"), day("2024-12-31")),
        (day("2025-01-01"), day("2025-02-01")),
    ]
    assert query._year_chunks(day("2023-06-15"), day("2025-02-01"), 2) == [
        (day("2023-06-15"), day("2024-12-31")),
        (day("2025-01-01"), day("2025-02-01")),
    ]
