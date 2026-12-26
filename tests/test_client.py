"""
This module tests :mod:`pyagrifood.client`: prices, production, trade, code lists, HTTP.

The tests never touch the network. A small in-memory Agri-food service
(``fakes.py``), fed with trimmed answers captured from the live API
(``tests/fixtures``, one file per service path), mimics the member-state, year
and ``beginDate``/``endDate`` filters (a row is returned only when its whole
period lies inside the range); it answers the client through
:meth:`AgrifoodClient._request` (the single HTTP choke point), or a fake
``requests.Session`` is put underneath that method.
"""

from __future__ import annotations  # For postponed evaluation of annotations

import datetime as dt  # For dates as parameters
import json  # For encoding fake JSON bodies
from pathlib import Path  # For the tmp_path type hints
from typing import Any, cast  # For JSON values and narrowing fakes

import numpy as np  # For numbers as pandas and NumPy return them
import pandas as pd  # For expected timestamps
import pytest  # For approximate values and expected errors
import requests  # For the session type the fakes stand in for
from wrapkit.testing import FakeSession as WrapkitSession  # For wrapkit's fake session

from fakes import (
    ACIDIFIED,  # For a dairy category without commas
    BUTTER,  # For a dairy category with commas
    FakeAgrifood,  # For the fake service
    dairy_rows,  # For dairy production of one category
    fruit_veg_rows,  # For weekly and monthly prices of one series
    load,  # For the fixture rows
)
from pyagrifood import (
    DATASETS,  # For the dataset registry
    MEMBER_STATES,  # For the member-state codes
    RATE_LIMIT,  # For the published request limit
    AgrifoodClient,  # For the client under test
    RateLimitError,  # For refusing a faster request rate
    datasets,  # For the dataset helpers
    incremental,  # For the incremental helpers
)
from pyagrifood import client as client_module  # For the client module helpers
from pyagrifood import query as query_module  # For the query helpers


def test_small_helpers() -> None:
    """This function checks that filter values, member states, names and endpoints are normalised."""
    assert query_module._as_list(None) == []
    assert query_module._as_list("FR") == ["FR"]
    assert query_module._as_list(2024) == ["2024"]
    assert query_module._as_list(cast("Any", ["a", " ", None, float("nan"), 3])) == [
        "a",
        "3",
    ]
    assert query_module._member_states(["fr", "gr", "EU+UK"]) == ["FR", "EL", "EU+UK"]
    assert datasets._camel("product_codes") == "productCodes"
    assert datasets._camel("years") == "years"
    assert client_module._endpoint("/api/cereal/prices/") == "cereal/prices"
    assert (
        client_module._endpoint("taxud/weeklyData/sectors")
        == "taxud/weeklyData/sectors"
    )
    for bad in ("", "cereal prices", "../x", "cereal/prices?x=1"):
        with pytest.raises(ValueError, match="service path"):
            client_module._endpoint(bad)
    assert incremental._values("a") == "a"
    assert incremental._values(("a", 1, 2.5)) == ["a", 1, "2.5"]
    assert incremental._values(None) is None
    assert incremental._values(2.5) == "2.5"
    assert incremental._begins_after(
        {"beginDate": "02/01/2025"}, pd.Timestamp("2024-12-31")
    )
    assert not incremental._begins_after(
        {"beginDate": "31/12/2024"}, pd.Timestamp("2024-12-31")
    )
    assert not incremental._begins_after({}, pd.Timestamp("2024-12-31"))


def test_datasets_and_member_states() -> None:
    """This function checks that the static listings are complete."""
    table = AgrifoodClient.datasets()
    assert len(table) == len(DATASETS)
    cereals = table.set_index("key").loc["cereals"]
    assert cereals["endpoint"] == "cereal/prices"
    assert "product_codes" in cereals["filters"]
    assert "stage_codes" in cereals["code_lists"]
    assert not table.set_index("key").loc["sugar", "member_states"]
    assert set(AgrifoodClient.datasets("production")["kind"]) == {"production"}
    assert set(AgrifoodClient.datasets("prices")["kind"]) == {"prices"}
    for kind in ("price", "Production", "trade", ""):
        with pytest.raises(ValueError, match="use prices or production"):
            AgrifoodClient.datasets(kind)
    states = AgrifoodClient.member_states()
    assert len(states) == len(MEMBER_STATES)
    assert states.set_index("code").loc["EL", "name"] == "Greece"


