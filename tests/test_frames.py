"""This module tests :mod:`pyagrifood.frames`: numbers, months, quarters, tidy and polars."""

from __future__ import annotations  # For postponed evaluation of annotations

import sys  # For hiding polars from the import system

import pandas as pd  # For checking missing values
import polars as pl  # For checking polars results
import pytest  # For parametrising and approximate values

from pyagrifood import AgrifoodClient, frames  # For the client and the frame helpers


@pytest.mark.parametrize(
    ("raw", "number"),
    [
        ("€680.03", 680.03),
        ("€137,79", 137.79),
        ("€,00", 0.0),
        ("638.7976", 638.7976),
        ("€1,234.56", 1234.56),
        ("€1.234,56", 1234.56),
        ("1.234.567", 1234567.0),
        ("€-2.5", -2.5),
        (672.0, 672.0),
        (7, 7.0),
    ],
)
def test_to_number(raw: object, number: float) -> None:
    """This function checks that price strings become floats, whatever the separators."""
    assert frames._to_number(raw) == pytest.approx(number)


@pytest.mark.parametrize(
    "raw", [None, "", "€", "n.a.", True, float("nan"), "-.-", "1-2"]
)
def test_to_number_missing(raw: object) -> None:
    """This function checks that missing or unreadable prices are NaN."""
    assert pd.isna(frames._to_number(raw))


def test_month_and_quarter() -> None:
    """This function checks that months are read by number or (abbreviated) name, and quarters to their first month."""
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
    """This function checks that the tidy shape drops rows without a price."""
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
    """This function checks that polars output works with or without tidy."""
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
    """This function checks that without polars installed, as_polars=True says how to install it."""
    monkeypatch.setitem(sys.modules, "polars", None)
    with pytest.raises(ImportError, match=r"pyagrifood-client\[polars\]"):
        client.prices("dairy", as_polars=True)
