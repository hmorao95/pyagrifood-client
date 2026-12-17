"""Tests for :mod:`pyagrifood.frames`: numbers, months, quarters, tidy and polars."""

from __future__ import annotations

import sys

import pandas as pd
import polars as pl
import pytest

from pyagrifood import AgrifoodClient, frames


@pytest.mark.parametrize(
    ("raw", "number"),
    [
        ("€673.74", 673.74),
        ("€266,86", 266.86),
        ("€,00", 0.0),
        ("528.9824", 528.9824),
        ("€1,234.56", 1234.56),
        ("€1.234,56", 1234.56),
        ("1.234.567", 1234567.0),
        ("€-2.5", -2.5),
        (330.0, 330.0),
        (7, 7.0),
    ],
)
def test_to_number(raw: object, number: float) -> None:
    """Price strings become floats, whatever the separators."""
    assert frames._to_number(raw) == pytest.approx(number)


@pytest.mark.parametrize(
    "raw", [None, "", "€", "n.a.", True, float("nan"), "-.-", "1-2"]
)
def test_to_number_missing(raw: object) -> None:
    """Missing or unreadable prices are NaN."""
    assert pd.isna(frames._to_number(raw))


def test_month_and_quarter() -> None:
    """Months by number or (abbreviated) name; quarters to their first month."""
    assert frames._month_number("January") == 1
    assert frames._month_number("Sep") == 9
    assert frames._month_number(5) == 5
    assert frames._month_number("13") is None
    assert frames._month_number(None) is None
    assert frames._month_number("Annual") is None
    assert frames._quarter_month("Q3") == 7
    assert frames._quarter_month(None) is None
    assert frames._quarter_month("Q5") is None


def test_prices_tidy(client: AgrifoodClient) -> None:
    """The tidy shape drops rows without a price."""
    tidy = client.prices("cereals", "2024-11", "2025-09", tidy=True)
    assert list(tidy.columns) == [
        "date",
        "member_state_code",
        "member_state_name",
        "product_name",
        "stage_name",
        "market_name",
        "value",
        "unit",
    ]
    assert len(tidy) == 6
    assert "EU+UK" not in set(tidy["member_state_code"])
    assert set(tidy["unit"]) == {"TONNES"}


def test_polars(client: AgrifoodClient) -> None:
    """Polars output, with or without tidy."""
    out = client.prices("dairy", "2025-09", "2025-09", as_polars=True, tidy=True)
    assert isinstance(out, pl.DataFrame)
    assert out.columns[-2:] == ["value", "unit"]
    prod = client.production("beef", "2025", "2025", as_polars=True)
    assert isinstance(prod, pl.DataFrame)
    trade = client.trade("export", "PT", as_polars=True)
    assert isinstance(trade, pl.DataFrame)


def test_polars_missing_gives_hint(
    client: AgrifoodClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without polars installed, as_polars=True says how to install it."""
    monkeypatch.setitem(sys.modules, "polars", None)
    with pytest.raises(ImportError, match=r"pyagrifood-client\[polars\]"):
        client.prices("dairy", as_polars=True)