def test_cereal_prices(client: AgrifoodClient, fake: FakeAgrifood) -> None:
    """This function checks that the typed default frame reads dates, decimal commas and null prices."""
    frame = client.cereal_prices(
        "2024-11", "2025-09", ["FR", "DK", "EU+UK", "LT"], product_codes=["DUR", "BLT"]
    )
    calls = [q for e, q in fake.calls if e == "cereal/prices"]
    assert [(q["beginDate"], q["endDate"]) for q in calls] == [
        ("01/11/2024", "31/01/2025"),
        ("01/01/2025", "30/09/2025"),
    ]
    assert calls[0]["memberStateCodes"] == "FR,DK,EU+UK,LT"
    assert calls[0]["productCodes"] == "DUR,BLT"
    assert len(frame) == 7
    assert list(frame.columns[:4]) == [
        "date",
        "member_state_code",
        "member_state_name",
        "begin_date",
    ]
    assert frame["date"].dtype == "datetime64[ns]"
    assert frame["reference_period"].dtype == "datetime64[ns]"
    assert frame["week_number"].dtype == "Int64"
    assert frame["price"].dtype == "float64"
    assert frame["product_name"].dtype == "string"
    assert frame["date"].is_monotonic_increasing
    by_state = frame.set_index("member_state_code")
    assert by_state.loc["LT", "price"] == pytest.approx(201.04)
    assert by_state.loc["DK", "price"] == pytest.approx(0.0)
    assert frame.loc[frame["member_state_code"] == "EU+UK", "price"].isna().all()
    durum = frame[(frame["member_state_code"] == "FR") & (frame["week_number"] == 11)]
    assert durum["price"].tolist() == pytest.approx([137.79, 248.31])


def test_prices_without_dates_send_no_date(
    client: AgrifoodClient, fake: FakeAgrifood
) -> None:
    """This function checks that no start means one request without a date range."""
    frame = client.prices("pigmeat", member_states="se", marketing_years=2025)
    assert fake.last() == {"memberStateCodes": "SE", "marketingYears": "2025"}
    assert frame["pig_class"].tolist() == ["Piglet"]
    assert frame["unit"].tolist() == ["P"]


def test_chunks_keep_new_year_weeks_once(
    monkeypatch: pytest.MonkeyPatch, fake: FakeAgrifood
) -> None:
    """This function checks that a week across a chunk boundary is fetched by the earlier chunk only."""

    def week(begin: str, end: str, number: int, price: str) -> dict[str, Any]:
        return {
            **load("pigmeat_prices_new_year")[0],
            "beginDate": begin,
            "endDate": end,
            "weekNumber": number,
            "price": price,
        }

    fake.tables["pigmeat/prices"] = [
        week("09/12/2024", "15/12/2024", 50, "€199.91"),
        week("16/12/2024", "22/12/2024", 51, "€200.44"),
        week("23/12/2024", "29/12/2024", 52, "€201.06"),
        *load("pigmeat_prices_new_year"),
        week("06/01/2025", "12/01/2025", 2, "€198.74"),
    ]
    monkeypatch.setattr(
        AgrifoodClient,
        "_request",
        lambda self, endpoint, params=(): fake.request(endpoint, params),
    )
    client = AgrifoodClient(requests_per_second=None)
    frame = client.pigmeat_prices("2024-12-15", "2025-01-12", "ES", pig_classes="R")
    assert [(q["beginDate"], q["endDate"]) for _, q in fake.calls] == [
        ("15/12/2024", "12/01/2025"),
        ("01/01/2025", "12/01/2025"),
    ]
    assert fake.calls[0][1]["pigClasses"] == "R"
    assert frame["week_number"].tolist() == [51, 52, 1, 53, 2]
    tidy = client.pigmeat_prices("2024-12-15", "2025-01-12", "ES", tidy=True)
    assert tidy["date"].tolist() == list(
        pd.to_datetime(["2024-12-16", "2024-12-23", "2024-12-30", "2025-01-06"])
    )
    assert tidy["value"].tolist() == pytest.approx([200.44, 201.06, 204.06, 198.74])


@pytest.mark.parametrize(
    ("method", "kwargs", "endpoint", "expected"),
    [
        (
            "rice_prices",
            {"stages": "Paddy", "types": "Japonica", "varieties": "Avg"},
            "rice/prices",
            {"stages": "Paddy", "types": "Japonica", "varieties": "Avg"},
        ),
        (
            "oilseed_prices",
            {
                "products": "Rapeseed",
                "product_types": "N.A.",
                "markets": "Rouen",
                "market_stages": "DELPROC",
            },
            "oilseeds/prices",
            {
                "products": "Rapeseed",
                "productTypes": "N.A.",
                "markets": "Rouen",
                "marketStages": "DELPROC",
            },
        ),
        (
            "beef_prices",
            {"categories": ["Cows", "Young bulls"], "product_codes": "DR4"},
            "beef/prices",
            {"categories": "Cows,Young bulls", "productCodes": "DR4"},
        ),
        (
            "poultry_prices",
            {"products": "Legs", "price_types": "All"},
            "poultry/prices",
            {"products": "Legs", "priceTypes": "All"},
        ),
        (
            "egg_prices",
            {"farming_methods": "Cage"},
            "poultry/egg/prices",
            {"farmingMethods": "Cage"},
        ),
        (
            "sheep_goat_prices",
            {"product_codes": "EU_H"},
            "sheepAndGoat/prices",
            {"productCodes": "EU_H"},
        ),
        (
            "dairy_prices",
            {"products": ["BUTTER", "SMP"]},
            "dairy/prices",
            {"products": "BUTTER,SMP"},
        ),
        (
            "raw_milk_prices",
            {"products": "Raw milk"},
            "rawMilk/prices",
            {"products": "Raw milk"},
        ),
        (
            "fruit_veg_prices",
            {
                "products": "tomatoes",
                "product_stages": "Farmgate price",
                "varieties": "x",
            },
            "fruitAndVegetable/pricesSupplyChain",
            {
                "products": "tomatoes",
                "productStages": "Farmgate price",
                "varieties": "x",
            },
        ),
        (
            "olive_oil_prices",
            {"products": "Lampante olive oil (2%)", "markets": "Jaén"},
            "oliveOil/prices",
            {"products": "Lampante olive oil (2%)", "markets": "Jaén"},
        ),
        (
            "wine_prices",
            {"descriptions": "Albacete vino blanco sin DOP/IGP"},
            "wine/prices",
            {"descriptions": "Albacete vino blanco sin DOP/IGP"},
        ),
    ],
)
def test_price_shortcuts(
    client: AgrifoodClient,
    fake: FakeAgrifood,
    method: str,
    kwargs: dict[str, Any],
    endpoint: str,
    expected: dict[str, str],
) -> None:
    """This function checks that each shortcut reaches its service with the API's parameter names."""
    frame = getattr(client, method)(**kwargs)
    query = fake.last(endpoint)
    assert query == expected
    assert not frame.empty
    assert frame["price"].notna().all()
    tidy = getattr(client, method)(**kwargs, tidy=True)
    key = method.removesuffix("_prices")
    spec = datasets._dataset({"egg": "eggs", "oilseed": "oilseeds"}.get(key, key))
    assert list(tidy.columns) == ["date", *spec.dims, "value", "unit"]


