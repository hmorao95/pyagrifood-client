"""Unit tests for :mod:`pyagrifood`.

The tests never touch the network. A small in-memory Agri-food service, fed
with trimmed answers captured from the live API (``tests/fixtures``, one file
per service path), mimics the member-state, year and ``beginDate``/``endDate``
filters (a row is returned only when its whole period lies inside the range);
it answers the client through :meth:`AgrifoodClient._request` (the single HTTP
choke point), or a fake ``requests.Session`` is put underneath that method.
"""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

import fire
import pandas as pd
import polars as pl
import pytest
import requests

from pyagrifood import (
    DATASETS,
    MEMBER_STATES,
    RATE_LIMIT,
    AgrifoodClient,
    RateLimitError,
    core,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

FIXTURES = Path(__file__).parent / "fixtures"


def _load(name: str) -> Any:
    """Read one fixture file."""
    return json.loads((FIXTURES / f"{name}.json").read_text("utf-8"))


def _day(text: str) -> pd.Timestamp:
    """Parse an API date."""
    return pd.Timestamp(pd.to_datetime(text, format="%d/%m/%Y"))


# --------------------------------------------------------------------------- #
# A fake Agri-food service
# --------------------------------------------------------------------------- #
class FakeAgrifood:
    """An in-memory stand-in for the Agri-food services."""

    def __init__(self) -> None:
        """Start with no overrides; fixtures are read on demand."""
        self.calls: list[tuple[str, dict[str, str]]] = []
        self.tables: dict[str, list[Any]] = {}

    def last(self, endpoint: str | None = None) -> dict[str, str]:
        """The parameters of the last request (to one service)."""
        return next(q for e, q in reversed(self.calls) if endpoint in {None, e})

    def rows(self, endpoint: str) -> list[Any]:
        """The full table behind one service."""
        if endpoint in self.tables:
            return self.tables[endpoint]
        file = FIXTURES / f"{endpoint.replace('/', '_')}.json"
        if not file.exists():
            msg = f"Agri-food API error (HTTP 404) for {endpoint}: Runtime Error"
            raise RuntimeError(msg)
        return cast("list[Any]", json.loads(file.read_text("utf-8")))

    @staticmethod
    def _keep(row: dict[str, Any], query: dict[str, str]) -> bool:
        """Whether a row passes the member-state, year and date filters."""
        states = query.get("memberStateCodes")
        if states and row.get("memberStateCode") not in states.split(","):
            return False
        years = query.get("years")
        if years and "year" in row and str(row["year"]) not in years.split(","):
            return False
        if "beginDate" in query:
            low, high = _day(query["beginDate"]), _day(query["endDate"])
            return bool(_day(row["beginDate"]) >= low and _day(row["endDate"]) <= high)
        return True

    def request(self, endpoint: str, params: Any = ()) -> list[Any] | None:
        """Answer one request like the portal would."""
        query = dict(params)
        self.calls.append((endpoint, query))
        rows = [
            r
            for r in self.rows(endpoint)
            if not isinstance(r, dict) or self._keep(r, query)
        ]
        return rows or None


@pytest.fixture(autouse=True)
def _close_cli_log_handlers() -> Iterator[None]:
    """Remove the handlers a CLI run attached, so no log file stays open."""
    yield
    logger = logging.getLogger("pyagrifood")
    for handler in list(logger.handlers):
        if getattr(handler, core._CLI_HANDLER_FLAG, False):
            logger.removeHandler(handler)
            handler.close()
    logger.setLevel(logging.NOTSET)


@pytest.fixture
def fake() -> FakeAgrifood:
    """The fake service behind the ``client`` fixture."""
    return FakeAgrifood()


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, fake: FakeAgrifood) -> AgrifoodClient:
    """A cache-free client answered by the fake service."""
    monkeypatch.setattr(
        AgrifoodClient,
        "_request",
        lambda self, endpoint, params=(): fake.request(endpoint, params),
    )
    return AgrifoodClient(cache_dir=None, requests_per_second=None)


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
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
    assert core._to_number(raw) == pytest.approx(number)


@pytest.mark.parametrize(
    "raw", [None, "", "€", "n.a.", True, float("nan"), "-.-", "1-2"]
)
def test_to_number_missing(raw: object) -> None:
    """Missing or unreadable prices are NaN."""
    assert pd.isna(core._to_number(raw))


