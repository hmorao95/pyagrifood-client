"""This module tests :mod:`pyagrifood.incremental`: ``update_csv`` and ``new_observations``."""

from __future__ import annotations  # For postponed evaluation of annotations

from pathlib import Path  # For the tmp_path type hints
from typing import Any  # For the keyword arguments passed through

import pandas as pd  # For freezing today and reading the CSV
import pytest  # For monkeypatching and expected errors
from wrapkit.incremental import SchemaChangeError  # For the column-change error

from fakes import (
    FakeAgrifood,  # For the fake service
    fruit_veg_rows,  # For weekly and monthly prices of one series
    load,  # For the fixture rows
)
from pyagrifood import AgrifoodClient  # For the client type hints


def test_new_observations(
    client: AgrifoodClient, fake: FakeAgrifood, tmp_path: Path
) -> None:
    """This function checks that the rows missing from (or revised since) an extract are returned."""
    args: dict[str, Any] = {"start": "2025-09", "member_states": "NL"}
    first = client.new_observations(tmp_path / "none.csv", "dairy", **args)
    assert len(first) == 3
    rows = load("dairy_prices")
    fake.tables["dairy/prices"] = [{**rows[0], "price": "€91.00"}, *rows[1:]]
    revised = client.new_observations(first, "dairy", **args)
    assert revised["value"].tolist() == [91.0]
    assert client.new_observations(
        first, "dairy", include_revisions=False, **args
    ).empty


def test_update_csv_cycle(
    client: AgrifoodClient,
    fake: FakeAgrifood,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """This function checks that a first run, an up-to-date run and a revision update the CSV."""
    monkeypatch.setattr(
        pd.Timestamp, "today", classmethod(lambda _cls: pd.Timestamp("2025-09-30"))
    )
    path = tmp_path / "dairy.csv"
    with pytest.raises(ValueError, match="give a start date"):
        client.update_csv(path, "dairy", member_states="NL")
    created = client.update_csv(path, "dairy", start="2025-09", member_states="NL")
    assert len(created) == 3
    assert client.update_csv(path, "dairy", member_states="NL").empty
    assert fake.last()["beginDate"] == "10/06/2025"
    rows = load("dairy_prices")
    fake.tables["dairy/prices"] = [
        {**rows[1], "price": "€570.00"},
        {
            **rows[1],
            "beginDate": "15/09/2025",
            "endDate": "21/09/2025",
            "price": "€575.00",
        },
    ]
    delta = client.update_csv(path, "dairy", lookback_days=30, member_states="NL")
    assert delta["value"].tolist() == [570.0, 575.0]
    assert fake.last()["beginDate"] == "09/08/2025"
    stored = pd.read_csv(path)
    assert len(stored) == 4
    butter = stored[stored["product"] == "BUTTER"]
    assert butter["value"].tolist() == [570.0, 575.0]
    assert stored["date"].iloc[0] == "2025-09-08"


def test_update_csv_production(client: AgrifoodClient, tmp_path: Path) -> None:
    """This function checks that production series update the same way."""
    path = tmp_path / "barley.csv"
    created = client.update_csv(
        path, "cereals_production", start="2024", member_states="FR"
    )
    assert len(created) == 3
    assert client.update_csv(path, "cereals_production", member_states="FR").empty
    path.write_text("", encoding="utf-8")
    with pytest.raises(ValueError, match="give a start date"):
        client.update_csv(path, "cereals_production")


def test_update_csv_annual_lookback(
    client: AgrifoodClient, fake: FakeAgrifood, tmp_path: Path
) -> None:
    """This function checks that the look-back year's annual rows, fetched anyway, are compared too."""
    barley = load("cereal_production")[0]
    fake.tables["cereal/production"] = [{**barley, "year": 2023}, barley]
    path = tmp_path / "barley.csv"
    client.update_csv(path, "cereals_production", start="2023", member_states="FR")
    fake.tables["cereal/production"] = [
        {**barley, "year": 2023, "grossProduction": 9000.0},
        {**barley, "grossProduction": 9800.0},
    ]
    delta = client.update_csv(path, "cereals_production", member_states="FR")
    assert fake.last()["years"].startswith("2023,2024")
    assert delta["date"].dt.year.tolist() == [2023, 2024]
    assert delta["value"].tolist() == [9000.0, 9800.0]
    stored = pd.read_csv(path)
    gross = stored[stored["measure"] == "gross_production"]
    assert gross["value"].tolist() == [9000.0, 9800.0]


def test_update_csv_refuses_other_columns(
    client: AgrifoodClient, tmp_path: Path
) -> None:
    """This function checks that a stored file with other columns raises and is left as it is."""
    path = tmp_path / "barley.csv"
    client.update_csv(path, "cereals_production", start="2024", member_states="FR")
    stored = pd.read_csv(path, dtype=str).drop(columns="unit")
    stored.to_csv(path, index=False)
    written = path.read_bytes()
    with pytest.raises(SchemaChangeError, match="lack"):
        client.update_csv(path, "cereals_production", member_states="FR")
    assert path.read_bytes() == written


def test_update_csv_fruit_veg_periods(
    client: AgrifoodClient, fake: FakeAgrifood, tmp_path: Path
) -> None:
    """This function checks that a revised weekly price leaves the month that starts the same day alone."""
    rows = fruit_veg_rows()
    fake.tables["fruitAndVegetable/pricesSupplyChain"] = rows
    path = tmp_path / "fruit.csv"
    created = client.update_csv(path, "fruit_veg", start="2025-09", end="2025-10")
    assert len(created) == 5
    rows[1]["price"] = "€30.50"
    delta = client.update_csv(path, "fruit_veg", end="2025-10")
    assert delta["value"].tolist() == [30.5]
    stored = pd.read_csv(path)
    first = stored[stored["date"] == "2025-09-01"].set_index("period_type")["value"]
    assert first.to_dict() == {"Month": 40.0, "Week": 30.5}


def test_fruit_veg_file_without_period_type(
    client: AgrifoodClient, fake: FakeAgrifood, tmp_path: Path
) -> None:
    """This function checks that a file from an older version is refused with a message that says to rebuild it."""
    fake.tables["fruitAndVegetable/pricesSupplyChain"] = fruit_veg_rows()
    path = tmp_path / "fruit.csv"
    fresh = client.fruit_veg_prices("2025-09", "2025-10", tidy=True)
    old = fresh.drop(columns="period_type")
    old.to_csv(path, index=False)
    written = path.read_bytes()
    message = r"fruit\.csv lacks .*period_type.*move or delete it and fetch it again"
    fake.calls.clear()
    with pytest.raises(SchemaChangeError, match=message):
        client.update_csv(path, "fruit_veg")
    assert not fake.calls
    assert path.read_bytes() == written
    with pytest.raises(SchemaChangeError, match=message):
        client.new_observations(path, "fruit_veg", start="2025-09")
    with pytest.raises(SchemaChangeError, match="The extract lacks"):
        client.new_observations(old, "fruit_veg", start="2025-09")