def test_shortcut_keys_match_datasets() -> None:
    """This function checks that the shortcut names map to price datasets."""
    for name in ("egg", "sheep_goat", "fruit_veg", "olive_oil", "raw_milk"):
        key = {"egg": "eggs"}.get(name, name)
        assert DATASETS[key].kind == "prices"


def test_monthly_prices_and_other_datasets(client: AgrifoodClient) -> None:
    """This function checks that monthly series, cuts and live animals work through prices()."""
    milk = client.raw_milk_prices("2025-06", "2025-06", "DE", tidy=True)
    assert milk["date"].tolist() == [pd.Timestamp("2025-06-01")] * 2
    crops = client.prices("protein_crops", "2024-07", "2024-07", tidy=True)
    assert set(crops["unit"]) == {"EUR/t"}
    assert crops["value"].tolist() == pytest.approx([229.32, 304.76])
    cuts = client.prices("beef_cuts_monthly", "2025-01", "2025-01", "DE")
    assert cuts["month_number"].dtype == "Int64"
    live = client.prices("beef_live", "2025-09", "2025-09", tidy=True)
    assert set(live["unit"]) == {"€/kg", "€/head"}
    fv = client.fruit_veg_prices("2025-09", "2025-09", "ES")
    assert fv["is_calculated"].tolist() == ["N", "N"]
    assert fv["period"].dtype == "Int64"


def test_fruit_veg_periods_stay_apart(
    client: AgrifoodClient, fake: FakeAgrifood
) -> None:
    """This function checks that weekly and monthly prices that start the same day are both kept and labelled."""
    fake.tables["fruitAndVegetable/pricesSupplyChain"] = fruit_veg_rows()
    tidy = client.fruit_veg_prices("2025-09", "2025-10", "AT", tidy=True)
    assert list(tidy.columns[-4:]) == ["market", "period_type", "value", "unit"]
    series = {k: g["value"].tolist() for k, g in tidy.groupby("period_type")}
    assert series == {"Week": [30.0, 31.0, 32.0], "Month": [40.0, 50.0]}
    wide = client.fruit_veg_prices("2025-09", "2025-10", "AT")
    assert len(wide) == 5


def test_fertiliser_prices(client: AgrifoodClient, fake: FakeAgrifood) -> None:
    """This function checks that dates come from year and month, and start/end become years and cut the rows."""
    frame = client.fertiliser_prices("2020-12", "2025-01")
    assert fake.last()["years"] == "2020,2021,2022,2023,2024,2025"
    assert frame["date"].tolist() == list(
        pd.to_datetime(["2020-12-01", "2025-01-01", "2025-01-01", "2025-01-01"])
    )
    jan = client.fertiliser_prices(
        "2025-01", "2025-01", products="K (Potash)", tidy=True
    )
    assert fake.last() == {"years": "2025", "products": "K (Potash)"}
    assert jan["value"].tolist() == [672.0, 271.0, 333.0]
    explicit = client.prices("fertiliser", "2025", "2025", years=2020)
    assert fake.last()["years"] == "2020"
    assert explicit.empty
    every = client.prices("fertiliser")
    assert "years" not in fake.last()
    assert len(every) == 4
    with pytest.raises(ValueError, match="no member-state filter"):
        client.prices("fertiliser", member_states="FR")


def test_quarter_fallback(client: AgrifoodClient, fake: FakeAgrifood) -> None:
    """This function checks that a row with a quarter but no month starts at the quarter."""
    row = {**load("fertiliser_prices")[0], "month": None, "quarter": "Q2"}
    fake.tables["fertiliser/prices"] = [row, {**row, "year": None}]
    frame = client.fertiliser_prices()
    assert frame["date"].iloc[0] == pd.Timestamp("2025-04-01")
    assert pd.isna(frame["date"].iloc[1])