def test_month_and_quarter() -> None:
    """Months by number or (abbreviated) name; quarters to their first month."""
    assert core._month_number("January") == 1
    assert core._month_number("Sep") == 9
    assert core._month_number(5) == 5
    assert core._month_number("13") is None
    assert core._month_number(None) is None
    assert core._month_number("Annual") is None
    assert core._quarter_month("Q3") == 7
    assert core._quarter_month(None) is None
    assert core._quarter_month("Q5") is None


def test_bounds(monkeypatch: pytest.MonkeyPatch) -> None:
    """Period labels cover their period; no end means today."""
    day = pd.Timestamp
    assert core._bounds("2024", "2024") == (day("2024-01-01"), day("2024-12-31"))
    assert core._bounds("2024-Q2", "2024-06") == (
        day("2024-04-01"),
        day("2024-06-30"),
    )
    assert core._bounds(2024, "2024-03-15") == (day("2024-01-01"), day("2024-03-15"))
    assert core._bounds(None, None) is None
    assert core._bounds("", " ") is None
    monkeypatch.setattr(
        pd.Timestamp, "today", classmethod(lambda _cls: day("2025-02-03 10:00"))
    )
    assert core._bounds("2025", None) == (day("2025-01-01"), day("2025-02-03"))
    with pytest.raises(ValueError, match="Give a start"):
        core._bounds(None, "2024")
    with pytest.raises(ValueError, match="is after end"):
        core._bounds("2025", "2024")
    with pytest.raises(ValueError, match="Cannot parse"):
        core._bounds("soon", None)


def test_year_chunks() -> None:
    """Ranges split on calendar years and cover the range exactly."""
    day = pd.Timestamp
    assert core._year_chunks(day("2023-06-15"), day("2025-02-01"), 1) == [
        (day("2023-06-15"), day("2023-12-31")),
        (day("2024-01-01"), day("2024-12-31")),
        (day("2025-01-01"), day("2025-02-01")),
    ]
    assert core._year_chunks(day("2023-06-15"), day("2025-02-01"), 2) == [
        (day("2023-06-15"), day("2024-12-31")),
        (day("2025-01-01"), day("2025-02-01")),
    ]


def test_small_helpers() -> None:
    """Filter values, member states, names and endpoints."""
    assert core._as_list(None) == []
    assert core._as_list("FR") == ["FR"]
    assert core._as_list(2024) == ["2024"]
    assert core._as_list(cast("Any", ["a", " ", None, float("nan"), 3])) == ["a", "3"]
    assert core._member_states(["fr", "gr", "EU+UK"]) == ["FR", "EL", "EU+UK"]
    assert core._camel("product_codes") == "productCodes"
    assert core._camel("years") == "years"
    assert core._endpoint("/api/cereal/prices/") == "cereal/prices"
    assert core._endpoint("taxud/weeklyData/sectors") == "taxud/weeklyData/sectors"
    for bad in ("", "cereal prices", "../x", "cereal/prices?x=1"):
        with pytest.raises(ValueError, match="service path"):
            core._endpoint(bad)
    assert core._values("a") == "a"
    assert core._values(("a", 1, 2.5)) == ["a", 1, "2.5"]
    assert core._values(None) is None
    assert core._values(2.5) is None
    assert core._begins_after({"beginDate": "02/01/2025"}, pd.Timestamp("2024-12-31"))
    assert not core._begins_after(
        {"beginDate": "31/12/2024"}, pd.Timestamp("2024-12-31")
    )
    assert not core._begins_after({}, pd.Timestamp("2024-12-31"))


def test_dataset_lookup() -> None:
    """Keys ignore case and hyphens; production keys may drop their suffix."""
    assert core._dataset("Cereals").key == "cereals"
    assert core._dataset("raw-milk", "prices").key == "raw_milk"
    assert core._dataset("cereals", "production").key == "cereals_production"
    assert core._dataset("dairy_production", "production").key == "dairy_production"
    assert core._dataset("beef_production").kind == "production"
    with pytest.raises(ValueError, match="Unknown prices 'cereals_production'"):
        core._dataset("cereals_production", "prices")
    with pytest.raises(ValueError, match="Unknown production 'wine'"):
        core._dataset("wine", "production")
    with pytest.raises(ValueError, match="Unknown dataset 'nosuch'"):
        core._dataset("nosuch")


