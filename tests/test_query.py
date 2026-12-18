"""This module tests :mod:`pyagrifood.query`: date bounds and year chunks."""

from __future__ import annotations  # For postponed evaluation of annotations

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