def test_sugar_prices(client: AgrifoodClient, fake: FakeAgrifood) -> None:
    """This function checks that sugar has no date filter: the rows are cut by month."""
    frame = client.sugar_prices("2025-09", "2025-09", regions="Region 1")
    assert fake.last() == {"regions": "Region 1"}
    assert frame["date"].unique().tolist() == [pd.Timestamp("2025-09-01")]
    assert frame["weight"].dtype == "float64"
    assert client.sugar_prices("2025-10").empty
    tidy = client.sugar_prices(tidy=True)
    assert list(tidy.columns) == [
        "date",
        "sugar_region",
        "contract_type",
        "value",
        "unit",
    ]


def test_unknown_filter_and_empty_answers(
    client: AgrifoodClient, fake: FakeAgrifood
) -> None:
    """This function checks that unknown filters are refused; nothing matched gives typed empty frames."""
    with pytest.raises(ValueError, match="Unknown filter 'pig_class' for pigmeat"):
        client.prices("pigmeat", pig_class="S")
    with pytest.raises(ValueError, match="Unknown prices"):
        client.prices("cereals_production")
    empty = client.dairy_prices("2020", "2020")
    assert empty.empty
    assert empty["date"].dtype == "datetime64[ns]"
    assert empty["price"].dtype == "float64"
    assert "product" in empty.columns
    tidy = client.dairy_prices("2020", "2020", tidy=True)
    assert list(tidy.columns) == [
        "date",
        "member_state_code",
        "member_state_name",
        "product",
        "value",
        "unit",
    ]
    fake.tables["dairy/prices"] = [
        {"memberStateCode": "NL", "beginDate": "08/09/2025", "endDate": "14/09/2025"}
    ]
    assert client.dairy_prices(tidy=True).empty


def test_empty_filter_is_refused(client: AgrifoodClient, fake: FakeAgrifood) -> None:
    """This function checks that a filter given but empty raises instead of returning every row."""
    with pytest.raises(ValueError, match="product_codes was given but holds no"):
        client.prices("cereals", "2025", "2025", product_codes=[])
    with pytest.raises(ValueError, match="member_states was given but holds no"):
        client.prices("cereals", "2025", "2025", member_states=[])
    with pytest.raises(ValueError, match="partners was given but holds no"):
        client.trade("export", partners=["", " "])
    with pytest.raises(ValueError, match="member_states was given"):
        client.trade("export", member_states="")
    assert fake.calls == []


@pytest.mark.parametrize(
    "states", ["GR,FR", " gr , fr ", ["GR,FR"], ("GR", "FR"), pd.Series(["GR", "FR"])]
)
def test_member_states_as_text(
    client: AgrifoodClient, fake: FakeAgrifood, states: Any
) -> None:
    """This function checks that every code of a comma-separated text is spelled as the API does, like those of a list."""
    client.pigmeat_prices("2025-09", "2025-09", member_states=states)
    client.production("cereals", "2024", "2024", member_states=states)
    client.trade("export", states)
    sent = [query["memberStateCodes"] for _, query in fake.calls]
    assert sent == ["EL,FR"] * 3


def test_member_states_of_commas_only(
    client: AgrifoodClient, fake: FakeAgrifood
) -> None:
    """This function checks that a text without any code raises instead of asking for every state."""
    with pytest.raises(ValueError, match="member_states was given but holds no"):
        client.dairy_prices("2025", member_states=" , ")
    assert fake.calls == []


def test_united_kingdom_is_listed(client: AgrifoodClient, fake: FakeAgrifood) -> None:
    """This function checks that the United Kingdom's own rows, up to 1 February 2020, can be found and asked for."""
    states = client.member_states().set_index("code")["name"]
    assert states["UK"].startswith("United Kingdom")
    client.pigmeat_prices("2019", "2019", member_states=["GB", "EU+UK"])
    assert fake.last()["memberStateCodes"] == "UK,EU+UK"


def test_cereal_production(client: AgrifoodClient, fake: FakeAgrifood) -> None:
    """This function checks that annual crop production comes tidy with units."""
    frame = client.production("cereals", "2023", "2024", "FR", crops="Barley")
    assert fake.last() == {
        "memberStateCodes": "FR",
        "years": "2023,2024",
        "crops": "Barley",
    }
    assert frame["date"].tolist() == [pd.Timestamp("2024-01-01")]
    assert frame["year"].dtype == "Int64"
    tidy = client.production("cereals_production", "2024", tidy=True)
    assert tidy[["measure", "value", "unit"]].to_numpy().tolist() == [
        ["area", 2176.8, "1000 ha"],
        ["gross_production", 7104.0, "1000 t"],
        ["yield", 3.26, "t/ha"],
    ]
    fake.tables["oilseeds/production"] = []
    assert client.production("oilseeds", crop_type="protein").empty
    assert fake.last("oilseeds/production") == {"type": "protein"}