def test_registry_is_consistent() -> None:
    """Every code list belongs to a filter; filters and measures are unique."""
    for spec in DATASETS.values():
        assert set(spec.code_lists) <= set(spec.params), spec.key
        assert len(set(spec.params.values())) == len(spec.filters), spec.key
        assert spec.kind in {"prices", "production"}
        assert spec.period in {"dates", "years", "none"}
        assert ("measure" in spec.dims) == (spec.kind == "production")
        assert len({m.column for m in spec.measures}) == len(spec.measures)
    assert DATASETS["eggs"].params["weeks"] == "weekNumbers"
    assert DATASETS["oilseeds_production"].params["crop_type"] == "type"


def test_datasets_and_member_states() -> None:
    """The static listings."""
    table = AgrifoodClient.datasets()
    assert len(table) == len(DATASETS)
    cereals = table.set_index("key").loc["cereals"]
    assert cereals["endpoint"] == "cereal/prices"
    assert "product_codes" in cereals["filters"]
    assert "stage_codes" in cereals["code_lists"]
    assert not table.set_index("key").loc["sugar", "member_states"]
    assert set(AgrifoodClient.datasets("production")["kind"]) == {"production"}
    states = AgrifoodClient.member_states()
    assert len(states) == len(MEMBER_STATES)
    assert states.set_index("code").loc["EL", "name"] == "Greece"


# --------------------------------------------------------------------------- #
# Prices
# --------------------------------------------------------------------------- #
def test_cereal_prices(client: AgrifoodClient, fake: FakeAgrifood) -> None:
    """Typed default frame: dates, decimal commas, null prices."""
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
    assert by_state.loc["LT", "price"] == pytest.approx(96.95)
    assert by_state.loc["DK", "price"] == pytest.approx(0.0)
    assert frame.loc[frame["member_state_code"] == "EU+UK", "price"].isna().all()
    durum = frame[(frame["member_state_code"] == "FR") & (frame["week_number"] == 11)]
    assert durum["price"].tolist() == pytest.approx([266.86, 190.26])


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


def test_prices_without_dates_send_no_date(
    client: AgrifoodClient, fake: FakeAgrifood
) -> None:
    """No start means one request without a date range."""
    frame = client.prices("pigmeat", member_states="se", marketing_years=2025)
    assert fake.last() == {"memberStateCodes": "SE", "marketingYears": "2025"}
    assert frame["pig_class"].tolist() == ["Piglet"]
    assert frame["unit"].tolist() == ["P"]


def test_chunks_keep_new_year_weeks_once(
    monkeypatch: pytest.MonkeyPatch, fake: FakeAgrifood
) -> None:
    """A week across a chunk boundary is fetched by the earlier chunk only."""

    def week(begin: str, end: str, number: int, price: str) -> dict[str, Any]:
        return {
            **_load("pigmeat_prices_new_year")[0],
            "beginDate": begin,
            "endDate": end,
            "weekNumber": number,
            "price": price,
        }

    fake.tables["pigmeat/prices"] = [
        week("09/12/2024", "15/12/2024", 50, "€199.91"),
        week("16/12/2024", "22/12/2024", 51, "€200.44"),
        week("23/12/2024", "29/12/2024", 52, "€201.06"),
        *_load("pigmeat_prices_new_year"),
        week("06/01/2025", "12/01/2025", 2, "€198.74"),
    ]
    monkeypatch.setattr(
        AgrifoodClient,
        "_request",
        lambda self, endpoint, params=(): fake.request(endpoint, params),
    )
    client = AgrifoodClient(cache_dir=None, requests_per_second=None)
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
    assert tidy["value"].tolist() == pytest.approx([200.44, 201.06, 201.47, 198.74])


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
    """Each shortcut reaches its service with the API's parameter names."""
    frame = getattr(client, method)(**kwargs)
    query = fake.last(endpoint)
    assert query == expected
    assert not frame.empty
    assert frame["price"].notna().all()
    tidy = getattr(client, method)(**kwargs, tidy=True)
    key = method.removesuffix("_prices")
    spec = core._dataset({"egg": "eggs", "oilseed": "oilseeds"}.get(key, key))
    assert list(tidy.columns) == ["date", *spec.dims, "value", "unit"]


