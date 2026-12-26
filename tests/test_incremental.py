"""This module tests :mod:`pyagrifood.incremental`: ``update_csv`` and ``new_observations``."""

from __future__ import annotations  # For postponed evaluation of annotations

from pathlib import Path  # For the tmp_path type hints
from typing import Any  # For the keyword arguments passed through

import pandas as pd  # For freezing today and reading the CSV
import pytest  # For monkeypatching and expected errors
from wrapkit.incremental import SchemaChangeError  # For the column-change error

from fakes import (
    ACIDIFIED,  # For a dairy category without commas
    BUTTER,  # For a dairy category with commas
    FakeAgrifood,  # For the fake service
    dairy_rows,  # For dairy production of one category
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
    rows = load("dairy_prices")
    # A week before the look-back, so that the file does not cut it short.
    old = {**rows[1], "beginDate": "03/03/2025", "endDate": "09/03/2025"}
    fake.tables["dairy/prices"] = [*rows, old]
    with pytest.raises(ValueError, match="give a start date"):
        client.update_csv(path, "dairy", member_states="NL")
    created = client.update_csv(path, "dairy", start="2025", member_states="NL")
    assert len(created) == 4
    assert client.update_csv(path, "dairy", member_states="NL").empty
    assert fake.last()["beginDate"] == "10/06/2025"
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
    assert len(stored) == 5
    butter = stored[stored["product"] == "BUTTER"]
    assert butter["value"].tolist()[1:] == [570.0, 575.0]
    assert butter["date"].tolist() == ["2025-03-03", "2025-09-08", "2025-09-15"]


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


def weekly(state: str, product: str, begins: str, weeks: int) -> list[dict[str, Any]]:
    """This function returns weekly dairy prices of one member state and product."""
    row = {**load("dairy_prices")[0], "memberStateCode": state, "product": product}
    return [
        {
            **row,
            "memberStateName": state,
            "beginDate": f"{day:%d/%m/%Y}",
            "endDate": f"{day + pd.Timedelta(days=6):%d/%m/%Y}",
            "price": f"€{100 + number}.00",
        }
        for number, day in enumerate(pd.date_range(begins, periods=weeks, freq="7D"))
    ]


def counts(path: Path, column: str = "member_state_code") -> dict[str, int]:
    """This function counts the stored rows by the values of one column."""
    stored = pd.read_csv(path)
    return {str(k): int(v) for k, v in stored[column].value_counts().items()}


@pytest.fixture
def dairy(fake: FakeAgrifood, monkeypatch: pytest.MonkeyPatch) -> FakeAgrifood:
    """This function serves a year of weekly prices for three states and two products, filtered by both."""
    keep = fake._keep

    def keep_products(row: dict[str, Any], query: dict[str, str]) -> bool:
        """This function applies the product filter, which the shared fake leaves out."""
        products = query.get("products")
        return keep(row, query) and (
            products is None or row["product"] in products.split(",")
        )

    monkeypatch.setattr(fake, "_keep", keep_products)
    monkeypatch.setattr(
        pd.Timestamp, "today", classmethod(lambda _cls: pd.Timestamp("2025-12-31"))
    )
    fake.tables["dairy/prices"] = [
        row
        for state in ("DE", "EL", "FR")
        for product in ("BUTTER", "SMP")
        for row in weekly(state, product, "2025-01-06", 51)
    ]
    return fake


def day(row: dict[str, Any]) -> str:
    """This function returns the ISO day a raw row begins on."""
    return f"{pd.to_datetime(row['beginDate'], format='%d/%m/%Y'):%Y-%m-%d}"


def is_greek_butter(row: dict[str, Any]) -> bool:
    """This function tells whether a raw row is a Greek butter price."""
    return (row["memberStateCode"], row["product"]) == ("EL", "BUTTER")


def asked(fake: FakeAgrifood) -> list[tuple[str | None, str | None, str]]:
    """This function returns member states, products and first day of each request, then forgets them."""
    calls = [
        (q.get("memberStateCodes"), q.get("products"), q["beginDate"])
        for _, q in fake.calls
    ]
    fake.calls.clear()
    return calls


def test_update_csv_added_member_state(
    client: AgrifoodClient, dairy: FakeAgrifood, tmp_path: Path
) -> None:
    """This function checks that a member state added later gets its history, and the others the look-back only."""
    path = tmp_path / "dairy.csv"
    client.update_csv(path, "dairy", start="2025", member_states="FR", products="SMP")
    dairy.calls.clear()
    delta = client.update_csv(path, "dairy", member_states=["FR", "DE"], products="SMP")
    assert len(delta) == 51
    assert counts(path) == {"FR": 51, "DE": 51}
    assert asked(dairy) == [("DE", "SMP", "06/01/2025"), ("FR", "SMP", "23/09/2025")]
    # Once stored, one request over the look-back window is enough, also for
    # another spelling of the codes and values given as an iterator.
    again = client.update_csv(
        path, "dairy", member_states=iter(["fr", "de"]), products="SMP"
    )
    assert again.empty
    assert asked(dairy) == [("FR,DE", "SMP", "23/09/2025")]
    # Only a state the file lacks: nothing stored is asked for again.
    client.update_csv(path, "dairy", member_states="GR", products="SMP")
    assert counts(path) == {"FR": 51, "DE": 51, "EL": 51}
    assert asked(dairy) == [("EL", "SMP", "06/01/2025")]


def test_update_csv_added_state_and_product(
    client: AgrifoodClient, dairy: FakeAgrifood, tmp_path: Path
) -> None:
    """This function checks that every pair of an added state and an added product is complete."""
    path = tmp_path / "dairy.csv"
    client.update_csv(path, "dairy", start="2025", member_states="FR", products="SMP")
    dairy.calls.clear()
    client.update_csv(path, "dairy", member_states="FR,DE", products="SMP,BUTTER")
    assert asked(dairy) == [
        ("DE", "SMP,BUTTER", "06/01/2025"),
        ("FR", "BUTTER", "06/01/2025"),
        ("FR", "SMP", "23/09/2025"),
    ]
    stored = pd.read_csv(path)
    assert stored.groupby(["member_state_code", "product"]).size().tolist() == [51] * 4


def test_update_csv_explicit_start_wins(
    client: AgrifoodClient, dairy: FakeAgrifood, tmp_path: Path
) -> None:
    """This function checks that a start given by the user is the only one asked for."""
    path = tmp_path / "dairy.csv"
    client.update_csv(path, "dairy", start="2025", member_states="FR")
    dairy.calls.clear()
    client.update_csv(path, "dairy", start="2025-12", member_states=["FR", "DE"])
    assert asked(dairy) == [("FR,DE", None, "01/12/2025")]


@pytest.mark.usefixtures("dairy")
def test_update_csv_state_without_data(
    client: AgrifoodClient, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """This function checks that a state without any price is named in the log on every run."""
    path = tmp_path / "dairy.csv"
    client.update_csv(path, "dairy", start="2025", member_states="FR")
    for _ in range(2):
        caplog.clear()
        assert client.update_csv(path, "dairy", member_states=["FR", "MT"]).empty
        warned = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
        assert len(warned) == 1
        assert "no rows came back for member_states MT from 2025-01-06" in warned[0]


@pytest.mark.usefixtures("dairy")
def test_update_csv_warns_about_unnamed_series(
    client: AgrifoodClient, tmp_path: Path
) -> None:
    """This function checks that dropping a filter warns, and that following the warning completes the file."""
    path = tmp_path / "dairy.csv"
    client.update_csv(path, "dairy", start="2025", member_states="FR", products="SMP")
    with pytest.warns(UserWarning, match="did not hold 1 of the series") as caught:
        client.update_csv(path, "dairy", member_states="FR")
    message = str(caught[0].message)
    assert "FR / FR / BUTTER" in message
    assert "start='2025-01-06'" in message
    assert "--lookback-days 350" in message
    assert Path(caught[0].filename).name == "test_incremental.py"
    assert counts(path, "product") == {"SMP": 51, "BUTTER": 13}
    client.update_csv(path, "dairy", lookback_days=350, member_states="FR")
    assert counts(path, "product") == {"SMP": 51, "BUTTER": 51}


def test_update_csv_added_state_by_year(
    client: AgrifoodClient, fake: FakeAgrifood, tmp_path: Path
) -> None:
    """This function checks that a series served by year asks for every stored year of an added state."""
    barley = load("cereal_production")[0]
    fake.tables["cereal/production"] = [
        {**barley, "memberStateCode": state, "year": year}
        for state in ("FR", "DE")
        for year in range(2015, 2025)
    ]
    path = tmp_path / "barley.csv"
    client.update_csv(path, "cereals_production", start="2015", member_states="FR")
    client.update_csv(path, "cereals_production", member_states=["FR", "DE"])
    assert counts(path) == {"FR": 30, "DE": 30}


def test_update_csv_late_member_state(
    client: AgrifoodClient, dairy: FakeAgrifood, tmp_path: Path
) -> None:
    """This function checks that a state reporting after the window leaves no hole, alone or with an added state."""
    path = tmp_path / "dairy.csv"
    rows = dairy.tables["dairy/prices"]
    # Germany stops after 13 weeks (last row on 31 March), then delivers all.
    cut = [r for r in rows if r["memberStateCode"] != "DE" or day(r) < "2025-04-01"]
    dairy.tables["dairy/prices"] = cut
    both = ["FR", "de"]
    client.update_csv(path, "dairy", start="2025", member_states=both, products="SMP")
    assert counts(path) == {"FR": 51, "DE": 13}
    dairy.tables["dairy/prices"] = rows
    dairy.calls.clear()
    delta = client.update_csv(
        path, "dairy", member_states=[*both, "EL"], products="SMP"
    )
    assert counts(path) == {"FR": 51, "DE": 51, "EL": 51}
    assert not delta.duplicated(["date", "member_state_code"]).any()
    assert asked(dairy) == [
        ("EL", "SMP", "06/01/2025"),
        ("FR,DE", "SMP", "23/09/2025"),
        ("DE", "SMP", "31/03/2025"),
    ]
    # Nothing is late any more: one request, as before.
    assert client.update_csv(
        path, "dairy", member_states=[*both, "EL"], products="SMP"
    ).empty
    assert asked(dairy) == [("FR,DE,EL", "SMP", "23/09/2025")]


def test_update_csv_late_and_ended_series(
    client: AgrifoodClient,
    dairy: FakeAgrifood,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """This function checks that an ended series is named in the log, and asks for itself and the late one only."""
    path = tmp_path / "dairy.csv"
    ended = [r for r in dairy.tables["dairy/prices"] if not is_greek_butter(r)]
    ended += weekly("EL", "BUTTER", "2025-01-06", 5)
    dairy.tables["dairy/prices"] = [
        r for r in ended if r["memberStateCode"] != "DE" or day(r) < "2025-04-01"
    ]
    client.update_csv(path, "dairy", start="2025", products="BUTTER")
    dairy.tables["dairy/prices"] = ended
    dairy.calls.clear()
    with caplog.at_level("INFO", logger="pyagrifood"):
        client.update_csv(path, "dairy", products="BUTTER")
    assert counts(path) == {"FR": 51, "DE": 51, "EL": 5}
    # The filter left out is narrowed too; France keeps to the window.
    assert asked(dairy) == [
        (None, "BUTTER", "23/09/2025"),
        ("DE,EL", "BUTTER", "03/02/2025"),
    ]
    quiet = [m for m in caplog.messages if "no newer rows for" in m]
    assert len(quiet) == 1
    assert "no newer rows for 1 series (EL / " in quiet[0]
    # A series that is no longer asked for is left alone.
    client.update_csv(path, "dairy", member_states=["FR", "DE"], products="BUTTER")
    assert asked(dairy) == [("FR,DE", "BUTTER", "23/09/2025")]


def test_update_csv_late_value_with_a_comma(
    client: AgrifoodClient, dairy: FakeAgrifood, tmp_path: Path
) -> None:
    """This function checks that a stored value the API cannot be asked for leaves its filter out."""
    path = tmp_path / "dairy.csv"
    dairy.tables["dairy/prices"] += weekly("FR", "Milk, whole", "2025-01-06", 5)
    client.update_csv(path, "dairy", start="2025", member_states="FR")
    dairy.calls.clear()
    assert client.update_csv(path, "dairy", member_states="FR").empty
    assert asked(dairy) == [("FR", None, "23/09/2025"), ("FR", None, "03/02/2025")]


def test_update_csv_late_state_by_year(
    client: AgrifoodClient, fake: FakeAgrifood, tmp_path: Path
) -> None:
    """This function checks that a state that skipped some annual rounds gets every missing year."""
    barley = load("cereal_production")[0]
    rows = [
        {**barley, "memberStateCode": state, "year": year}
        for state in ("FR", "DE")
        for year in range(2015, 2025)
    ]
    table = "cereal/production"
    fake.tables[table] = [
        r for r in rows if r["memberStateCode"] == "FR" or int(r["year"]) < 2020
    ]
    path = tmp_path / "barley.csv"
    client.update_csv(path, "cereals_production", start="2015")
    assert counts(path) == {"FR": 30, "DE": 15}
    fake.tables[table] = rows
    fake.calls.clear()
    client.update_csv(path, "cereals_production")
    assert counts(path) == {"FR": 30, "DE": 30}
    recent, late = (query for _, query in fake.calls)
    assert late["memberStateCodes"] == "DE"
    assert late["years"].startswith("2019,2020,")
    assert "memberStateCodes" not in recent


def test_update_csv_series_ended_years_ago(
    client: AgrifoodClient,
    dairy: FakeAgrifood,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """This function checks that a state that ended years ago costs no request, and is complete once it resumes."""
    path = tmp_path / "dairy.csv"
    old = weekly("EL", "SMP", "2020-01-06", 10)
    rows = [r for r in dairy.tables["dairy/prices"] if r["memberStateCode"] == "FR"]
    dairy.tables["dairy/prices"] = [*rows, *old]
    args: dict[str, Any] = {"member_states": ["FR", "EL"], "products": "SMP"}
    client.update_csv(path, "dairy", start="2020", **args)
    assert counts(path) == {"FR": 51, "EL": 10}
    dairy.calls.clear()
    with caplog.at_level("INFO", logger="pyagrifood"):
        assert client.update_csv(path, "dairy", **args).empty
    assert asked(dairy) == [("FR,EL", "SMP", "23/09/2025")]
    named = [m for m in caplog.messages if "1 series ended more than a year" in m]
    assert len(named) == 1
    assert "(EL / " in named[0]
    # It resumes: the weeks between its last row and the window come too.
    dairy.tables["dairy/prices"] = [*rows, *weekly("EL", "SMP", "2020-01-06", 312)]
    client.update_csv(path, "dairy", **args)
    assert counts(path) == {"FR": 51, "EL": 312}


AVERAGE = "Average S + E"


@pytest.fixture
def meat(fake: FakeAgrifood, monkeypatch: pytest.MonkeyPatch) -> FakeAgrifood:
    """
    This function serves a year of weekly pig and poultry prices, with the two filters whose answers use other names.

    ``pigClasses=SE`` is answered as ``Average S + E``, a name the filter
    ignores; without ``priceTypes`` only selling prices come, and ``All``
    brings every price type.
    """
    keep = fake._keep

    def keep_named(row: dict[str, Any], query: dict[str, str]) -> bool:
        """This function applies the class and price type filters as the API does."""
        if "pigClass" in row and "pigClasses" in query:
            code = "SE" if row["pigClass"] == AVERAGE else row["pigClass"]
            if code not in query["pigClasses"].split(","):
                return False
        if "priceType" in row:
            types = query.get("priceTypes", "Selling price").split(",")
            if "All" not in types and row["priceType"] not in types:
                return False
        return keep(row, query)

    monkeypatch.setattr(fake, "_keep", keep_named)
    monkeypatch.setattr(
        pd.Timestamp, "today", classmethod(lambda _cls: pd.Timestamp("2025-12-31"))
    )
    fake.tables["pigmeat/prices"] = [
        {**row, "pigClass": row["product"]}
        for state, name in (("FR", "E"), ("EU", "E"), ("EU", AVERAGE))
        for row in weekly(state, name, "2025-01-06", 51)
    ]
    fake.tables["poultry/prices"] = [
        {**row, "productName": "Legs", "priceType": row["product"]}
        for name in ("Selling price", "Retail buying prices")
        for row in weekly("FR", name, "2025-01-06", 51)
    ]
    return fake


def sent(fake: FakeAgrifood, parameter: str) -> list[tuple[str | None, str]]:
    """This function returns one parameter and the first day of each request, then forgets them."""
    calls = [(q.get(parameter), q["beginDate"]) for _, q in fake.calls]
    fake.calls.clear()
    return calls


@pytest.mark.parametrize("classes", ["SE", "E,SE", ["E", "SE"], ["E", AVERAGE]])
def test_update_csv_knows_class_se(
    client: AgrifoodClient,
    meat: FakeAgrifood,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    classes: Any,
) -> None:
    """This function checks that class SE, stored as Average S + E, is not fetched from the first date on every run."""
    path = tmp_path / "pigs.csv"
    args: dict[str, Any] = {"member_states": "EU", "pig_classes": classes}
    client.update_csv(path, "pigmeat", start="2025", **args)
    assert counts(path, "pig_class")[AVERAGE] == 51
    meat.calls.clear()
    assert client.update_csv(path, "pigmeat", **args).empty
    assert [day for _, day in sent(meat, "pigClasses")] == ["23/09/2025"]
    assert not [r for r in caplog.records if r.levelname == "WARNING"]


@pytest.mark.parametrize("classes", [None, ["E", "SE"]])
def test_update_csv_late_average_class(
    client: AgrifoodClient, meat: FakeAgrifood, tmp_path: Path, classes: Any
) -> None:
    """This function checks that the EU average is complete after months in which the EU was left out."""
    path = tmp_path / "pigs.csv"
    rows = meat.tables["pigmeat/prices"]
    both: dict[str, Any] = {"member_states": ["FR", "EU"]}
    if classes:
        both["pig_classes"] = classes
    meat.tables["pigmeat/prices"] = [r for r in rows if day(r) < "2025-04-01"]
    client.update_csv(path, "pigmeat", start="2025", **both)
    meat.tables["pigmeat/prices"] = rows
    client.update_csv(path, "pigmeat", member_states="FR", pig_classes="E")
    meat.calls.clear()
    client.update_csv(path, "pigmeat", **both)
    _, late = sent(meat, "pigClasses")
    assert set(str(late[0]).split(",")) == {"E", "SE"}
    assert late[1] == "31/03/2025"
    stored = pd.read_csv(path)
    sizes = stored.groupby(["member_state_code", "pig_class"]).size()
    assert sizes.tolist() == [51, 51, 51]


def test_update_csv_every_price_type(
    client: AgrifoodClient,
    meat: FakeAgrifood,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """This function checks that All asks for the window only once the file holds several price types, late ones included."""
    path = tmp_path / "poultry.csv"
    rows = meat.tables["poultry/prices"]
    # Retail prices stop after 13 weeks, then come in full.
    meat.tables["poultry/prices"] = [
        r for r in rows if r["priceType"] == "Selling price" or day(r) < "2025-04-01"
    ]
    client.update_csv(path, "poultry", start="2025", price_types="All")
    meat.tables["poultry/prices"] = rows
    meat.calls.clear()
    client.update_csv(path, "poultry", price_types="All")
    assert sent(meat, "priceTypes") == [
        ("All", "23/09/2025"),
        ("Retail buying prices", "31/03/2025"),
    ]
    assert counts(path, "price_type") == {
        "Selling price": 51,
        "Retail buying prices": 51,
    }
    assert client.update_csv(path, "poultry", price_types="All").empty
    assert sent(meat, "priceTypes") == [("All", "23/09/2025")]
    assert not [r for r in caplog.records if r.levelname == "WARNING"]


def test_update_csv_added_price_types(
    client: AgrifoodClient, meat: FakeAgrifood, tmp_path: Path
) -> None:
    """This function checks that All, added to a file with selling prices only, brings the other types' history."""
    path = tmp_path / "poultry.csv"
    client.update_csv(path, "poultry", start="2025")
    assert counts(path, "price_type") == {"Selling price": 51}
    meat.calls.clear()
    client.update_csv(path, "poultry", price_types="All")
    assert sent(meat, "priceTypes") == [("All", "06/01/2025")]
    assert counts(path, "price_type") == {
        "Selling price": 51,
        "Retail buying prices": 51,
    }


def test_update_csv_single_price_type(
    client: AgrifoodClient,
    meat: FakeAgrifood,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """This function checks that the log says what happens when All brings one price type, and nothing false."""
    path = tmp_path / "poultry.csv"
    meat.tables["poultry/prices"] = meat.tables["poultry/prices"][:51]
    client.update_csv(path, "poultry", start="2025", price_types="All")
    assert client.update_csv(path, "poultry", price_types="All").empty
    warned = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    assert len(warned) == 1
    assert "only one of the price_types came back for All" in warned[0]
    meat.tables["poultry/prices"] = []
    caplog.clear()
    client.update_csv(path, "poultry", price_types="All")
    assert "no rows came back for price_types All" in caplog.text


@pytest.mark.parametrize(
    "both", [[ACIDIFIED, BUTTER], f"{ACIDIFIED},{BUTTER}", [BUTTER.upper(), ACIDIFIED]]
)
def test_update_csv_category_with_commas(
    client: AgrifoodClient,
    fake: FakeAgrifood,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    both: Any,
) -> None:
    """This function checks that a category whose name holds commas is stored, added and updated like any other."""
    rows = [*dairy_rows(ACIDIFIED), *dairy_rows(BUTTER), *dairy_rows("Cream")]
    fake.tables["dairy/production"] = [
        {**row, "year": year} for row in rows for year in (2023, 2024, 2025)
    ]
    path = tmp_path / "milk.csv"
    data = "dairy_production"
    client.update_csv(path, data, start="2023", categories=ACIDIFIED)
    fake.calls.clear()
    client.update_csv(path, data, categories=both)
    assert counts(path, "category") == {ACIDIFIED: 36, BUTTER: 36}
    added, recent = (query for _, query in fake.calls)
    assert added["years"].startswith("2023,2024,2025")
    assert recent["years"].startswith("2025")
    # Both are known now: one request over the window.
    fake.calls.clear()
    assert client.update_csv(path, data, categories=both).empty
    assert [query["years"][:4] for _, query in fake.calls] == ["2025"]
    assert not [r for r in caplog.records if r.levelname == "WARNING"]
    # The name of a category without data is given in the log as typed.
    client.update_csv(path, data, categories=[BUTTER, "Ghee, plain"])
    assert "no rows came back for categories Ghee,plain from" in caplog.text


def test_update_csv_keeps_the_first_date(
    client: AgrifoodClient, meat: FakeAgrifood, tmp_path: Path
) -> None:
    """This function checks that the look-back does not lengthen a short file backwards, while an earlier start does."""
    path = tmp_path / "pigs.csv"
    client.update_csv(path, "pigmeat", start="2025-12-01", member_states="FR")
    before = path.read_bytes()
    meat.calls.clear()
    assert client.update_csv(path, "pigmeat", member_states="FR").empty
    assert [day for _, day in sent(meat, "pigClasses")] == ["01/12/2025"]
    assert path.read_bytes() == before
    # A member state added later begins with the file, too.
    client.update_csv(path, "pigmeat", member_states=["FR", "EU"], lookback_days=300)
    assert pd.read_csv(path)["date"].min() == "2025-12-01"
    client.update_csv(path, "pigmeat", start="2025-11-03", member_states="FR")
    assert pd.read_csv(path)["date"].min() == "2025-11-03"


def test_update_csv_by_year_keeps_the_first_date(
    client: AgrifoodClient, fake: FakeAgrifood, tmp_path: Path
) -> None:
    """This function checks the same for a series the API serves by year."""
    fake.tables["dairy/production"] = dairy_rows("Cream")
    path = tmp_path / "milk.csv"
    client.update_csv(path, "dairy_production", start="2025-10")
    assert client.update_csv(path, "dairy_production").empty
    assert counts(path, "category") == {"Cream": 3}


@pytest.mark.parametrize(
    ("stored", "asked", "holds"),
    [
        ("poultry", "poultry_monthly", "weekly"),
        ("poultry_monthly", "poultry", "monthly"),
    ],
)
def test_update_csv_refuses_the_other_frequency(
    client: AgrifoodClient,
    meat: FakeAgrifood,
    tmp_path: Path,
    stored: str,
    asked: str,
    holds: str,
) -> None:
    """This function checks that weekly and monthly prices, whose columns are the same, do not end up in one file."""
    row = meat.tables["poultry/prices"][0]
    meat.tables["poultry/prices/month"] = [
        {**row, "beginDate": f"01/{month:02d}/2025", "endDate": f"28/{month:02d}/2025"}
        for month in (10, 11)
    ]
    path = tmp_path / "poultry.csv"
    client.update_csv(path, stored, start="2025")
    before = path.read_bytes()
    extract = client.prices(stored, "2025", tidy=True)
    meat.calls.clear()
    with pytest.raises(ValueError, match=f"holds {holds} data.*not the .* {asked}"):
        client.update_csv(path, asked)
    with pytest.raises(ValueError, match=f"holds {holds} data"):
        client.update_csv(path, asked, start="2025")
    assert meat.calls == []
    assert path.read_bytes() == before
    for existing in (path, extract):
        with pytest.raises(ValueError, match=f"holds {holds} data"):
            client.new_observations(existing, asked, start="2025")
    # Its own dataset still updates it.
    assert client.update_csv(path, stored).empty


@pytest.mark.parametrize(
    ("stored", "asked", "measure"),
    [
        ("beef_production", "dairy_production", "heads"),
        ("dairy_production", "beef_production", "production"),
    ],
)
def test_update_csv_refuses_other_measures(
    client: AgrifoodClient,
    fake: FakeAgrifood,
    tmp_path: Path,
    stored: str,
    asked: str,
    measure: str,
) -> None:
    """This function checks that slaughterings and dairy volumes, whose columns are the same, do not end up in one file."""
    path = tmp_path / "production.csv"
    client.update_csv(path, stored, start="2025")
    before = path.read_bytes()
    extract = client.production(stored.removesuffix("_production"), "2025", tidy=True)
    fake.calls.clear()
    message = rf"another dataset \(.*{measure}.*\): {asked} has"
    with pytest.raises(ValueError, match=message):
        client.update_csv(path, asked)
    with pytest.raises(ValueError, match=message):
        client.update_csv(path, asked, start="2025")
    assert fake.calls == []
    assert path.read_bytes() == before
    for existing in (path, extract):
        with pytest.raises(ValueError, match=message):
            client.new_observations(existing, asked, start="2025")
    assert client.update_csv(path, stored).empty
    # A file that holds both already is refused for either dataset.
    other = client.production(asked.removesuffix("_production"), "2025", tidy=True)
    pd.concat([extract, other]).to_csv(path, index=False)
    for dataset in (stored, asked):
        with pytest.raises(ValueError, match="delete it and fetch it again"):
            client.update_csv(path, dataset)