def test_meat_and_dairy_production(client: AgrifoodClient) -> None:
    """This function checks that monthly slaughterings and dairy volumes come with per-row units."""
    beef = client.production("beef", "2025-01", "2025-01", tidy=True)
    assert set(beef["date"]) == {pd.Timestamp("2025-01-01")}
    assert set(beef["unit"]) == {"1000 t", "1000 head", "kg/head"}
    assert len(beef) == 6
    dairy = client.production("dairy", "2025", "2025", "IE", tidy=True)
    assert set(dairy["measure"]) == {"production"}
    assert set(dairy["unit"]) == {"Thousand tonnes"}
    assert dairy["date"].unique().tolist() == [pd.Timestamp("2025-05-01")]
    wide = client.production("dairy", "2025-06", "2025-12")
    assert wide.empty


@pytest.mark.parametrize(
    ("categories", "expected"),
    [
        (BUTTER, {BUTTER}),
        ([BUTTER], {BUTTER}),
        ([ACIDIFIED, BUTTER], {ACIDIFIED, BUTTER}),
        (f"cream, {BUTTER}", {"Cream", BUTTER}),
        (f"{ACIDIFIED},Cream", {ACIDIFIED, "Cream"}),
        ("Butter, Cream", {"Cream"}),
    ],
)
def test_dairy_category_with_commas(
    client: AgrifoodClient, fake: FakeAgrifood, categories: Any, expected: set[str]
) -> None:
    """This function checks that a category whose name holds commas, which the API cannot be asked for, is selected here."""
    fake.tables["dairy/production"] = [
        row
        for category in (BUTTER, ACIDIFIED, "Cream", "Drinking milk")
        for row in dairy_rows(category, 1)
    ]
    frame = client.production("dairy", "2025", "2025", "IE", categories=categories)
    assert set(frame["category"]) == expected
    assert len(frame) == len(expected)
    assert frame.index.tolist() == list(range(len(frame)))
    assert fake.last() == {"memberStateCodes": "IE", "years": "2025"}


def test_dairy_category_without_commas(
    client: AgrifoodClient, fake: FakeAgrifood
) -> None:
    """This function checks that the filter is still sent when no value needs reading here, and that an empty one is refused."""
    client.production("dairy", "2025", "2025", categories=[ACIDIFIED, "Cream"])
    assert fake.last()["categories"] == f"{ACIDIFIED},Cream"
    assert client.production("dairy", "2020", "2020", categories=BUTTER).empty
    with pytest.raises(ValueError, match="categories was given but holds no"):
        client.production("dairy", categories=[])


@pytest.mark.parametrize(
    ("months", "sent"),
    [
        (6, "June"),
        ("06", "June"),
        ([1, 12], "January,December"),
        ("6, 7", "June,July"),
        (["June", "7"], "June,July"),
    ],
)
def test_sheep_goat_months_are_sent_as_names(
    client: AgrifoodClient, fake: FakeAgrifood, months: Any, sent: str
) -> None:
    """This function checks that month numbers reach the one service that only knows month names."""
    fake.tables["sheepAndGoat/production"] = [
        {
            "memberStateCode": "AT",
            "memberStateName": "Austria",
            "year": 2023,
            "month": "June",
            "meat": "Sheepmeat",
            "item": "Slaughterings",
            "tonnes": 0.5,
            "heads": 25.0,
            "kgPerHead": 20.0,
        }
    ]
    frame = client.production("sheep_goat", "2023", "2023", "AT", months=months)
    assert fake.last()["months"] == sent
    assert frame["date"].tolist() == [pd.Timestamp("2023-06-01")]
    # The other services take the number.
    client.production("beef", "2025", "2025", months=months)
    assert fake.last()["months"] == ",".join(query_module._as_list(months))


def test_trade(client: AgrifoodClient, fake: FakeAgrifood) -> None:
    """This function checks that weekly trade sends the right parameter names and types."""
    frame = client.trade(
        "Export",
        "pt",
        sectors="Cereals",
        marketing_years="2025/2026",
        weeks=[10, 11],
        partners="GB",
        cn8_codes="10039000",
    )
    assert fake.last() == {
        "memberStateCodes": "PT",
        "sectors": "Cereals",
        "marketingYears": "2025/2026",
        "weeks": "10,11",
        "partnerCodes": "GB",
        "cn8ProductCodes": "10039000",
    }
    assert frame["week"].dtype == "Int64"
    assert frame["euro_value"].dtype == "float64"
    assert frame["coefficient"].dtype == "float64"
    assert frame["cn8_product_code"].tolist() == ["10039000"] * 2
    with pytest.raises(ValueError, match="flow must be"):
        client.trade("transit")
    with pytest.raises(ValueError, match="Unknown filter 'import_categories'"):
        client.trade("export", import_categories="x")
    with pytest.raises(ValueError, match="Unknown filter 'partner'"):
        client.trade("import", partner="GB")
    fake.tables["taxud/weeklyData/import"] = []
    assert client.trade("import", import_categories="Quota").empty
    assert fake.last()["importCategories"] == "Quota"