def test_shortcut_keys_match_datasets() -> None:
    """The shortcut names map to price datasets."""
    for name in ("egg", "sheep_goat", "fruit_veg", "olive_oil", "raw_milk"):
        key = {"egg": "eggs"}.get(name, name)
        assert DATASETS[key].kind == "prices"


def test_monthly_prices_and_other_datasets(client: AgrifoodClient) -> None:
    """Monthly series, cuts and live animals through prices()."""
    milk = client.raw_milk_prices("2025-06", "2025-06", "DE", tidy=True)
    assert milk["date"].tolist() == [pd.Timestamp("2025-06-01")] * 2
    crops = client.prices("protein_crops", "2024-07", "2024-07", tidy=True)
    assert set(crops["unit"]) == {"EUR/t"}
    assert crops["value"].tolist() == pytest.approx([273.13, 265.0])
    cuts = client.prices("beef_cuts_monthly", "2025-01", "2025-01", "DE")
    assert cuts["month_number"].dtype == "Int64"
    live = client.prices("beef_live", "2025-09", "2025-09", tidy=True)
    assert set(live["unit"]) == {"€/kg", "€/head"}
    fv = client.fruit_veg_prices("2025-09", "2025-09", "ES")
    assert fv["is_calculated"].tolist() == ["N", "N"]
    assert fv["period"].dtype == "Int64"


def test_fertiliser_prices(client: AgrifoodClient, fake: FakeAgrifood) -> None:
    """Dates from year and month; start/end become years and cut the rows."""
    frame = client.fertiliser_prices("2020-12", "2025-01")
    assert fake.last()["years"] == "2020,2021,2022,2023,2024,2025"
    assert frame["date"].tolist() == list(
        pd.to_datetime(["2020-12-01", "2025-01-01", "2025-01-01", "2025-01-01"])
    )
    jan = client.fertiliser_prices(
        "2025-01", "2025-01", products="K (Potash)", tidy=True
    )
    assert fake.last() == {"years": "2025", "products": "K (Potash)"}
    assert jan["value"].tolist() == [330.0, 365.0, 552.0]
    explicit = client.prices("fertiliser", "2025", "2025", years=2020)
    assert fake.last()["years"] == "2020"
    assert explicit.empty
    every = client.prices("fertiliser")
    assert "years" not in fake.last()
    assert len(every) == 4
    with pytest.raises(ValueError, match="no member-state filter"):
        client.prices("fertiliser", member_states="FR")


def test_quarter_fallback(client: AgrifoodClient, fake: FakeAgrifood) -> None:
    """A row with a quarter but no month starts at the quarter."""
    row = {**_load("fertiliser_prices")[0], "month": None, "quarter": "Q2"}
    fake.tables["fertiliser/prices"] = [row, {**row, "year": None}]
    frame = client.fertiliser_prices()
    assert frame["date"].iloc[0] == pd.Timestamp("2025-04-01")
    assert pd.isna(frame["date"].iloc[1])


def test_sugar_prices(client: AgrifoodClient, fake: FakeAgrifood) -> None:
    """Sugar has no date filter: the rows are cut by month."""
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
    """Unknown filters are refused; nothing matched gives typed empty frames."""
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
    """A filter given but empty raises instead of returning every row."""
    with pytest.raises(ValueError, match="product_codes was given but holds no"):
        client.prices("cereals", "2025", "2025", product_codes=[])
    with pytest.raises(ValueError, match="member_states was given but holds no"):
        client.prices("cereals", "2025", "2025", member_states=[])
    with pytest.raises(ValueError, match="partners was given but holds no"):
        client.trade("export", partners=["", " "])
    with pytest.raises(ValueError, match="member_states was given"):
        client.trade("export", member_states="")
    assert fake.calls == []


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
    with pytest.raises(ImportError, match=r"eu-agrifood-api\[polars\]"):
        client.prices("dairy", as_polars=True)


# --------------------------------------------------------------------------- #
# Production and trade
# --------------------------------------------------------------------------- #
def test_cereal_production(client: AgrifoodClient, fake: FakeAgrifood) -> None:
    """Annual crop production, tidy with units."""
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
        ["area", 1808.5, "1000 ha"],
        ["gross_production", 9783.01, "1000 t"],
        ["yield", 5.41, "t/ha"],
    ]
    fake.tables["oilseeds/production"] = []
    assert client.production("oilseeds", crop_type="protein").empty
    assert fake.last("oilseeds/production") == {"type": "protein"}


def test_meat_and_dairy_production(client: AgrifoodClient) -> None:
    """Monthly slaughterings and dairy volumes with per-row units."""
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


def test_trade(client: AgrifoodClient, fake: FakeAgrifood) -> None:
    """Weekly trade: parameter names and types."""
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


# --------------------------------------------------------------------------- #
# Code lists and other services
# --------------------------------------------------------------------------- #
def test_codes(client: AgrifoodClient, fake: FakeAgrifood) -> None:
    """Code lists as records or plain strings."""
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
    """Any service, parameters joined by commas."""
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


# --------------------------------------------------------------------------- #
# HTTP layer and cache
# --------------------------------------------------------------------------- #
class FakeResponse:
    """A minimal stand-in for :class:`requests.Response`."""

    def __init__(self, status: int, body: Any = None, text: str = "") -> None:
        """Set up the fake."""
        self.status_code = status
        self._body = body
        self.text = text if body is None else json.dumps(body)
        self.reason = "Reason"
        self.headers: dict[str, str] = {}

    def json(self) -> Any:
        """Return the decoded body, or fail like a non-JSON answer."""
        if self._body is None:
            msg = "not JSON"
            raise ValueError(msg)
        return self._body


class FakeSession:
    """Answers GETs from a queue of responses and records the calls."""

    def __init__(self, *responses: FakeResponse) -> None:
        """Set up the fake."""
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []
        self.headers: dict[str, str] = {}

    def get(self, url: str, **kwargs: Any) -> FakeResponse:
        """Return the next queued response."""
        self.calls.append({"url": url, **kwargs})
        return self.responses.pop(0)


def _session_client(
    session: FakeSession, tmp_path: Path | None = None, **kwargs: Any
) -> AgrifoodClient:
    """Build a client on a fake session (its sleeps are recorded, not slept)."""
    return AgrifoodClient(
        cache_dir=tmp_path,
        requests_per_second=None,
        session=cast("requests.Session", session),
        **kwargs,
    )


def test_request_caches_answers(tmp_path: Path) -> None:
    """Answers, "No results found" included, are cached on disk."""
    session = FakeSession(
        FakeResponse(200, _load("dairy_prices")),
        FakeResponse(404, _load("error_no_data")),
    )
    client = _session_client(session, tmp_path)
    params = [("memberStateCodes", "NL")]
    assert client._request("dairy/prices", params) == _load("dairy_prices")
    call = session.calls[0]
    assert call["url"] == "https://api.tech.ec.europa.eu/agrifood/api/dairy/prices"
    assert call["params"] == params
    assert client._request("rice/prices", params) is None
    again = _session_client(session, tmp_path)
    assert again._request("dairy/prices", params) == _load("dairy_prices")
    assert again._request("rice/prices", params) is None
    assert len(session.calls) == 2
    assert len(list(tmp_path.iterdir())) == 2


def test_default_session_and_cache_dir(fake_home: Path) -> None:
    """Default session, cache directory and repr."""
    client = AgrifoodClient()
    assert client.cache_dir == fake_home / ".cache" / "pyagrifood"
    assert "eu-agrifood-api" in str(client.session.headers["User-Agent"])
    assert repr(client).endswith("chunk_years=1)")
    with pytest.raises(ValueError, match="chunk_years"):
        AgrifoodClient(chunk_years=0)