def test_codes(client: AgrifoodClient, fake: FakeAgrifood) -> None:
    """This function checks that code lists come as records or plain strings."""
    products = client.codes("cereals", "product_codes")
    assert list(products.columns) == ["product_name", "product_code"]
    assert fake.last() == {}
    assert fake.calls[-1][0] == "cereal/products"
    cats = client.codes("beef", "categories")
    assert list(cats.columns) == ["category"]
    assert "Young bulls" in set(cats["category"])
    dairy = client.codes("dairy")
    assert list(dairy.columns) == ["product"]
    assert client.codes("cereals", "Stage-Codes")["stage_code"].iloc[0] == "CIF"
    fake.tables["taxud/weeklyData/sectors"] = ["Beef", "Cereals"]
    assert client.codes("trade", "sectors")["sector"].tolist() == ["Beef", "Cereals"]
    fake.tables["rice/types"] = []
    assert client.codes("rice", "types").empty
    with pytest.raises(ValueError, match="No code list None for cereals"):
        client.codes("cereals")
    with pytest.raises(ValueError, match="use one of none"):
        client.codes("pigmeat", "pig_classes")


def test_query(client: AgrifoodClient, fake: FakeAgrifood) -> None:
    """This function checks that any service can be read, with parameters joined by commas."""
    fake.tables["organic/prices"] = [{"organicPrice": 1.5, "memberStateCode": "FR"}]
    frame = client.query(
        "/api/organic/prices",
        {"years": 2021, "memberStateCodes": ["FR", "DE"], "months": None, "x": []},
    )
    assert fake.last() == {"years": "2021", "memberStateCodes": "FR,DE"}
    assert frame.to_dict("records") == [
        {"organic_price": 1.5, "member_state_code": "FR"}
    ]
    fake.tables["rice/production/types"] = [1006103000, 1006109000]
    assert client.query("rice/production/types")["value"].tolist() == [
        1006103000,
        1006109000,
    ]
    fake.tables["wine/descriptions"] = []
    assert client.query("wine/descriptions").empty
    with pytest.raises(RuntimeError, match="HTTP 404"):
        client.query("fruitAndVegetable/prices")


@pytest.mark.parametrize(
    ("value", "sent"),
    [
        (np.int64(2024), "2024"),
        (np.float64(2024.0), "2024"),
        (2024.0, "2024"),
        ([2023.0, 2024.0], "2023,2024"),
        (pd.Series([2023.0, None, 2024.0]), "2023,2024"),
        (np.array([2023, 2024]), "2023,2024"),
        ({2023: "a", 2024: "b"}.keys(), "2023,2024"),
        ((year for year in (2023, 2024)), "2023,2024"),
    ],
)
def test_query_numbers(
    client: AgrifoodClient, fake: FakeAgrifood, value: Any, sent: str
) -> None:
    """This function checks that a number of any type is sent, alone or among several, as a whole number."""
    fake.tables["organic/prices"] = []
    client.query("organic/prices", {"years": value})
    assert fake.last() == {"years": sent}


@pytest.mark.parametrize(
    "day",
    [
        dt.date(2025, 9, 1),
        dt.datetime(2025, 9, 1, 12, tzinfo=dt.UTC),
        pd.Timestamp("2025-09-01"),
    ],
)
def test_query_dates(client: AgrifoodClient, fake: FakeAgrifood, day: Any) -> None:
    """This function checks that a date is sent the way the API writes it."""
    fake.tables["organic/prices"] = []
    client.query("organic/prices", {"beginDate": day, "endDate": "30/09/2025"})
    assert fake.last() == {"beginDate": "01/09/2025", "endDate": "30/09/2025"}


@pytest.mark.parametrize(
    "value",
    [float("nan"), pd.NaT, pd.NA, [float("nan")], dt.date(2024, 1, 1), [object()]],
)
def test_query_refuses_other_values(
    client: AgrifoodClient, fake: FakeAgrifood, value: Any
) -> None:
    """This function checks that a value that cannot be sent raises instead of being left out."""
    with pytest.raises(TypeError, match="years cannot be"):
        client.query("organic/prices", {"years": value})
    assert fake.calls == []


@pytest.mark.parametrize("years", [np.int64(2025), 2025.0, pd.Series([2025.0])])
def test_filter_numbers(client: AgrifoodClient, fake: FakeAgrifood, years: Any) -> None:
    """This function checks that a dataset's filter takes the same numbers."""
    client.beef_prices(categories="Cows")
    client.prices("beef", years=years)
    assert fake.last() == {"years": "2025"}


class FakeResponse:
    """This class is a minimal stand-in for :class:`requests.Response`."""

    def __init__(self, status: int, body: Any = None, text: str = "") -> None:
        """This method sets up the fake."""
        self.status_code = status
        self._body = body
        self.text = text if body is None else json.dumps(body)
        self.reason = "Reason"
        self.headers: dict[str, str] = {}

    def json(self) -> Any:
        """This method returns the decoded body, or fails like a non-JSON answer."""
        if self._body is None:
            msg = "not JSON"
            raise ValueError(msg)
        return self._body


class FakeSession:
    """This class answers GETs from a queue of responses and records the calls."""

    def __init__(self, *responses: FakeResponse) -> None:
        """This method sets up the fake."""
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []
        self.headers: dict[str, str] = {}

    def get(self, url: str, **kwargs: Any) -> FakeResponse:
        """This method returns the next queued response."""
        self.calls.append({"url": url, **kwargs})
        return self.responses.pop(0)


def _session_client(session: FakeSession, **kwargs: Any) -> AgrifoodClient:
    """This function builds a client on a fake session (its sleeps are recorded, not slept)."""
    return AgrifoodClient(
        requests_per_second=None,
        session=cast("requests.Session", session),
        **kwargs,
    )


def test_request_answers_and_never_caches() -> None:
    """This function checks that answers and "No results found" are decoded; repeats go to the API again."""
    session = FakeSession(
        FakeResponse(200, load("dairy_prices")),
        FakeResponse(404, load("error_no_data")),
        FakeResponse(200, load("dairy_prices")),
        FakeResponse(404, load("error_no_data")),
    )
    client = _session_client(session)
    params = [("memberStateCodes", "NL")]
    assert client._request("dairy/prices", params) == load("dairy_prices")
    call = session.calls[0]
    assert call["url"] == "https://api.tech.ec.europa.eu/agrifood/api/dairy/prices"
    assert call["params"] == params
    assert client._request("rice/prices", params) is None
    assert client._request("dairy/prices", params) == load("dairy_prices")
    assert client._request("rice/prices", params) is None
    assert len(session.calls) == 4
    assert not hasattr(client, "cache_dir")


def test_default_session_and_repr(monkeypatch: pytest.MonkeyPatch) -> None:
    """This function checks that the client's own session sends its User-Agent, and checks repr and validation."""
    client = AgrifoodClient()
    sent: list[dict[str, Any]] = []

    def get(url: str, **kwargs: Any) -> FakeResponse:
        sent.append({"url": url, **kwargs})
        return FakeResponse(200, [])

    monkeypatch.setattr(client.session, "get", get)
    client._request("dairy/prices")
    agent = sent[0]["headers"]["User-Agent"]
    assert "pyagrifood-client/" in agent
    assert agent.endswith("+https://github.com/hmorao95/pyagrifood-client)")
    assert sent[0]["timeout"] == pytest.approx(120.0)
    assert repr(client) == "AgrifoodClient(timeout=120.0, chunk_years=1)"
    assert (
        repr(AgrifoodClient(timeout=5, chunk_years=2))
        == "AgrifoodClient(timeout=5, chunk_years=2)"
    )
    with pytest.raises(ValueError, match="chunk_years"):
        AgrifoodClient(chunk_years=0)


def test_callers_session_keeps_its_user_agent() -> None:
    """This function checks that a session with its own User-Agent keeps it (force_user_agent is off)."""
    session = FakeSession(FakeResponse(200, []))
    session.headers["User-Agent"] = "custom/1.0"
    client = _session_client(session)
    client._request("dairy/prices")
    assert "User-Agent" not in session.calls[0].get("headers", {})


def test_stock_user_agent_is_replaced() -> None:
    """This function checks that a session with only the python-requests User-Agent sends the client's."""
    session = FakeSession(FakeResponse(200, []))
    session.headers["User-Agent"] = "python-requests/2.32.0"
    client = _session_client(session)
    client._request("dairy/prices")
    assert "pyagrifood-client/" in session.calls[0]["headers"]["User-Agent"]


def test_close_keeps_a_callers_session(monkeypatch: pytest.MonkeyPatch) -> None:
    """This function checks that ``with`` closes the client's own session, never one passed in."""
    session = WrapkitSession()
    with AgrifoodClient(session=session):
        pass
    assert not session.closed
    closed: list[bool] = []
    with AgrifoodClient() as client:
        monkeypatch.setattr(client.session, "close", lambda: closed.append(True))
    assert closed == [True]


def test_http_errors_are_short() -> None:
    """This function checks that error answers become one-line messages."""
    session = FakeSession(
        FakeResponse(500, load("error_bad_date")),
        FakeResponse(404, load("error_no_resource")),
        FakeResponse(403, None, "<html><body><h1>Forbidden</h1></body></html>"),
        FakeResponse(502, None, ""),
        FakeResponse(400, ["odd"]),
        FakeResponse(400, {"status": "400"}),
        FakeResponse(200, None, "<html>maintenance</html>"),
        FakeResponse(200, {"not": "a list"}),
    )
    client = _session_client(session, max_retries=0)
    with pytest.raises(
        RuntimeError,
        match=(
            r"HTTP 500\) for beef/prices: An internal error occurred on the "
            r"server: Date format must be dd/MM/yyyy$"
        ),
    ):
        client._request("beef/prices")
    with pytest.raises(
        RuntimeError,
        match="Runtime Error: No matching resource found for given API Request",
    ):
        client._request("fruitAndVegetable/prices")
    with pytest.raises(RuntimeError, match=r"HTTP 403\) for x: Forbidden$"):
        client._request("x")
    with pytest.raises(RuntimeError, match=r"HTTP 502\) for x: Reason$"):
        client._request("x")
    with pytest.raises(RuntimeError, match=r"\['odd'\]"):
        client._request("x")
    with pytest.raises(RuntimeError, match="'status': '400'"):
        client._request("x")
    with pytest.raises(RuntimeError, match="Unexpected answer for x: <html>"):
        client._request("x")
    with pytest.raises(RuntimeError, match="Unexpected answer"):
        client._request("x")