def test_http_errors_are_short() -> None:
    """Error answers become one-line messages."""
    session = FakeSession(
        FakeResponse(500, _load("error_bad_date")),
        FakeResponse(404, _load("error_no_resource")),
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
    """Only the 404 that says so means no data."""
    assert core._is_no_data(404, _load("error_no_data"))
    assert not core._is_no_data(404, _load("error_no_resource"))
    assert not core._is_no_data(500, _load("error_no_data"))
    assert not core._is_no_data(404, None)


def test_retries_but_not_on_bad_parameters() -> None:
    """503 is retried; the 500 for a malformed parameter is not."""
    session = FakeSession(
        FakeResponse(503, {"message": "busy"}),
        FakeResponse(200, []),
        FakeResponse(500, _load("error_bad_date")),
    )
    client = _session_client(session, max_retries=2)
    assert client._request("x") == []
    assert len(session.calls) == 2
    with pytest.raises(RuntimeError, match="HTTP 500"):
        client._request("y")
    assert len(session.calls) == 3


def test_rate_limit_default_is_one_per_second() -> None:
    """The default, ``None`` and ``0`` all mean the limit: one request a second."""
    assert RATE_LIMIT.interval == pytest.approx(1.0)
    assert "no published limit" in RATE_LIMIT.source
    for rate in (None, 0, 1.0):
        client = AgrifoodClient(cache_dir=None, requests_per_second=rate)
        assert client._throttle.interval == pytest.approx(1.0)
    assert AgrifoodClient(cache_dir=None)._throttle.interval == pytest.approx(1.0)


def test_rate_limit_allows_slower_but_not_faster() -> None:
    """A slower rate is kept; a faster one raises at construction."""
    slow = AgrifoodClient(cache_dir=None, requests_per_second=0.25)
    assert slow._throttle.interval == pytest.approx(4.0)
    with pytest.raises(RateLimitError, match="exceeds the provider's limit"):
        AgrifoodClient(cache_dir=None, requests_per_second=2)


def test_every_request_waits_on_shared_throttle(sleeps: list[float]) -> None:
    """Requests from any client are spaced a second apart; cache hits never wait."""
    session = FakeSession(FakeResponse(200, []), FakeResponse(200, []))
    first = _session_client(session)
    second = _session_client(session)
    assert first._request("a") == []
    assert sleeps == []
    assert second._request("b") == []
    assert sleeps == [pytest.approx(1.0, abs=0.05)]


def test_cache_hits_do_not_wait(tmp_path: Path, sleeps: list[float]) -> None:
    """A cached answer is served without touching the throttle."""
    session = FakeSession(FakeResponse(200, []))
    client = _session_client(session, tmp_path)
    assert client._request("a") == []
    assert client._request("a") == []
    assert len(session.calls) == 1
    assert sleeps == []


def test_retries_wait_on_throttle(sleeps: list[float]) -> None:
    """Each retry waits its back-off and then for the throttle too."""
    session = FakeSession(FakeResponse(502, {}), FakeResponse(200, []))
    client = _session_client(session, max_retries=1)
    assert client._request("x") == []
    assert len(session.calls) == 2
    backoff, throttle = sleeps
    assert backoff == pytest.approx(2.0, rel=0.25)
    assert throttle == pytest.approx(1.0, abs=0.05)


def test_retry_after_is_honoured(sleeps: list[float]) -> None:
    """A 429's Retry-After is waited out in full; one over 120 s is not retried."""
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


# --------------------------------------------------------------------------- #
# Writers and incremental updates
# --------------------------------------------------------------------------- #
def test_writers(client: AgrifoodClient, tmp_path: Path) -> None:
    """Each writer fetches and writes its format."""
    args = {"start": "2025-09", "end": "2025-09", "member_states": "NL"}
    csv = client.to_csv(tmp_path / "d.csv", "dairy", **args, as_polars=True)
    assert pd.read_csv(csv)["product"].tolist() == ["BUTTER", "SMP", "WHEYPOWDER"]
    xlsx = client.to_excel(tmp_path / "d.xlsx", "dairy", **args, tidy=True)
    assert pd.read_excel(xlsx, sheet_name="data")["value"].tolist() == [
        560.0,
        225.0,
        90.0,
    ]
    parquet = client.to_parquet(tmp_path / "p.parquet", "cereals_production")
    assert pd.read_parquet(parquet)["crop"].tolist() == ["Barley"]
    records = json.loads(
        client.to_json(tmp_path / "d.json", "dairy", **args).read_text("utf-8")
    )
    assert records[0]["begin_date"].startswith("2025-09-08")


def test_new_observations(
    client: AgrifoodClient, fake: FakeAgrifood, tmp_path: Path
) -> None:
    """Rows missing from (or revised since) an extract."""
    args: dict[str, Any] = {"start": "2025-09", "member_states": "NL"}
    first = client.new_observations(tmp_path / "none.csv", "dairy", **args)
    assert len(first) == 3
    rows = _load("dairy_prices")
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
    """First run, an up-to-date run and a revision."""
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
    rows = _load("dairy_prices")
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
    """Production series update the same way."""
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
    """The look-back year's annual rows, fetched anyway, are compared too."""
    barley = _load("cereal_production")[0]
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


# --------------------------------------------------------------------------- #
# Command line
# --------------------------------------------------------------------------- #
@pytest.fixture
def cli(client: AgrifoodClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    """The CLI class, building the fake-backed client, run from ``tmp_path``."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(core, "AgrifoodClient", lambda: client)
    return core._Cli


def test_cli_reference(cli: Any, fake: FakeAgrifood, tmp_path: Path) -> None:
    """Listing commands print tables or write files."""
    text = fire.Fire(cli, command=["datasets"])
    assert "cereal/prices" in text
    assert "code_lists" not in text
    assert "beef_production" not in fire.Fire(
        cli, command=["datasets", "--kind", "prices"]
    )
    assert "Greece" in fire.Fire(cli, command=["member-states"])
    assert "BLTPAN" in fire.Fire(cli, command=["codes", "cereals", "product_codes"])
    status = fire.Fire(
        cli, command=["codes", "beef", "--name", "categories", "--out", "c.csv"]
    )
    assert status == f"Wrote 8 rows -> {Path('outputs') / 'c.csv'}"
    assert "Young bulls" in (tmp_path / "outputs" / "c.csv").read_text("utf-8")
    status = fire.Fire(cli, command=["datasets", "--out", "d.json"])
    assert "code_lists" in (tmp_path / "outputs" / "d.json").read_text("utf-8")


def test_cli_prices(cli: Any, fake: FakeAgrifood, tmp_path: Path) -> None:
    """Prices with dataset filters as flags."""
    text = fire.Fire(
        cli,
        command=[
            "prices",
            "cereals",
            "--start",
            "2025-09",
            "--end",
            "2025-09",
            "--member-states",
            "FR",
            "--product-codes",
            "DUR,BLTPAN",
            "--stage-codes",
            "DEPPORT",
            "--tidy",
        ],
    )
    assert fake.last() == {
        "memberStateCodes": "FR",
        "productCodes": "DUR,BLTPAN",
        "stageCodes": "DEPPORT",
        "beginDate": "01/09/2025",
        "endDate": "30/09/2025",
    }
    assert "Durum wheat" in text
    assert "begin_date" not in text
    fire.Fire(
        cli,
        command=["prices", "pigmeat", "--marketing_years", "2025", "--weeks", "36,37"],
    )
    assert fake.last() == {"marketingYears": "2025", "weeks": "36,37"}
    fire.Fire(cli, command=["prices", "olive-oil", "--marketing-years", "2024/2025"])
    assert fake.last()["marketingYears"] == "2024/2025"
    status = fire.Fire(
        cli, command=["prices", "dairy", "--start", "2025", "--out", "d.parquet"]
    )
    assert status == f"Wrote 3 rows -> {Path('outputs') / 'd.parquet'}"
    assert (
        fire.Fire(cli, command=["prices", "dairy", "--start", "2020", "--end", "2020"])
        == "No rows."
    )


def test_cli_production_trade_query(cli: Any, fake: FakeAgrifood) -> None:
    """Production, trade and query commands."""
    text = fire.Fire(
        cli,
        command=[
            "production",
            "cereals",
            "--start",
            "2024",
            "--end",
            "2024",
            "--crops",
            "Barley",
            "--tidy",
        ],
    )
    assert "gross_production" in text
    assert fake.last() == {"years": "2024", "crops": "Barley"}
    text = fire.Fire(
        cli,
        command=[
            "trade",
            "export",
            "--member-states",
            "PT",
            "--sectors",
            "Cereals",
            "--weeks",
            "10",
        ],
    )
    assert "Sao Tome" in text
    assert fake.last() == {
        "memberStateCodes": "PT",
        "sectors": "Cereals",
        "weeks": "10",
    }
    fake.tables["organic/prices"] = [{"organicPrice": 1.5, "memberStateCode": "FR"}]
    text = fire.Fire(
        cli,
        command=[
            "query",
            "organic/prices",
            "--params",
            "years=2021;memberStateCodes=FR",
        ],
    )
    assert "organic_price" in text
    assert fake.last() == {"years": "2021", "memberStateCodes": "FR"}


def test_cli_update_csv(cli: Any, tmp_path: Path, fake: FakeAgrifood) -> None:
    """update-csv creates the file in outputs/, then reports the delta."""
    status = fire.Fire(
        cli,
        command=[
            "update-csv",
            "nl.csv",
            "dairy",
            "--start",
            "2025-09",
            "--member-states",
            "NL",
            "--products",
            "BUTTER",
        ],
    )
    target = Path("outputs") / "nl.csv"
    assert status == f"Wrote 3 new/revised rows -> {target}"
    assert fake.last()["products"] == "BUTTER"
    status = fire.Fire(
        cli,
        command=[
            "update-csv",
            "nl.csv",
            "dairy",
            "--start",
            "2025-09",
            "--member-states",
            "NL",
        ],
    )
    assert status == f"Wrote 0 new/revised rows -> {target}"
    assert (tmp_path / target).exists()


def test_cli_update_csv_header_only(cli: Any, fake: FakeAgrifood) -> None:
    """--start still applies while the stored file holds only its header."""
    target = Path("outputs") / "nl.csv"
    target.parent.mkdir()
    target.write_text("date,member_state_code,product,value,unit\n", "utf-8")
    status = fire.Fire(
        cli, command=["update-csv", "nl.csv", "dairy", "--start", "2025-09"]
    )
    stored = pd.read_csv(target)
    assert not stored.empty
    assert status == f"Wrote {len(stored)} new/revised rows -> {target}"
    assert fake.calls[0][1]["beginDate"] == "01/09/2025"


def test_split_and_filters() -> None:
    """Multi-value arguments split on ; or , and flags lose their hyphens."""
    assert core._split(None) is None
    assert core._split("a; b,,c") == ["a", "b", "c"]
    assert core._split(("ES", "FR")) == ["ES", "FR"]
    assert core._split(2024) == ["2024"]
    assert core._cli_filters({"product-codes": ("A", "B"), "weeks": 10}) == {
        "product_codes": ["A", "B"],
        "weeks": ["10"],
    }


def test_main_turns_errors_into_exit_code(
    cli: Any, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Expected errors print one line and exit 1."""
    monkeypatch.setattr(sys, "argv", ["eu-agrifood-api", "prices", "nosuch"])
    with pytest.raises(SystemExit) as excinfo:
        core.main()
    assert excinfo.value.code == 1
    assert "Error: Unknown prices 'nosuch'" in capsys.readouterr().err


def test_main_runs_and_logs_to_file(
    cli: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """main() runs a command and writes the log file."""
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "x",
            "prices",
            "dairy",
            "--start",
            "2025-09",
            "--log-file",
            "run.log",
            "--log-level",
            "info",
        ],
    )
    core.main()
    log = (tmp_path / "outputs" / "run.log").read_text("utf-8")
    assert "dairy: fetched 3 rows" in log


# --------------------------------------------------------------------------- #
# Packaging
# --------------------------------------------------------------------------- #
def test_version_matches_citation() -> None:
    """The version in pyproject.toml and CITATION.cff agree."""
    root = Path(__file__).resolve().parents[1]
    pyproject = (root / "pyproject.toml").read_text("utf-8")
    citation = (root / "CITATION.cff").read_text("utf-8")
    version = pyproject.split('version = "', 1)[1].split('"', 1)[0]
    assert f'version: "{version}"' in citation


# --------------------------------------------------------------------------- #
# Live smoke test (opt in with -m live)
# --------------------------------------------------------------------------- #
@pytest.mark.live
def test_live_prices(tmp_path: Path) -> None:
    """French wheat prices and the cereal products from the real API."""
    client = AgrifoodClient(cache_dir=tmp_path)
    assert "BLTPAN" in set(client.codes("cereals", "product_codes")["product_code"])
    wheat = client.cereal_prices(
        "2025-09-01", "2025-09-14", "FR", product_codes="BLTPAN", tidy=True
    )
    assert set(wheat["date"]) == {
        pd.Timestamp("2025-09-01"),
        pd.Timestamp("2025-09-08"),
    }
    assert wheat["value"].between(100, 500).all()
    pigs = client.pigmeat_prices(
        "2024-12-30", "2025-01-05", "ES", pig_classes="R", tidy=True
    )
    assert len(pigs) == 1