def test_no_data_detection() -> None:
    """This function checks that only the 404 that says so means no data."""
    assert client_module._is_no_data(404, load("error_no_data"))
    assert not client_module._is_no_data(404, load("error_no_resource"))
    assert not client_module._is_no_data(500, load("error_no_data"))
    assert not client_module._is_no_data(404, None)


def test_retries_but_not_on_bad_parameters() -> None:
    """This function checks that 503 is retried; the 500 for a malformed parameter is not."""
    session = FakeSession(
        FakeResponse(503, {"message": "busy"}),
        FakeResponse(200, []),
        FakeResponse(500, load("error_bad_date")),
    )
    client = _session_client(session, max_retries=2)
    assert client._request("x") == []
    assert len(session.calls) == 2
    with pytest.raises(RuntimeError, match="HTTP 500"):
        client._request("y")
    assert len(session.calls) == 3


def test_rate_limit_default_is_one_per_second() -> None:
    """This function checks that the default, ``None`` and ``0`` all mean the limit: one request a second."""
    assert RATE_LIMIT.interval == pytest.approx(1.0)
    assert "no published limit" in RATE_LIMIT.source
    for rate in (None, 0, 1.0):
        client = AgrifoodClient(requests_per_second=rate)
        assert client._throttle.interval == pytest.approx(1.0)
    assert AgrifoodClient()._throttle.interval == pytest.approx(1.0)


def test_rate_limit_allows_slower_but_not_faster() -> None:
    """This function checks that a slower rate is kept; a faster one raises at construction."""
    slow = AgrifoodClient(requests_per_second=0.25)
    assert slow._throttle.interval == pytest.approx(4.0)
    with pytest.raises(RateLimitError, match="exceeds the provider's limit"):
        AgrifoodClient(requests_per_second=2)


def test_every_request_waits_on_shared_throttle(sleeps: list[float]) -> None:
    """This function checks that requests from any client are spaced a second apart."""
    session = FakeSession(FakeResponse(200, []), FakeResponse(200, []))
    first = _session_client(session)
    second = _session_client(session)
    assert first._request("a") == []
    assert sleeps == []
    assert second._request("b") == []
    assert sleeps == [pytest.approx(1.0, abs=0.05)]


def test_repeat_requests_are_throttled(sleeps: list[float]) -> None:
    """This function checks that with no cache, a repeat request is sent again and waits its turn."""
    session = FakeSession(FakeResponse(200, []), FakeResponse(200, []))
    client = _session_client(session)
    assert client._request("a") == []
    assert client._request("a") == []
    assert len(session.calls) == 2
    assert sleeps == [pytest.approx(1.0, abs=0.05)]


def test_retries_wait_on_throttle(sleeps: list[float]) -> None:
    """This function checks that each retry waits its back-off and then for the throttle too."""
    session = FakeSession(FakeResponse(502, {}), FakeResponse(200, []))
    client = _session_client(session, max_retries=1)
    assert client._request("x") == []
    assert len(session.calls) == 2
    backoff, throttle = sleeps
    assert backoff == pytest.approx(2.0, rel=0.25)
    assert throttle == pytest.approx(1.0, abs=0.05)


def test_retry_after_is_honoured(sleeps: list[float]) -> None:
    """This function checks that a 429's Retry-After is waited out in full; one over 120 s is not retried."""
    busy = FakeResponse(429, {"message": "slow down"})
    busy.headers["Retry-After"] = "90"
    session = FakeSession(busy, FakeResponse(200, []))
    client = _session_client(session, max_retries=1)
    assert client._request("x") == []
    assert sleeps[0] == pytest.approx(90.0)
    long_wait = FakeResponse(429, {"message": "slow down"})
    long_wait.headers["Retry-After"] = "600"
    session.responses.append(long_wait)
    with pytest.raises(RuntimeError, match="HTTP 429"):
        client._request("y")
    assert len(session.calls) == 3


def test_writers(client: AgrifoodClient, tmp_path: Path) -> None:
    """This function checks that each writer fetches and writes its format."""
    args = {"start": "2025-09", "end": "2025-09", "member_states": "NL"}
    csv = client.to_csv(tmp_path / "d.csv", "dairy", **args, as_polars=True)
    assert pd.read_csv(csv)["product"].tolist() == ["BUTTER", "SMP", "WHEYPOWDER"]
    xlsx = client.to_excel(tmp_path / "d.xlsx", "dairy", **args, tidy=True)
    assert pd.read_excel(xlsx, sheet_name="data")["value"].tolist() == [
        677.41,
        73.45,
        190.01,
    ]
    parquet = client.to_parquet(tmp_path / "p.parquet", "cereals_production")
    assert pd.read_parquet(parquet)["crop"].tolist() == ["Barley"]
    records = json.loads(
        client.to_json(tmp_path / "d.json", "dairy", **args).read_text("utf-8")
    )
    assert records[0]["begin_date"].startswith("2025-09-08")
