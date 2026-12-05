"""
Client and helpers for the European Commission's Agri-food Data Portal API.

DG AGRI's Agri-food Data Portal (``https://agridata.ec.europa.eu``) publishes
the EU market data the Commission collects from the member states: weekly and
monthly prices by product, member state and market stage for cereals, rice,
oilseeds and protein crops, beef, pigmeat, poultry, eggs, sheep and goat
meat, dairy, fruit and vegetables, olive oil, wine, sugar and fertilisers;
production volumes; and weekly extra-EU trade from customs (TAXUD) data. A
keyless REST API at ``https://api.tech.ec.europa.eu/agrifood/api`` serves it
as JSON, one service per sector (``cereal/prices``, ``beef/prices``, ...).

The API has habits this module smooths over:

  * Every service names its filters its own way (``productCodes``,
    ``products``, ``pigClasses``, ``weekNumbers``, ...) and counts weeks and
    months in its own calendar (marketing years start in July for cereals,
    in September for rice, in August for wine). :data:`DATASETS` records
    each service's filters, which take one snake_case spelling here.
  * Dates are ``dd/mm/yyyy`` text, prices are text with a euro sign and a
    decimal point (``"€673.74"``) or a decimal comma (``"€266,86"``), or a
    plain number; some prices are ``null``. They become datetimes and floats.
  * ``beginDate``/``endDate`` return only the rows whose whole period lies
    inside the range, so a week that straddles a chunk boundary would be
    lost; long ranges are fetched in calendar-year chunks that overlap by a
    month and keep each row once.
  * A query that matches nothing is an HTTP 404 whose body says "No results
    found for the selected parameter(s)": that is an empty result here. A
    malformed parameter (an ISO date, a marketing year without its slash) is
    an HTTP 500 whose ``technicalErrorMessage`` says what was wrong; it is
    reported, not retried.

:class:`AgrifoodClient` lists the datasets (:meth:`~AgrifoodClient.datasets`),
member states and code lists (:meth:`~AgrifoodClient.codes`), fetches prices
(:meth:`~AgrifoodClient.prices` and one shortcut per sector, such as
:meth:`~AgrifoodClient.cereal_prices`), production
(:meth:`~AgrifoodClient.production`) and weekly trade
(:meth:`~AgrifoodClient.trade`) into typed pandas frames with an opt-in tidy
shape and polars output, reads any other service
(:meth:`~AgrifoodClient.query`), writes CSV/Excel/Parquet/JSON, keeps a tidy
CSV current (:meth:`~AgrifoodClient.update_csv`) and caches raw answers on
disk.

The module also defines a small :class:`_Cli` facade that `python-fire
<https://github.com/google/python-fire>`_ turns into a command-line interface.

Data source (no API key needed):
    https://agridata.ec.europa.eu/

Example:
    >>> from pyagrifood import AgrifoodClient
    >>> client = AgrifoodClient()
    >>> client.cereal_prices("2024", "2025", member_states="FR", tidy=True)
    >>> client.prices("pigmeat", "2024-06", member_states=["ES", "DE"], pig_classes="E")
    >>> client.production("cereals", "2020", "2024", crops="Barley")

Command line:
    eu-agrifood-api datasets
    eu-agrifood-api prices cereals --start 2024 --member-states FR --product-codes BLTPAN --tidy
    eu-agrifood-api update-csv pigs.csv pigmeat --member-states ES --start 2015
"""

from __future__ import annotations

import math  # Spots NaN filter values.
import re  # Price strings, month names and endpoint paths.
from collections.abc import Iterable  # Tells one filter value from several.
from dataclasses import dataclass  # Builds the immutable registry types.
from pathlib import Path  # Cross-platform paths for the cache and outputs.
from typing import TYPE_CHECKING, Any, Literal, overload
from urllib.parse import parse_qsl  # Reads the CLI's query parameters.

import pandas as pd  # The tabular data type returned throughout.
import requests  # HTTP client for the Agri-food API.

# Shared plumbing of the wrappers (logging, cache, retries, frames, CLI).
from wrapkit.cache import DEFAULT_CACHE_DIR, DiskCache, resolve_cache_dir
from wrapkit.cli import as_text, resolve_out, run, set_parse_fns
from wrapkit.frames import as_polars as _to_polars
from wrapkit.frames import period_end, period_start, snake, tidy_frame
from wrapkit.http import (
    RateLimit,
    RateLimitError,
    RetryPolicy,
    Throttle,
    get_with_retries,
    user_agent,
)
from wrapkit.incremental import read_existing, select_new, upsert
from wrapkit.io import write_frame
from wrapkit.log import configure_logging, loggable, package_logger

if TYPE_CHECKING:
    # Imported only for type checking; these names are used purely in annotations.
    import datetime as dt
    from collections.abc import Mapping, Sequence
    from typing import TypeAlias

    import polars as pl
    from wrapkit.cache import CacheDir
    from wrapkit.io import FrameFormat

    #: A filter value: one code or several.
    Values: TypeAlias = str | int | Iterable[str | int] | None

    #: A period bound: a label (``2024``, ``2024-Q2``, ``2024-06``, a day) or a date.
    Bound: TypeAlias = str | int | dt.date | None

# Only the public surface is exported; helpers and the CLI facade stay private.
__all__ = [
    "BASE_URL",
    "DATASETS",
    "DEFAULT_CACHE_DIR",
    "MEMBER_STATES",
    "RATE_LIMIT",
    "AgrifoodClient",
    "CodeList",
    "Dataset",
    "Measure",
    "RateLimitError",
    "main",
]

# Package name, also the cache directory under ``~/.cache``.
_PACKAGE = "pyagrifood"

# Distribution name, for the polars install hint.
_DIST = "eu-agrifood-api"

#: Root of the Agri-food Data Portal API (the ``api.tech.ec.europa.eu`` domain;
#: the older ``ec.europa.eu/agrifood/api`` addresses redirect there).
BASE_URL = "https://api.tech.ec.europa.eu/agrifood/api"

# Browser-like User-Agent naming this project.
_USER_AGENT = user_agent(
    "eu-agrifood-api", "0.1", "https://github.com/hmorao95/eu-agrifood-api"
)

#: The portal's request limit. Its API guide says only "We have in place a rate
#: limiting policy to protect the application", with no number, so the client
#: keeps to one request per second. Every client in a process shares this
#: budget.
RATE_LIMIT = RateLimit(
    requests_per_second=1.0,
    source=(
        "no published limit; client default. The portal has a rate limiting "
        "policy without a number: https://agridata.ec.europa.eu/extensions/"
        "API_Documentation/GeneralInfo.html (read 2026-12-05)"
    ),
)

# Throttle key: the API host, so every client in a process shares one budget.
_RATE_KEY = "api.tech.ec.europa.eu"

# Statuses worth another try. A 500 is left out on purpose: the API answers a
# malformed parameter with a 500, and repeating it cannot help.
_RETRY_STATUSES = frozenset({429, 502, 503, 504})

# The API's date format, both in parameters and in answers.
_API_DATE = "%d/%m/%Y"

# Days by which a chunk's request runs past the chunk, so rows that straddle
# the boundary (a week from 30 December to 5 January) are still returned.
_CHUNK_OVERLAP = pd.Timedelta(days=31)

# The "nothing matched" 404 body says this.
_NO_DATA = re.compile(r"no (?:results found|data available)", re.IGNORECASE)

# A service path below the base URL: ``cereal/prices``, ``taxud/weeklyData/sectors``.
_ENDPOINT = re.compile(r"^[A-Za-z0-9]+(?:/[A-Za-z0-9]+)*$")

# The package logger. As a library it only emits records; the NullHandler keeps
# them silent until an application (or the CLI) attaches a handler.
_log = package_logger(_PACKAGE)

# Marks the handlers the CLI installs, so reconfiguring replaces them.
_CLI_HANDLER_FLAG = "_pyagrifood_cli_handler"

#: Member-state codes as the API spells them (Greece is ``EL``), plus the EU
#: aggregates some services publish.
MEMBER_STATES: dict[str, str] = {
    "AT": "Austria",
    "BE": "Belgium",
    "BG": "Bulgaria",
    "CY": "Cyprus",
    "CZ": "Czechia",
    "DE": "Germany",
    "DK": "Denmark",
    "EE": "Estonia",
    "EL": "Greece",
    "ES": "Spain",
    "FI": "Finland",
    "FR": "France",
    "HR": "Croatia",
    "HU": "Hungary",
    "IE": "Ireland",
    "IT": "Italy",
    "LT": "Lithuania",
    "LU": "Luxembourg",
    "LV": "Latvia",
    "MT": "Malta",
    "NL": "Netherlands",
    "PL": "Poland",
    "PT": "Portugal",
    "RO": "Romania",
    "SE": "Sweden",
    "SI": "Slovenia",
    "SK": "Slovakia",
    "EU": "European Union",
    "EU+UK": "European Union + UK",
}

# ISO spellings the API does not use, mapped to its codes.
_MEMBER_STATE_ALIASES = {"GR": "EL"}

# Month names (and abbreviations) by their first three letters.
_MONTHS = {
    name: number
    for number, name in enumerate(
        (
            "jan",
            "feb",
            "mar",
            "apr",
            "may",
            "jun",
            "jul",
            "aug",
            "sep",
            "oct",
            "nov",
            "dec",
        ),
        start=1,
    )
}


# --------------------------------------------------------------------------- #
# The dataset registry
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Measure:
    """
    One value column of a dataset and where its unit comes from.

    Attributes:
        column (str): The snake_case value column (``price``, ``tonnes``).
        unit (str | None): A fixed unit, when the answer carries none.
        unit_column (str | None): The column holding each row's unit.
    """

    column: str
    unit: str | None = None
    unit_column: str | None = None


@dataclass(frozen=True)
class CodeList:
    """
    A service that lists the values a filter accepts.

    Attributes:
        endpoint (str): The service below :data:`BASE_URL`.
        column (str): Column name used when the service answers plain strings.
    """

    endpoint: str
    column: str


@dataclass(frozen=True)
class Dataset:
    """
    Describe one price or production series of the portal.

    Attributes:
        key (str): Short name used throughout the package (``cereals``).
        kind (str): ``prices`` or ``production``.
        sector (str): The portal's sector (``cereals``, ``beef``, ...).
        endpoint (str): The service below :data:`BASE_URL`.
        title (str): Human-readable description.
        frequency (str): ``weekly``, ``monthly`` or ``annual``.
        filters (tuple[tuple[str, str], ...]): Python filter name and API
            parameter, in the order they are sent.
        dims (tuple[str, ...]): The dimension columns of the tidy shape; with
            ``date``, the upsert key of :meth:`AgrifoodClient.update_csv`.
        measures (tuple[Measure, ...]): The value columns.
        codes (tuple[tuple[str, CodeList], ...]): Filter name and its code list.
        period (str): How ``start``/``end`` reach the API: ``dates``
            (``beginDate``/``endDate``), ``years`` (the ``years`` filter) or
            ``none`` (filtered after download).
        dates (str): Where a row's ``date`` comes from: ``begin_date``,
            ``year_month`` (``year`` and ``month``) or ``ym`` (``2024/09``).
        member_states (bool): Whether the service takes ``memberStateCodes``.
    """

    key: str
    kind: str
    sector: str
    endpoint: str
    title: str
    frequency: str
    filters: tuple[tuple[str, str], ...]
    dims: tuple[str, ...]
    measures: tuple[Measure, ...]
    codes: tuple[tuple[str, CodeList], ...] = ()
    period: str = "dates"
    dates: str = "begin_date"
    member_states: bool = True

    @property
    def params(self) -> dict[str, str]:
        """
        Map each Python filter name to its API parameter.

        Returns:
            dict[str, str]: ``{"product_codes": "productCodes", ...}``.
        """
        return dict(self.filters)

    @property
    def code_lists(self) -> dict[str, CodeList]:
        """
        Map each filter that has a code list to it.

        Returns:
            dict[str, CodeList]: ``{"product_codes": CodeList(...), ...}``.
        """
        return dict(self.codes)


def _camel(name: str) -> str:
    """
    Turn a snake_case filter name into the API's camelCase spelling.

    Args:
        name (str): Such as ``product_codes``.

    Returns:
        str: Such as ``productCodes``.
    """
    head, *rest = name.split("_")
    return head + "".join(part.title() for part in rest)


def _filters(*names: str, **renamed: str) -> tuple[tuple[str, str], ...]:
    """
    Build a filter table, camelCasing names unless the API spells them apart.

    Args:
        *names (str): Filter names whose API name is their camelCase form.
        **renamed (str): Filter names whose API name differs.

    Returns:
        tuple[tuple[str, str], ...]: ``(python name, API parameter)`` pairs.
    """
    return tuple((n, _camel(n)) for n in names) + tuple(renamed.items())


def _codes(**lists: tuple[str, str]) -> tuple[tuple[str, CodeList], ...]:
    """
    Build a code-list table.

    Args:
        **lists (tuple[str, str]): Filter name to ``(endpoint, column)``.

    Returns:
        tuple[tuple[str, CodeList], ...]: ``(filter, CodeList)`` pairs.
    """
    return tuple((k, CodeList(*v)) for k, v in lists.items())


# Dimensions every member-state series starts with.
_MS = ("member_state_code", "member_state_name")

# The single value of every price series.
_PRICE = (Measure("price", unit_column="unit"),)

# Slaughterings: thousand tonnes (carcass weight), thousand heads, kg per head.
_MEAT = (
    Measure("tonnes", "1000 t"),
    Measure("heads", "1000 head"),
    Measure("kg_per_head", "kg/head"),
)

# Crop production: thousand tonnes, thousand hectares, tonnes per hectare.
_CROP = (
    Measure("gross_production", "1000 t"),
    Measure("area", "1000 ha"),
    Measure("yield", "t/ha"),
)

# Period filters, by calendar.
_YMW = ("years", "months", "weeks")
_MMW = ("marketing_years", "months", "weeks")

_DATASET_LIST = (
    # ---------------------------------------------------------------- prices
    Dataset(
        "cereals",
        "prices",
        "cereals",
        "cereal/prices",
        "Cereal prices by product, market and stage (EUR/t)",
        "weekly",
        _filters(*_MMW, "product_codes", "stage_codes", "market_codes"),
        (*_MS, "product_name", "stage_name", "market_name"),
        _PRICE,
        _codes(
            product_codes=("cereal/products", "product"),
            stage_codes=("cereal/stages", "stage"),
            market_codes=("cereal/markets", "market"),
        ),
    ),
    Dataset(
        "rice",
        "prices",
        "rice",
        "rice/prices",
        "Rice prices by stage, type and variety (EUR/t)",
        "weekly",
        _filters("marketing_years", "weeks", "stages", "types", "varieties"),
        (*_MS, "stage", "type", "variety"),
        _PRICE,
        _codes(
            stages=("rice/stages", "stage"),
            types=("rice/types", "type"),
            varieties=("rice/varieties", "variety"),
        ),
    ),
    Dataset(
        "oilseeds",
        "prices",
        "oilseeds",
        "oilseeds/prices",
        "Oilseed, meal and vegetable oil prices by market and stage (EUR/t)",
        "weekly",
        _filters(
            "marketing_years",
            "weeks",
            "products",
            "product_types",
            "markets",
            "market_stages",
        ),
        (*_MS, "product", "product_type", "market_stage", "market"),
        _PRICE,
        _codes(
            products=("oilseeds/products", "product"),
            product_types=("oilseeds/productTypes", "product_type"),
            markets=("oilseeds/markets", "market"),
            market_stages=("oilseeds/marketStages", "market_stage"),
        ),
    ),
    Dataset(
        "protein_crops",
        "prices",
        "oilseeds",
        "oilseeds/crops/prices",
        "Protein crop and fodder prices by market stage (EUR/t)",
        "monthly",
        _filters(
            "marketing_years", "months", "products", "product_types", "market_stages"
        ),
        (*_MS, "product", "product_type", "market_stage"),
        (Measure("price", "EUR/t"),),
        _codes(
            products=("oilseeds/crops/products", "product"),
            product_types=("oilseeds/crops/productTypes", "product_type"),
            market_stages=("oilseeds/crops/marketStages", "market_stage"),
        ),
    ),
    Dataset(
        "beef",
        "prices",
        "beef",
        "beef/prices",
        "Beef carcass prices by category and grade (EUR/100 kg)",
        "weekly",
        _filters(*_YMW, "categories", "product_codes"),
        (*_MS, "category", "product_code"),
        _PRICE,
        _codes(
            categories=("beef/categories", "category"),
            product_codes=("beef/productCodes", "product_code"),
        ),
    ),
    Dataset(
        "beef_live",
        "prices",
        "beef",
        "liveAnimal/prices",
        "Live cattle prices by category",
        "weekly",
        _filters(*_YMW, "categories"),
        (*_MS, "category"),
        _PRICE,
        _codes(categories=("liveAnimal/categories", "category")),
    ),
    Dataset(
        "beef_cuts",
        "prices",
        "beef",
        "beef/cuts/prices",
        "Beef cut prices by category and price type",
        "weekly",
        _filters(*_YMW, "categories", "price_types"),
        (*_MS, "category", "price_type"),
        _PRICE,
        _codes(
            categories=("beef/cuts/prices/categories", "category"),
            price_types=("beef/cuts/prices/priceTypes", "price_type"),
        ),
    ),
    Dataset(
        "beef_cuts_monthly",
        "prices",
        "beef",
        "beef/cuts/prices/month",
        "Beef cut prices by category and price type, monthly",
        "monthly",
        _filters("years", "months", "categories", "price_types"),
        (*_MS, "category", "price_type"),
        _PRICE,
        _codes(
            categories=("beef/cuts/prices/month/categories", "category"),
            price_types=("beef/cuts/prices/month/priceTypes", "price_type"),
        ),
    ),
    Dataset(
        "pigmeat",
        "prices",
        "pigmeat",
        "pigmeat/prices",
        "Pig carcass (S, E, R) and piglet prices",
        "weekly",
        _filters(*_MMW, "pig_classes"),
        (*_MS, "pig_class"),
        _PRICE,
    ),
    Dataset(
        "pigmeat_cuts",
        "prices",
        "pigmeat",
        "pigmeat/cuts/prices",
        "Pigmeat cut prices by category and price type",
        "weekly",
        _filters(*_MMW, "categories", "price_types"),
        (*_MS, "category", "price_type"),
        _PRICE,
        _codes(
            categories=("pigmeat/cuts/categories", "category"),
            price_types=("pigmeat/cuts/priceTypes", "price_type"),
        ),
    ),
    Dataset(
        "pigmeat_cuts_monthly",
        "prices",
        "pigmeat",
        "pigmeat/cuts/prices/month",
        "Pigmeat cut prices by category and price type, monthly",
        "monthly",
        _filters("marketing_years", "months", "categories", "price_types"),
        (*_MS, "category", "price_type"),
        _PRICE,
        _codes(
            categories=("pigmeat/cuts/prices/month/categories", "category"),
            price_types=("pigmeat/cuts/prices/month/priceTypes", "price_type"),
        ),
    ),
    Dataset(
        "poultry",
        "prices",
        "poultry",
        "poultry/prices",
        "Poultry prices (broilers, breast, legs) by price type",
        "weekly",
        _filters(*_YMW, "products", "price_types"),
        (*_MS, "product_name", "price_type"),
        _PRICE,
        _codes(price_types=("poultry/priceTypes", "price_type")),
    ),
    Dataset(
        "poultry_monthly",
        "prices",
        "poultry",
        "poultry/prices/month",
        "Poultry prices by price type, monthly",
        "monthly",
        _filters("years", "months", "products", "price_types"),
        (*_MS, "product_name", "price_type"),
        _PRICE,
        _codes(price_types=("poultry/prices/month/priceTypes", "price_type")),
    ),
    Dataset(
        "eggs",
        "prices",
        "eggs",
        "poultry/egg/prices",
        "Egg prices by farming method (EUR/100 kg)",
        "weekly",
        _filters("marketing_years", "months", "farming_methods", weeks="weekNumbers"),
        (*_MS, "farming_method"),
        _PRICE,
        _codes(farming_methods=("poultry/egg/farmingMethods", "farming_method")),
    ),
    Dataset(
        "sheep_goat",
        "prices",
        "sheep_goat",
        "sheepAndGoat/prices",
        "Heavy and light lamb carcass prices (EUR/100 kg)",
        "weekly",
        _filters(*_MMW, "product_codes", "market_codes"),
        (*_MS, "category", "market_name"),
        _PRICE,
        _codes(
            product_codes=("sheepAndGoat/categories", "product_code"),
            market_codes=("sheepAndGoat/markets", "market_code"),
        ),
    ),
    Dataset(
        "dairy",
        "prices",
        "dairy",
        "dairy/prices",
        "Dairy product prices: butter, SMP, WMP, cheeses, whey (EUR/100 kg)",
        "weekly",
        _filters("years", "weeks", "products"),
        (*_MS, "product"),
        _PRICE,
        _codes(products=("dairy/products", "product")),
    ),
    Dataset(
        "raw_milk",
        "prices",
        "dairy",
        "rawMilk/prices",
        "Raw milk prices paid to producers (EUR/100 kg)",
        "monthly",
        _filters("years", "months", "products"),
        (*_MS, "product"),
        _PRICE,
        _codes(products=("rawMilk/products", "product")),
    ),
    Dataset(
        "fruit_veg",
        "prices",
        "fruit_veg",
        "fruitAndVegetable/pricesSupplyChain",
        "Fruit and vegetable prices along the supply chain",
        "weekly",
        _filters("years", "products", "product_stages", "varieties"),
        (*_MS, "variety", "product_stage", "market"),
        _PRICE,
        _codes(
            products=("fruitAndVegetable/pricesSupplyChain/products", "product"),
            product_stages=(
                "fruitAndVegetable/pricesSupplyChain/productStages",
                "product_stage",
            ),
            varieties=("fruitAndVegetable/pricesSupplyChain/varieties", "variety"),
        ),
    ),
    Dataset(
        "olive_oil",
        "prices",
        "olive_oil",
        "oliveOil/prices",
        "Olive oil prices by category and market (EUR/100 kg)",
        "weekly",
        _filters("marketing_years", "weeks", "products", "markets"),
        (*_MS, "product", "market"),
        _PRICE,
        _codes(
            products=("oliveOil/products", "product"),
            markets=("oliveOil/markets", "market"),
        ),
    ),
    Dataset(
        "wine",
        "prices",
        "wine",
        "wine/prices",
        "Wine prices by description (EUR/hl)",
        "weekly",
        _filters(*_YMW, "descriptions"),
        (*_MS, "description"),
        _PRICE,
        _codes(descriptions=("wine/descriptions", "description")),
    ),
    Dataset(
        "sugar",
        "prices",
        "sugar",
        "sugar/prices",
        "White sugar prices by region and contract type (EUR/t)",
        "monthly",
        _filters("marketing_years", "months", "regions", "contract_types"),
        ("sugar_region", "contract_type"),
        _PRICE,
        _codes(regions=("sugar/regions", "region")),
        period="none",
        dates="ym",
        member_states=False,
    ),
    Dataset(
        "fertiliser",
        "prices",
        "fertiliser",
        "fertiliser/prices",
        "EU average fertiliser prices: N, P, K (EUR/t)",
        "monthly",
        _filters("years", "quarters", "months", "products"),
        ("member_state_name", "product"),
        _PRICE,
        _codes(products=("fertiliser/prices/products", "product")),
        period="years",
        dates="year_month",
        member_states=False,
    ),
    # ------------------------------------------------------------ production
    Dataset(
        "cereals_production",
        "production",
        "cereals",
        "cereal/production",
        "Cereal gross production, area and yield",
        "annual",
        _filters("years", "crops"),
        (*_MS, "crop", "measure"),
        _CROP,
        _codes(crops=("cereal/production/crops", "crop")),
        period="years",
        dates="year_month",
    ),
    Dataset(
        "oilseeds_production",
        "production",
        "oilseeds",
        "oilseeds/production",
        "Oilseed and protein crop gross production, area and yield",
        "annual",
        _filters("years", "crops", crop_type="type"),
        (*_MS, "crop", "measure"),
        _CROP,
        _codes(crops=("oilseeds/production/crops", "crop")),
        period="years",
        dates="year_month",
    ),
    Dataset(
        "beef_production",
        "production",
        "beef",
        "beef/production",
        "Bovine slaughterings by category",
        "monthly",
        _filters("years", "months", "categories"),
        (*_MS, "category", "measure"),
        _MEAT,
        _codes(categories=("beef/production/categories", "category")),
        period="years",
        dates="year_month",
    ),
    Dataset(
        "pigmeat_production",
        "production",
        "pigmeat",
        "pigmeat/production",
        "Pig slaughterings",
        "monthly",
        _filters("years", "months"),
        (*_MS, "measure"),
        _MEAT,
        period="years",
        dates="year_month",
    ),
    Dataset(
        "poultry_production",
        "production",
        "poultry",
        "poultry/production",
        "Poultry slaughterings by animal",
        "monthly",
        _filters("years", "months", "animals"),
        (*_MS, "animal", "measure"),
        _MEAT,
        _codes(animals=("poultry/production/animals", "animal")),
        period="years",
        dates="year_month",
    ),
    Dataset(
        "sheep_goat_production",
        "production",
        "sheep_goat",
        "sheepAndGoat/production",
        "Sheep and goat slaughterings by meat and item",
        "monthly",
        _filters("years", "months", "meats", "items"),
        (*_MS, "meat", "item", "measure"),
        _MEAT,
        _codes(
            meats=("sheepAndGoat/production/meats", "meat"),
            items=("sheepAndGoat/production/items", "item"),
        ),
        period="years",
        dates="year_month",
    ),
    Dataset(
        "dairy_production",
        "production",
        "dairy",
        "dairy/production",
        "Dairy production volumes with fat and protein content",
        "monthly",
        _filters("years", "months", "categories"),
        (*_MS, "category", "measure"),
        (
            Measure("production", unit_column="unit"),
            Measure("fat", unit_column="fat_unit"),
            Measure("protein", unit_column="protein_unit"),
        ),
        _codes(categories=("dairy/production/categories", "category")),
        period="years",
        dates="year_month",
    ),
)

#: The price and production series by key (``cereals``, ``beef``, ...,
#: ``cereals_production``, ...).
DATASETS: dict[str, Dataset] = {d.key: d for d in _DATASET_LIST}

# The weekly TAXUD trade services and their code lists.
_TRADE_FLOWS = ("export", "import")
_TRADE_FILTERS: dict[str, str] = dict(
    _filters(
        "products",
        "sectors",
        "import_categories",
        "marketing_years",
        "months",
        "weeks",
        partners="partnerCodes",
        cn8_codes="cn8ProductCodes",
        taric10_codes="taric10ProductCodes",
    )
)
# The trade answers' quantities, kept as floats.
_TRADE_VALUES = ("euro_value", "unit_value", "kg", "kg_equivalent", "coefficient")
_TRADE_CODES: dict[str, CodeList] = {
    "sectors": CodeList("taxud/weeklyData/sectors", "sector"),
    "import_categories": CodeList("taxud/weeklyData/importCategories", "category"),
    **{
        f"{flow}_{name}": CodeList(f"taxud/weeklyData/{flow}/{path}", column)
        for flow in _TRADE_FLOWS
        for name, path, column in (
            ("products", "products", "product"),
            ("cn8_codes", "cn8ProductCodes", "cn8_product_code"),
            ("taric10_codes", "taric10ProductCodes", "taric10_product_code"),
        )
    },
}


def _dataset(name: str, kind: str | None = None) -> Dataset:
    """
    Return a dataset by key.

    Matching ignores case, and hyphens count as underscores. For the
    production kind the ``_production`` suffix may be left out
    (``production("cereals")``).

    Args:
        name (str): The dataset key.
        kind (str | None): ``prices`` or ``production`` to accept only that
            kind, or ``None`` for any.

    Returns:
        Dataset: Its description.

    Raises:
        ValueError: If the key is unknown or of the other kind.
    """
    key = str(name).strip().lower().replace("-", "_")
    if kind == "production" and key in DATASETS and DATASETS[key].kind == "prices":
        key = f"{key}_production"
    spec = DATASETS.get(key)
    if spec is None or (kind is not None and spec.kind != kind):
        keys = [k for k, d in DATASETS.items() if kind is None or d.kind == kind]
        msg = f"Unknown {kind or 'dataset'} {name!r}: use one of {', '.join(keys)}."
        raise ValueError(msg)
    return spec


# --------------------------------------------------------------------------- #
# Small helpers
# --------------------------------------------------------------------------- #
def _missing(value: object) -> bool:
    """
    Tell whether a scalar is a missing value.

    Args:
        value (object): Any value.

    Returns:
        bool: ``True`` for ``None``, ``NaN``, ``NaT`` and ``pd.NA``.
    """
    if value is None or value is pd.NA or value is pd.NaT:
        return True
    return isinstance(value, float) and math.isnan(value)


def _as_list(values: Values) -> list[str]:
    """
    Normalise a filter value to a list of non-empty strings.

    A single string or number is one value; ``None`` gives an empty list and
    missing entries are skipped.

    Args:
        values (Values): One value, several, or none.

    Returns:
        list[str]: The values as trimmed strings.
    """
    if values is None:
        return []
    items: list[object] = [values] if isinstance(values, (str, int)) else list(values)
    texts = [str(v).strip() for v in items if not _missing(v)]
    return [t for t in texts if t]


def _filter(values: Values, name: str) -> list[str]:
    """
    Normalise a filter value, refusing one that is given but empty.

    ``None`` means no filter. A filter given with no value (``[]``, ``""``
    or only missing entries) would otherwise be dropped and the query would
    return every row.

    Args:
        values (Values): One value, several, or none.
        name (str): The filter's name, for the error message.

    Returns:
        list[str]: The values as trimmed strings (empty for ``None``).

    Raises:
        ValueError: If the filter is given but holds no value.
    """
    items = _as_list(values)
    if values is not None and not items:
        msg = (
            f"{name} was given but holds no value (it is empty or all missing); "
            "pass None for no filter."
        )
        raise ValueError(msg)
    return items


def _member_states(values: Values) -> list[str]:
    """
    Normalise member-state codes: upper case, ``GR`` as ``EL``.

    Args:
        values (Values): One code or several.

    Returns:
        list[str]: The codes as the API spells them (see :func:`_filter`
        for an empty filter).
    """
    codes = (v.upper() for v in _filter(values, "member_states"))
    return [_MEMBER_STATE_ALIASES.get(c, c) for c in codes]


def _to_number(value: object) -> float:
    """
    Parse a price as the API writes it.

    Accepts numbers and text such as ``"€673.74"``, ``"€266,86"``,
    ``"€,00"`` or ``"528.9824"``: currency signs and spaces are dropped, a
    single comma is a decimal comma, and with both separators the last one is
    the decimal mark.

    Args:
        value (object): A number, a price string, or a missing value.

    Returns:
        float: The number, or NaN when there is none.
    """
    if isinstance(value, bool) or _missing(value):
        return math.nan
    if isinstance(value, (int, float)):
        return float(value)
    text = re.sub(r"[^0-9,.\-]", "", str(value))
    if not re.search(r"\d", text):
        return math.nan
    if "," in text and "." in text:
        # The later separator is the decimal mark; the other groups thousands.
        decimal_comma = text.rfind(",") > text.rfind(".")
        text = (
            text.replace(".", "").replace(",", ".")
            if decimal_comma
            else text.replace(",", "")
        )
    elif text.count(",") == 1:
        text = text.replace(",", ".")
    elif text.count(",") > 1 or text.count(".") > 1:
        text = text.replace(",", "").replace(".", "")
    try:
        return float(text)
    except ValueError:
        return math.nan


def _month_number(value: object) -> int | None:
    """
    Read a month given as a number or an English (abbreviated) name.

    Args:
        value (object): ``5``, ``"5"``, ``"May"``, ``"January"`` or missing.

    Returns:
        int | None: The month number, or ``None`` when there is none.
    """
    if _missing(value):
        return None
    text = str(value).strip()
    if text.isdigit():
        number = int(text)
        return number if 1 <= number <= 12 else None  # ruff: ignore[magic-value-comparison] - months of a year
    return _MONTHS.get(text[:3].lower())


def _quarter_month(value: object) -> int | None:
    """
    Return the first month of a quarter label such as ``Q3``.

    Args:
        value (object): The quarter label, or missing.

    Returns:
        int | None: 1, 4, 7 or 10, or ``None``.
    """
    match = re.match(r"^\s*Q([1-4])\s*$", "" if _missing(value) else str(value))
    return 3 * int(match[1]) - 2 if match else None


def _blank(bound: Bound) -> bool:
    """
    Tell whether a period bound was left out.

    Args:
        bound (Bound): The bound.

    Returns:
        bool: ``True`` for ``None`` or blank text.
    """
    return bound is None or not str(bound).strip()


def _bounds(start: Bound, end: Bound) -> tuple[pd.Timestamp, pd.Timestamp] | None:
    """
    Turn ``start``/``end`` into inclusive first and last days.

    A period label covers its period: ``end="2024"`` is 31 December 2024 and
    ``end="2024-06"`` 30 June 2024. No ``end`` means today; no ``start``
    means no date bounds at all.

    Args:
        start (Bound): First period or day.
        end (Bound): Last period or day.

    Returns:
        tuple[pd.Timestamp, pd.Timestamp] | None: ``(first day, last day)``,
        or ``None`` when no ``start`` is given.

    Raises:
        ValueError: For ``end`` without ``start``, an unparsable bound or
            ``start`` after ``end``.
    """
    if _blank(start):
        if not _blank(end):
            msg = "Give a start with the end (or neither)."
            raise ValueError(msg)
        return None
    low = period_start(str(start)).normalize()
    if _blank(end):
        high = pd.Timestamp.today().normalize()
    else:
        label = str(end)
        stop = period_end(label)
        # A year, quarter or month ends just before the next one starts.
        high = (stop - pd.Timedelta(days=1)) if stop != period_start(label) else stop
        high = high.normalize()
    if low > high:
        msg = f"start ({low.date()}) is after end ({high.date()})."
        raise ValueError(msg)
    return low, high


def _year_chunks(
    low: pd.Timestamp, high: pd.Timestamp, years: int
) -> list[tuple[pd.Timestamp, pd.Timestamp]]:
    """
    Split an inclusive day range into chunks of whole calendar years.

    Args:
        low (pd.Timestamp): First day.
        high (pd.Timestamp): Last day.
        years (int): Calendar years per chunk.

    Returns:
        list[tuple[pd.Timestamp, pd.Timestamp]]: ``(first, last)`` days of
        each chunk, in order; together they cover the range exactly.
    """
    chunks: list[tuple[pd.Timestamp, pd.Timestamp]] = []
    first = low
    while first <= high:
        following = pd.Timestamp(year=first.year + years, month=1, day=1)
        last = min(following - pd.Timedelta(days=1), high)
        chunks.append((first, last))
        first = following
    return chunks


def _api_date(stamp: pd.Timestamp) -> str:
    """
    Format a day as the API expects it.

    Args:
        stamp (pd.Timestamp): The day.

    Returns:
        str: ``dd/mm/yyyy``.
    """
    return stamp.strftime(_API_DATE)


def _parse_dates(series: pd.Series[Any]) -> pd.Series[Any]:
    """
    Parse ``dd/mm/yyyy`` text into datetimes (NaT when unparsable).

    Args:
        series (pd.Series[Any]): The text column.

    Returns:
        pd.Series[Any]: A ``datetime64[ns]`` column.
    """
    return pd.to_datetime(series, format=_API_DATE, errors="coerce").astype(
        "datetime64[ns]"
    )


def _frame(rows: Sequence[Any], column: str = "value") -> pd.DataFrame:
    """
    Build a frame from an answer, with snake_case columns.

    Args:
        rows (Sequence[Any]): Records, or plain values (a code list).
        column (str): Column name for plain values.

    Returns:
        pd.DataFrame: The rows; text columns as ``string``.
    """
    if not rows:
        return pd.DataFrame()
    if not isinstance(rows[0], dict):
        frame = pd.DataFrame({column: list(rows)})
    else:
        frame = pd.DataFrame.from_records(list(rows))
        frame.columns = [snake(str(c)) for c in frame.columns]
    for col in frame.columns:
        if frame[col].dtype == object:
            frame[col] = frame[col].astype("string")
    return frame


def _integers(frame: pd.DataFrame, skip: Iterable[str]) -> pd.DataFrame:
    """
    Turn numeric columns holding only whole numbers into ``Int64``.

    Weeks, years and month numbers come back as ``int64``, or as ``float64``
    when some rows lack them; both become nullable integers.

    Args:
        frame (pd.DataFrame): The frame (changed in place).
        skip (Iterable[str]): Value columns to leave as floats.

    Returns:
        pd.DataFrame: The same frame.
    """
    keep = set(skip)
    for col in frame.columns:
        series = frame[col]
        if col in keep or not pd.api.types.is_numeric_dtype(series):
            continue
        if pd.api.types.is_bool_dtype(series):
            continue
        values = series.dropna()
        if values.empty or (values == values.round()).all():
            frame[col] = series.astype("Int64")
    return frame


def _row_dates(frame: pd.DataFrame, spec: Dataset) -> pd.Series[Any]:
    """
    Return each row's ``date``: the start of its period.

    Args:
        frame (pd.DataFrame): The typed rows.
        spec (Dataset): Their dataset.

    Returns:
        pd.Series[Any]: A ``datetime64[ns]`` column.
    """
    if spec.dates == "begin_date" and "begin_date" in frame.columns:
        return frame["begin_date"]
    if spec.dates == "ym" and "ym" in frame.columns:
        return pd.to_datetime(frame["ym"], format="%Y/%m", errors="coerce").astype(
            "datetime64[ns]"
        )
    years = frame["year"] if "year" in frame.columns else pd.Series(pd.NA, frame.index)
    months = [
        _month_number(m) for m in frame.get("month", pd.Series(pd.NA, frame.index))
    ]
    quarters = [
        _quarter_month(q) for q in frame.get("quarter", pd.Series(pd.NA, frame.index))
    ]
    stamps = [
        pd.Timestamp(year=int(y), month=m or q or 1, day=1)
        if not _missing(y)
        else pd.NaT
        for y, m, q in zip(years, months, quarters, strict=True)
    ]
    return pd.Series(stamps, index=frame.index, dtype="datetime64[ns]")


def _series_frame(rows: Sequence[Mapping[str, Any]], spec: Dataset) -> pd.DataFrame:
    """
    Type the rows of a price or production series.

    Dates become datetimes, prices and quantities floats, weeks and years
    nullable integers and text ``string``; a ``date`` column (the start of
    each row's period) comes first. Rows are sorted by ``date``, then the
    dimensions.

    Args:
        rows (Sequence[Mapping[str, Any]]): The records.
        spec (Dataset): Their dataset.

    Returns:
        pd.DataFrame: The typed frame.
    """
    values = [m.column for m in spec.measures]
    dims = [d for d in spec.dims if d != "measure"]
    if not rows:
        return pd.DataFrame(
            {
                "date": pd.Series(dtype="datetime64[ns]"),
                **{c: pd.Series(dtype="string") for c in dims},
                **{c: pd.Series(dtype="float64") for c in values},
            }
        )
    frame = _frame(rows)
    for col in ("begin_date", "end_date", "reference_period"):
        if col in frame.columns:
            frame[col] = _parse_dates(frame[col])
    for col in values:
        if col in frame.columns:
            frame[col] = frame[col].map(_to_number).astype("float64")
    frame = _integers(frame, values)
    frame.insert(0, "date", _row_dates(frame, spec))
    order = ["date", *(d for d in dims if d in frame.columns)]
    return frame.sort_values(order, kind="stable").reset_index(drop=True)


def _to_tidy(frame: pd.DataFrame, spec: Dataset) -> pd.DataFrame:
    """
    Reshape a series frame into the tidy long shape.

    Each measure becomes rows of ``value`` with its unit; production series
    name the measure in a ``measure`` column. Rows without a value are
    dropped, and so is the second copy of a week the API publishes twice
    (a week across New Year comes as week 53 and as week 1).

    Args:
        frame (pd.DataFrame): The typed frame.
        spec (Dataset): Its dataset.

    Returns:
        pd.DataFrame: ``date``, the dataset's dimensions, ``value``, ``unit``.
    """
    dims = [d for d in spec.dims if d != "measure"]
    parts: list[pd.DataFrame] = []
    for measure in spec.measures:
        if measure.column not in frame.columns:
            continue
        part = pd.DataFrame({"date": frame["date"]})
        for dim in dims:
            part[dim] = frame[dim] if dim in frame.columns else pd.NA
        if "measure" in spec.dims:
            part["measure"] = measure.column
        part["value"] = frame[measure.column]
        if measure.unit_column and measure.unit_column in frame.columns:
            part["unit"] = frame[measure.unit_column]
        else:
            part["unit"] = measure.unit
        parts.append(part)
    if not parts:
        return tidy_frame(pd.DataFrame(), spec.dims)
    long = pd.concat(parts, ignore_index=True)
    long = long[long["value"].notna()]
    long = long.drop_duplicates(subset=["date", *spec.dims], keep="first")
    return tidy_frame(long, spec.dims)


def _error_text(resp: requests.Response) -> str:
    """
    Extract a short message from an error answer.

    The API answers errors with JSON: ``message`` (generic) and
    ``technicalErrorMessage`` (what was wrong), or for an unknown service
    ``message`` and ``description``.

    Args:
        resp (requests.Response): The failed answer.

    Returns:
        str: The message.
    """
    try:
        body = resp.json()
    except ValueError:
        text = " ".join(re.sub(r"<[^>]+>", " ", resp.text or "").split())
        return text[:300] or resp.reason or "no details"
    if isinstance(body, dict):
        parts = [
            str(body[k]).rstrip(".")
            for k in ("message", "technicalErrorMessage", "description")
            if body.get(k)
        ]
        if parts:
            return ": ".join(dict.fromkeys(parts))[:300]
    return str(body)[:200]


def _is_no_data(status: int, body: object) -> bool:
    """
    Tell the "nothing matched" 404 from other errors.

    Args:
        status (int): The HTTP status.
        body (object): The decoded JSON body, if any.

    Returns:
        bool: ``True`` for the 404 that says no results were found.
    """
    if status != 404 or not isinstance(body, dict):  # ruff: ignore[magic-value-comparison] - HTTP Not Found
        return False
    text = f"{body.get('message', '')} {body.get('technicalErrorMessage', '')}"
    return bool(_NO_DATA.search(text))


def _endpoint(path: str) -> str:
    """
    Validate a service path and strip slashes and a leading ``api/``.

    Args:
        path (str): Such as ``"cereal/prices"`` or ``"/api/cereal/prices"``.

    Returns:
        str: The path below :data:`BASE_URL`.

    Raises:
        ValueError: If the path is not a plain service path.
    """
    name = str(path).strip().strip("/")
    name = name.removeprefix("api/")
    if not _ENDPOINT.match(name):
        msg = f"Endpoint must be a service path such as 'cereal/prices', got {path!r}."
        raise ValueError(msg)
    return name


# --------------------------------------------------------------------------- #
# Client
# --------------------------------------------------------------------------- #
class AgrifoodClient:  # ruff: ignore[too-many-public-methods] - one price shortcut per sector
    """
    Client for the European Commission's Agri-food Data Portal API.

    One instance lists the datasets, member states and code lists and pulls
    prices, production and weekly trade into typed DataFrames, fetching long
    date ranges in calendar-year chunks. Retries, a request throttle and an
    on-disk cache of raw answers are handled internally. No API key is
    needed.

    Args:
        cache_dir (str | Path | None): Directory for cached JSON answers.
            Defaults to :data:`DEFAULT_CACHE_DIR`, i.e. ``~/.cache/pyagrifood``
            (resolved when the client is built). ``None`` (or ``""``)
            disables on-disk caching.
        cache_ttl_hours (float): How long a cached answer stays fresh.
        timeout (float): Per-request timeout in seconds; the trade services
            can take half a minute.
        requests_per_second (float | None): Network requests per second
            (cache hits never wait). ``None`` or ``0`` means the limit,
            :data:`RATE_LIMIT` (one per second); a slower rate is allowed, a
            faster one raises :class:`RateLimitError`. The throttle cannot be
            turned off.
        max_retries (int): Retries after a 429/502/503/504 answer or a
            dropped connection, with exponential back-off.
        chunk_years (int): Calendar years per request for date ranges.
        session (requests.Session | None): Optional pre-configured session.
    """

    def __init__(
        self,
        cache_dir: CacheDir = DEFAULT_CACHE_DIR,
        cache_ttl_hours: float = 24.0,
        timeout: float = 120.0,
        requests_per_second: float | None = None,
        max_retries: int = 4,
        chunk_years: int = 1,
        session: requests.Session | None = None,
    ) -> None:
        """
        Initialise the client; performs no network access.

        Args:
            cache_dir (str | Path | None): Where to cache answers; omit it (or
                pass :data:`DEFAULT_CACHE_DIR`) for the default, ``None`` to
                disable disk caching.
            cache_ttl_hours (float): Freshness window for cached answers.
            timeout (float): Per-request timeout in seconds.
            requests_per_second (float | None): Network requests per second;
                ``None`` for :data:`RATE_LIMIT`. A faster rate raises
                :class:`RateLimitError` (from the throttle).
            max_retries (int): Retries for 429/502/503/504 answers and
                transport errors.
            chunk_years (int): Calendar years per request for date ranges.
            session (requests.Session | None): Optional pre-built HTTP session.

        Raises:
            ValueError: If ``chunk_years`` is below 1.
        """
        if chunk_years < 1:
            msg = f"chunk_years must be at least 1, got {chunk_years}."
            raise ValueError(msg)
        self.cache_dir = resolve_cache_dir(cache_dir, _PACKAGE)
        self._cache = DiskCache(self.cache_dir, cache_ttl_hours * 3600.0, logger=_log)
        self.timeout = timeout
        self.chunk_years = chunk_years
        self._policy = RetryPolicy(
            max_retries=max_retries, statuses=_RETRY_STATUSES, backoff=2.0
        )
        if session is None:
            session = requests.Session()
            session.headers["User-Agent"] = _USER_AGENT
        self.session = session
        self._throttle = Throttle(
            requests_per_second, _log, limit=RATE_LIMIT, key=_RATE_KEY
        )

    def __repr__(self) -> str:
        """
        Describe the client.

        Returns:
            str: ``AgrifoodClient(cache_dir=..., chunk_years=...)``.
        """
        return (
            f"AgrifoodClient(cache_dir={self.cache_dir!r}, "
            f"chunk_years={self.chunk_years})"
        )

    # ------------------------------------------------------------------ #
    # HTTP + cache
    # ------------------------------------------------------------------ #
    def _request(
        self, endpoint: str, params: Sequence[tuple[str, str]] = ()
    ) -> list[Any] | None:
        """
        Perform one GET below :data:`BASE_URL` and return the decoded JSON list.

        Serves a fresh cached answer when one exists; otherwise calls the API
        (retrying 429/502/503/504 answers and dropped connections), turns an
        HTTP error into a short message and caches the answer. The "No results
        found" 404 is not an error: it comes back (and is cached) as ``None``.

        Args:
            endpoint (str): Service below the base URL, e.g. ``"cereal/prices"``.
            params (Sequence[tuple[str, str]]): Query parameters.

        Returns:
            list[Any] | None: The decoded answer, or ``None`` when the query
            matched nothing.

        Raises:
            RuntimeError: If the API answers with an HTTP error or something
                other than a JSON list.
        """
        url = f"{BASE_URL}/{endpoint}"
        hit, cached = self._cache.get(url, params)
        if hit:
            return cached if isinstance(cached, list) else None
        _log.debug("GET %s %s", endpoint, loggable(params, ()))
        resp = get_with_retries(
            self.session,
            url,
            policy=self._policy,
            throttle=self._throttle,
            logger=_log,
            label=endpoint,
            params=list(params),
            timeout=self.timeout,
        )
        try:
            body = resp.json()
        except ValueError:
            body = None
        payload: list[Any] | None
        if _is_no_data(resp.status_code, body):
            payload = None
        elif resp.status_code >= 400:  # ruff: ignore[magic-value-comparison] - HTTP error statuses
            msg = (
                f"Agri-food API error (HTTP {resp.status_code}) for {endpoint}: "
                f"{_error_text(resp)}"
            )
            raise RuntimeError(msg)
        elif isinstance(body, list):
            payload = body
        else:
            msg = f"Unexpected answer for {endpoint}: {(resp.text or '')[:200]}"
            raise RuntimeError(msg)
        self._cache.put(url, params, payload)
        return payload

    def query(
        self, endpoint: str, params: Mapping[str, object] | None = None
    ) -> pd.DataFrame:
        """
        Read any service into a DataFrame.

        For the services without a dedicated method: ``organic/prices``,
        ``oliveOil/production`` (``granularity`` is required),
        ``rice/production``, ``sugar/production``, ``cmefIndicators/values``,
        ``indicators/pmef/values``, and every code list. Several values are
        separated by commas; dates are ``dd/mm/yyyy``. Columns come back in
        snake_case and values as the API sends them; a list of plain values
        becomes one ``value`` column.

        Args:
            endpoint (str): The service path, e.g. ``"organic/prices"``.
            params (Mapping[str, object] | None): Parameters such as
                ``{"years": 2024, "memberStateCodes": ["FR", "DE"]}``;
                ``None`` values are skipped.

        Returns:
            pd.DataFrame: The rows (empty when nothing matched).
        """
        name = _endpoint(endpoint)
        pairs = [
            (str(k), ",".join(_as_list(_values(v))))
            for k, v in (params or {}).items()
            if v is not None
        ]
        rows = self._request(name, [(k, v) for k, v in pairs if v]) or []
        _log.info("%s: fetched %d rows", name, len(rows))
        return _frame(rows)

    # ------------------------------------------------------------------ #
    # Reference data
    # ------------------------------------------------------------------ #
    @staticmethod
    def datasets(kind: str | None = None) -> pd.DataFrame:
        """
        List the price and production datasets with their filters.

        Args:
            kind (str | None): ``prices`` or ``production`` to list only that
                kind.

        Returns:
            pd.DataFrame: ``key``, ``kind``, ``sector``, ``endpoint``,
            ``title``, ``frequency``, ``filters`` and ``code_lists`` (both
            comma-separated); ``member_states`` says whether the dataset
            takes member-state codes.
        """
        rows = [
            {
                "key": d.key,
                "kind": d.kind,
                "sector": d.sector,
                "endpoint": d.endpoint,
                "title": d.title,
                "frequency": d.frequency,
                "member_states": d.member_states,
                "filters": ", ".join(d.params),
                "code_lists": ", ".join(d.code_lists),
            }
            for d in DATASETS.values()
            if kind is None or d.kind == kind
        ]
        return pd.DataFrame(rows).astype({"member_states": bool})

    @staticmethod
    def member_states() -> pd.DataFrame:
        """
        List the member-state codes the API uses.

        Returns:
            pd.DataFrame: ``code`` and ``name``; Greece is ``EL`` (``GR`` is
            accepted as a filter too) and ``EU``/``EU+UK`` are aggregates.
        """
        return pd.DataFrame(
            {"code": list(MEMBER_STATES), "name": list(MEMBER_STATES.values())}
        ).astype("string")

    def codes(self, dataset: str, name: str | None = None) -> pd.DataFrame:
        """
        List the values a dataset's filter accepts, from the portal's code lists.

        ``codes("cereals", "product_codes")`` lists the cereal products and
        their codes; ``codes("beef", "categories")`` the beef categories. Use
        ``dataset="trade"`` with ``sectors``, ``import_categories``,
        ``export_products``, ``import_products``, ``export_cn8_codes``, ...
        for the trade filters.

        Args:
            dataset (str): A key of :data:`DATASETS`, or ``trade``.
            name (str | None): The filter; may be left out when the dataset
                has a single code list.

        Returns:
            pd.DataFrame: The code list, snake_case columns.

        Raises:
            ValueError: For an unknown dataset or a filter without a code list.
        """
        if str(dataset).strip().lower() == "trade":
            lists, label = _TRADE_CODES, "trade"
        else:
            spec = _dataset(dataset)
            lists, label = spec.code_lists, spec.key
        if name is None and len(lists) == 1:
            name = next(iter(lists))
        chosen = lists.get(str(name).strip().lower().replace("-", "_"))
        if chosen is None:
            options = ", ".join(lists) or "none"
            msg = f"No code list {name!r} for {label}: use one of {options}."
            raise ValueError(msg)
        rows = self._request(chosen.endpoint) or []
        return _frame(rows, chosen.column)

    # ------------------------------------------------------------------ #
    # Series
    # ------------------------------------------------------------------ #
    @staticmethod
    def _params(
        spec: Dataset, member_states: Values, filters: Mapping[str, Values]
    ) -> list[tuple[str, str]]:
        """
        Translate member states and filters into API parameters.

        Args:
            spec (Dataset): The dataset.
            member_states (Values): Member-state codes.
            filters (Mapping[str, Values]): Filters by Python name.

        Returns:
            list[tuple[str, str]]: The parameters, several values joined by
            commas.

        Raises:
            ValueError: For a filter the dataset does not take, or one given
                but empty.
        """
        params: list[tuple[str, str]] = []
        codes = _member_states(member_states)
        if codes and not spec.member_states:
            msg = f"{spec.key} has no member-state filter."
            raise ValueError(msg)
        if codes:
            params.append(("memberStateCodes", ",".join(codes)))
        known = spec.params
        for name in filters:
            if name not in known:
                options = ", ".join(known) or "none"
                msg = f"Unknown filter {name!r} for {spec.key}: use one of {options}."
                raise ValueError(msg)
        for name, api in spec.filters:
            if values := _filter(filters.get(name), name):
                params.append((api, ",".join(values)))
        return params

    def _rows(
        self,
        spec: Dataset,
        params: list[tuple[str, str]],
        bounds: tuple[pd.Timestamp, pd.Timestamp] | None,
    ) -> list[dict[str, Any]]:
        """
        Fetch a dataset's rows, chunking a date range by calendar years.

        Each chunk asks for a month more than it covers, so a period that
        straddles the boundary is returned, and keeps only the rows that begin
        inside it, so no row is kept twice.

        Args:
            spec (Dataset): A dataset whose period is ``dates``.
            params (list[tuple[str, str]]): Filters.
            bounds (tuple[pd.Timestamp, pd.Timestamp] | None): First and last
                day, or ``None`` for no date range.

        Returns:
            list[dict[str, Any]]: The rows.
        """
        if bounds is None:
            return list(self._request(spec.endpoint, params) or [])
        low, high = bounds
        chunks = _year_chunks(low, high, self.chunk_years)
        rows: list[dict[str, Any]] = []
        for index, (first, last) in enumerate(chunks):
            final = index == len(chunks) - 1
            until = high if final else min(last + _CHUNK_OVERLAP, high)
            query = [
                *params,
                ("beginDate", _api_date(first)),
                ("endDate", _api_date(until)),
            ]
            page = list(self._request(spec.endpoint, query) or [])
            if not final:
                page = [r for r in page if not _begins_after(r, last)]
            _log.debug("%s: %d rows for %s to %s", spec.key, len(page), first, last)
            rows.extend(page)
        return rows

    def _series(
        self,
        spec: Dataset,
        start: Bound,
        end: Bound,
        member_states: Values,
        filters: Mapping[str, Values],
    ) -> pd.DataFrame:
        """
        Fetch a price or production series into a typed frame.

        Args:
            spec (Dataset): The dataset.
            start (Bound): First period or day.
            end (Bound): Last period or day.
            member_states (Values): Member-state codes.
            filters (Mapping[str, Values]): Filters by Python name.

        Returns:
            pd.DataFrame: The typed rows.
        """
        options = {k: v for k, v in filters.items() if v is not None}
        bounds = _bounds(start, end)
        if bounds is not None and spec.period == "years" and "years" not in options:
            options["years"] = list(range(bounds[0].year, bounds[1].year + 1))
        params = self._params(spec, member_states, options)
        rows = (
            self._rows(spec, params, bounds)
            if spec.period == "dates"
            else list(self._request(spec.endpoint, params) or [])
        )
        frame = _series_frame(rows, spec)
        if bounds is not None and spec.period != "dates":
            inside = frame["date"].between(bounds[0], bounds[1])
            frame = frame[inside].reset_index(drop=True)
        _log.info("%s: fetched %d rows", spec.key, len(frame))
        return frame

    @overload
    def prices(
        self,
        dataset: str,
        start: Bound = ...,
        end: Bound = ...,
        member_states: Values = ...,
        *,
        tidy: bool = ...,
        as_polars: Literal[False] = ...,
        **filters: Values,
    ) -> pd.DataFrame: ...

    @overload
    def prices(
        self,
        dataset: str,
        start: Bound = ...,
        end: Bound = ...,
        member_states: Values = ...,
        *,
        tidy: bool = ...,
        as_polars: Literal[True],
        **filters: Values,
    ) -> pl.DataFrame: ...

    def prices(
        self,
        dataset: str,
        start: Bound = None,
        end: Bound = None,
        member_states: Values = None,
        *,
        tidy: bool = False,
        as_polars: bool = False,
        **filters: Values,
    ) -> pd.DataFrame | pl.DataFrame:
        """
        Fetch a price series: any price dataset of :data:`DATASETS`.

        ``start`` and ``end`` bound the observation periods, both inclusive:
        a weekly price is returned when its whole week lies inside, so
        ``end="2024"`` stops at the last week that ends by 31 December. No
        ``end`` means today; with no ``start`` either, the whole history (or
        what the period filters select) is fetched. The filters are the
        dataset's (see :meth:`datasets`), several values as a list or a
        comma-separated string, e.g. ``product_codes=["BLTPAN", "MAI"]``;
        ``codes(dataset, filter)`` lists their values. ``weeks`` and
        ``months`` count in the dataset's own (marketing) year.

        The default frame has ``date`` (the start of the period), every field
        of the API in snake_case, ``begin_date``/``end_date`` as datetimes and
        ``price`` as a float (euros; the API's currency sign and decimal comma
        are removed). ``tidy=True`` returns ``date``, the dataset's
        dimensions, ``value`` and ``unit`` (as published), without the rows
        that have no price.

        Args:
            dataset (str): A price dataset (``cereals``, ``beef``,
                ``pigmeat``, ``dairy``, ``fruit_veg``, ...).
            start (Bound): First period or day (``2024``, ``2024-Q2``,
                ``2024-06``, ``2024-06-15`` or a date).
            end (Bound): Last period or day.
            member_states (Values): Member-state codes (``"FR"``, ``["ES",
                "PT"]``; ``EU`` for the EU average where published).
            tidy (bool): Return the tidy long shape.
            as_polars (bool): Return polars.
            **filters (Values): The dataset's filters, such as
                ``product_codes``, ``stage_codes``, ``pig_classes``,
                ``marketing_years`` (``"2024/2025"``) or ``weeks``.

        Returns:
            pd.DataFrame | pl.DataFrame: The prices.
        """
        spec = _dataset(dataset, "prices")
        frame = self._series(spec, start, end, member_states, filters)
        if tidy:
            frame = _to_tidy(frame, spec)
        return _to_polars(frame, _DIST) if as_polars else frame

    @overload
    def production(
        self,
        sector: str,
        start: Bound = ...,
        end: Bound = ...,
        member_states: Values = ...,
        *,
        tidy: bool = ...,
        as_polars: Literal[False] = ...,
        **filters: Values,
    ) -> pd.DataFrame: ...

    @overload
    def production(
        self,
        sector: str,
        start: Bound = ...,
        end: Bound = ...,
        member_states: Values = ...,
        *,
        tidy: bool = ...,
        as_polars: Literal[True],
        **filters: Values,
    ) -> pl.DataFrame: ...

    def production(
        self,
        sector: str,
        start: Bound = None,
        end: Bound = None,
        member_states: Values = None,
        *,
        tidy: bool = False,
        as_polars: bool = False,
        **filters: Values,
    ) -> pd.DataFrame | pl.DataFrame:
        """
        Fetch production volumes for a sector.

        ``cereals`` and ``oilseeds`` give annual gross production (1000 t),
        area (1000 ha) and yield (t/ha) by crop; ``beef``, ``pigmeat``,
        ``poultry`` and ``sheep_goat`` monthly slaughterings in 1000 t,
        1000 head and kg/head; ``dairy`` monthly volumes with fat and protein
        content, units as published. ``start`` and ``end`` choose the years
        sent and then cut the rows by ``date`` (the first day of the year or
        month). ``tidy=True`` returns one row per measure, named in a
        ``measure`` column.

        Args:
            sector (str): ``cereals``, ``oilseeds``, ``beef``, ``pigmeat``,
                ``poultry``, ``sheep_goat`` or ``dairy`` (the
                ``_production`` suffix is optional).
            start (Bound): First period.
            end (Bound): Last period.
            member_states (Values): Member-state codes.
            tidy (bool): Return the tidy long shape.
            as_polars (bool): Return polars.
            **filters (Values): The dataset's filters: ``crops``,
                ``categories``, ``animals``, ``meats``, ``items``,
                ``crop_type`` (``protein`` or ``oilseeds``), ``years``,
                ``months``.

        Returns:
            pd.DataFrame | pl.DataFrame: The production rows.
        """
        spec = _dataset(sector, "production")
        frame = self._series(spec, start, end, member_states, filters)
        if tidy:
            frame = _to_tidy(frame, spec)
        return _to_polars(frame, _DIST) if as_polars else frame

    @overload
    def trade(
        self,
        flow: str,
        member_states: Values = ...,
        *,
        as_polars: Literal[False] = ...,
        **filters: Values,
    ) -> pd.DataFrame: ...

    @overload
    def trade(
        self,
        flow: str,
        member_states: Values = ...,
        *,
        as_polars: Literal[True],
        **filters: Values,
    ) -> pl.DataFrame: ...

    def trade(
        self,
        flow: str,
        member_states: Values = None,
        *,
        as_polars: bool = False,
        **filters: Values,
    ) -> pd.DataFrame | pl.DataFrame:
        """
        Fetch weekly extra-EU trade from customs (TAXUD) data.

        One row per marketing year, week, member state, partner and CN8/TARIC
        code, with ``euro_value`` (EUR), ``kg``, ``kg_equivalent`` and
        ``unit_value``. The services are slow and have no date filter: narrow
        them by ``sectors``, ``marketing_years`` (``"2025/2026"``) and
        ``weeks``. ``codes("trade", ...)`` lists the sectors, products and
        codes.

        Args:
            flow (str): ``export`` or ``import``.
            member_states (Values): Reporting member states.
            as_polars (bool): Return polars.
            **filters (Values): ``partners`` (country codes), ``sectors``,
                ``products``, ``cn8_codes``, ``taric10_codes``,
                ``import_categories`` (imports only), ``marketing_years``,
                ``months``, ``weeks``.

        Returns:
            pd.DataFrame | pl.DataFrame: The trade rows.

        Raises:
            ValueError: For an unknown flow or filter, or one given but empty.
        """
        way = str(flow).strip().lower()
        if way not in _TRADE_FLOWS:
            msg = f"flow must be 'export' or 'import', got {flow!r}."
            raise ValueError(msg)
        params: list[tuple[str, str]] = []
        if codes := _member_states(member_states):
            params.append(("memberStateCodes", ",".join(codes)))
        for name, value in filters.items():
            if name not in _TRADE_FILTERS or (
                name == "import_categories" and way == "export"
            ):
                msg = f"Unknown filter {name!r} for {way} trade."
                raise ValueError(msg)
            if values := _filter(value, name):
                params.append((_TRADE_FILTERS[name], ",".join(values)))
        rows = self._request(f"taxud/weeklyData/{way}", params) or []
        frame = _integers(_frame(rows), _TRADE_VALUES)
        _log.info("%s trade: fetched %d rows", way, len(frame))
        return _to_polars(frame, _DIST) if as_polars else frame

    # ------------------------------------------------------------------ #
    # Price shortcuts, one per sector
    # ------------------------------------------------------------------ #
    def _shortcut(
        self,
        dataset: str,
        start: Bound,
        end: Bound,
        member_states: Values,
        filters: Mapping[str, Values],
        *,
        tidy: bool,
    ) -> pd.DataFrame:
        """
        Run :meth:`prices` for a shortcut, leaving out the filters not given.

        Args:
            dataset (str): The price dataset.
            start (Bound): First period or day.
            end (Bound): Last period or day.
            member_states (Values): Member-state codes.
            filters (Mapping[str, Values]): The shortcut's filters.
            tidy (bool): Return the tidy long shape.

        Returns:
            pd.DataFrame: The prices.
        """
        given = {k: v for k, v in filters.items() if v is not None}
        return self.prices(
            dataset, start, end, member_states, tidy=tidy, as_polars=False, **given
        )

    def cereal_prices(
        self,
        start: Bound = None,
        end: Bound = None,
        member_states: Values = None,
        product_codes: Values = None,
        stage_codes: Values = None,
        market_codes: Values = None,
        *,
        tidy: bool = False,
    ) -> pd.DataFrame:
        """
        Fetch weekly cereal prices (EUR/t) by product, market and stage.

        Filters take codes (``codes("cereals", "product_codes")``):
        ``BLTPAN`` breadmaking common wheat, ``ORGFOUR`` feed barley,
        ``MAI`` feed maize, ``DUR`` durum wheat; stages such as ``DEPPORT``
        or ``FOB``; markets such as ``ROU`` (Rouen). Rows name the product,
        stage and market. See :meth:`prices` for dates and shapes (and for
        polars and the period filters).

        Args:
            start (Bound): First period or day.
            end (Bound): Last period or day.
            member_states (Values): Member-state codes.
            product_codes (Values): Product codes.
            stage_codes (Values): Market-stage codes.
            market_codes (Values): Market codes.
            tidy (bool): Return the tidy long shape.

        Returns:
            pd.DataFrame: The prices.
        """
        filters = {
            "product_codes": product_codes,
            "stage_codes": stage_codes,
            "market_codes": market_codes,
        }
        return self._shortcut("cereals", start, end, member_states, filters, tidy=tidy)

    def rice_prices(
        self,
        start: Bound = None,
        end: Bound = None,
        member_states: Values = None,
        stages: Values = None,
        types: Values = None,
        varieties: Values = None,
        *,
        tidy: bool = False,
    ) -> pd.DataFrame:
        """
        Fetch weekly rice prices (EUR/t) by stage, type and variety.

        Args:
            start (Bound): First period or day.
            end (Bound): Last period or day.
            member_states (Values): Member-state codes.
            stages (Values): ``Paddy``, ``Milled non parboiled``, ...
            types (Values): Rice types such as ``Japonica``.
            varieties (Values): Varieties (``codes("rice", "varieties")``).
            tidy (bool): Return the tidy long shape.

        Returns:
            pd.DataFrame: The prices.
        """
        filters = {"stages": stages, "types": types, "varieties": varieties}
        return self._shortcut("rice", start, end, member_states, filters, tidy=tidy)

    def oilseed_prices(
        self,
        start: Bound = None,
        end: Bound = None,
        member_states: Values = None,
        products: Values = None,
        product_types: Values = None,
        markets: Values = None,
        market_stages: Values = None,
        *,
        tidy: bool = False,
    ) -> pd.DataFrame:
        """
        Fetch weekly oilseed, meal and oil prices (EUR/t).

        The ``unit`` says "national currency/ton", but the values are in
        euros, as everywhere on the portal.

        Args:
            start (Bound): First period or day.
            end (Bound): Last period or day.
            member_states (Values): Member-state codes.
            products (Values): ``Rapeseed``, ``Sunflower seed``,
                ``Crude sunflower oil``, ``Sunflower seed meal``, ...
            product_types (Values): Product types.
            markets (Values): Markets.
            market_stages (Values): Market stages (``DELPROC``, ...).
            tidy (bool): Return the tidy long shape.

        Returns:
            pd.DataFrame: The prices.
        """
        filters = {
            "products": products,
            "product_types": product_types,
            "markets": markets,
            "market_stages": market_stages,
        }
        return self._shortcut("oilseeds", start, end, member_states, filters, tidy=tidy)

    def beef_prices(
        self,
        start: Bound = None,
        end: Bound = None,
        member_states: Values = None,
        categories: Values = None,
        product_codes: Values = None,
        *,
        tidy: bool = False,
    ) -> pd.DataFrame:
        """
        Fetch weekly beef carcass prices (EUR/100 kg) by category and grade.

        Args:
            start (Bound): First period or day.
            end (Bound): Last period or day.
            member_states (Values): Member-state codes.
            categories (Values): ``Young bulls``, ``Cows``, ``Heifers``, ...
            product_codes (Values): SEUROP grades such as ``AR3``, ``DO3``.
            tidy (bool): Return the tidy long shape.

        Returns:
            pd.DataFrame: The prices.
        """
        filters = {"categories": categories, "product_codes": product_codes}
        return self._shortcut("beef", start, end, member_states, filters, tidy=tidy)

    def pigmeat_prices(
        self,
        start: Bound = None,
        end: Bound = None,
        member_states: Values = None,
        pig_classes: Values = None,
        *,
        tidy: bool = False,
    ) -> pd.DataFrame:
        """
        Fetch weekly pig carcass prices (EUR/100 kg) and piglet prices.

        Args:
            start (Bound): First period or day.
            end (Bound): Last period or day.
            member_states (Values): Member-state codes.
            pig_classes (Values): ``S``, ``E``, ``R``, ``SE`` or ``Piglet``
                (piglets per head, unit ``P``).
            tidy (bool): Return the tidy long shape.

        Returns:
            pd.DataFrame: The prices.
        """
        filters = {"pig_classes": pig_classes}
        return self._shortcut("pigmeat", start, end, member_states, filters, tidy=tidy)

    def poultry_prices(
        self,
        start: Bound = None,
        end: Bound = None,
        member_states: Values = None,
        products: Values = None,
        price_types: Values = None,
        *,
        tidy: bool = False,
    ) -> pd.DataFrame:
        """
        Fetch weekly poultry prices (EUR/100 kg).

        Without ``price_types`` the API returns selling prices only.

        Args:
            start (Bound): First period or day.
            end (Bound): Last period or day.
            member_states (Values): Member-state codes.
            products (Values): ``Broiler``, ``Breast``, ``Legs`` (rows name
                them ``Legs``, ``Breast Fillet``, ...).
            price_types (Values): ``Selling price``, ``Retail buying
                prices``, ``Non-retail buying prices`` or ``All``.
            tidy (bool): Return the tidy long shape.

        Returns:
            pd.DataFrame: The prices.
        """
        filters = {"products": products, "price_types": price_types}
        return self._shortcut("poultry", start, end, member_states, filters, tidy=tidy)

    def egg_prices(
        self,
        start: Bound = None,
        end: Bound = None,
        member_states: Values = None,
        farming_methods: Values = None,
        *,
        tidy: bool = False,
    ) -> pd.DataFrame:
        """
        Fetch weekly egg prices (EUR/100 kg) by farming method.

        Args:
            start (Bound): First period or day.
            end (Bound): Last period or day.
            member_states (Values): Member-state codes.
            farming_methods (Values): ``Cage``, ``Barn``, ``Free range``, ...
            tidy (bool): Return the tidy long shape.

        Returns:
            pd.DataFrame: The prices.
        """
        filters = {"farming_methods": farming_methods}
        return self._shortcut("eggs", start, end, member_states, filters, tidy=tidy)

    def sheep_goat_prices(
        self,
        start: Bound = None,
        end: Bound = None,
        member_states: Values = None,
        product_codes: Values = None,
        *,
        tidy: bool = False,
    ) -> pd.DataFrame:
        """
        Fetch weekly heavy and light lamb carcass prices (EUR/100 kg).

        Args:
            start (Bound): First period or day.
            end (Bound): Last period or day.
            member_states (Values): Member-state codes.
            product_codes (Values): ``EU_H`` (heavy lamb), ``EU_L`` (light).
            tidy (bool): Return the tidy long shape.

        Returns:
            pd.DataFrame: The prices.
        """
        filters = {"product_codes": product_codes}
        return self._shortcut(
            "sheep_goat", start, end, member_states, filters, tidy=tidy
        )

    def dairy_prices(
        self,
        start: Bound = None,
        end: Bound = None,
        member_states: Values = None,
        products: Values = None,
        *,
        tidy: bool = False,
    ) -> pd.DataFrame:
        """
        Fetch weekly dairy product prices (EUR/100 kg).

        Args:
            start (Bound): First period or day.
            end (Bound): Last period or day.
            member_states (Values): Member-state codes.
            products (Values): ``BUTTER``, ``SMP``, ``WMP``, ``CHEDDAR``,
                ``GOUDA``, ``EDAM``, ``EMMENTAL``, ``WHEYPOWDER``, ...
            tidy (bool): Return the tidy long shape.

        Returns:
            pd.DataFrame: The prices.
        """
        filters = {"products": products}
        return self._shortcut("dairy", start, end, member_states, filters, tidy=tidy)

    def raw_milk_prices(
        self,
        start: Bound = None,
        end: Bound = None,
        member_states: Values = None,
        products: Values = None,
        *,
        tidy: bool = False,
    ) -> pd.DataFrame:
        """
        Fetch monthly raw milk prices paid to producers (EUR/100 kg).

        Args:
            start (Bound): First period or day.
            end (Bound): Last period or day.
            member_states (Values): Member-state codes.
            products (Values): ``Raw milk``, ``Organic raw milk``.
            tidy (bool): Return the tidy long shape.

        Returns:
            pd.DataFrame: The prices.
        """
        filters = {"products": products}
        return self._shortcut("raw_milk", start, end, member_states, filters, tidy=tidy)

    def fruit_veg_prices(
        self,
        start: Bound = None,
        end: Bound = None,
        member_states: Values = None,
        products: Values = None,
        product_stages: Values = None,
        varieties: Values = None,
        *,
        tidy: bool = False,
    ) -> pd.DataFrame:
        """
        Fetch fruit and vegetable prices along the supply chain.

        Rows name the variety (which includes the product, as in
        ``Tomatoes - Cherry/Special``), the stage (``Farmgate price``,
        ``Ex-packaging station price``, ...) and the market.

        Args:
            start (Bound): First period or day.
            end (Bound): Last period or day.
            member_states (Values): Member-state codes.
            products (Values): ``tomatoes``, ``oranges``, ...
            product_stages (Values): Supply-chain stages.
            varieties (Values): Varieties.
            tidy (bool): Return the tidy long shape.

        Returns:
            pd.DataFrame: The prices.
        """
        filters = {
            "products": products,
            "product_stages": product_stages,
            "varieties": varieties,
        }
        return self._shortcut(
            "fruit_veg", start, end, member_states, filters, tidy=tidy
        )

    def olive_oil_prices(
        self,
        start: Bound = None,
        end: Bound = None,
        member_states: Values = None,
        products: Values = None,
        markets: Values = None,
        *,
        tidy: bool = False,
    ) -> pd.DataFrame:
        """
        Fetch weekly olive oil prices (EUR/100 kg) by category and market.

        Args:
            start (Bound): First period or day.
            end (Bound): Last period or day.
            member_states (Values): Member-state codes.
            products (Values): ``Extra virgin olive oil (up to 0.8%)``,
                ``Lampante olive oil (2%)``, ...
            markets (Values): Markets (``Average national price``,
                ``Alentejo Norte``, ...).
            tidy (bool): Return the tidy long shape.

        Returns:
            pd.DataFrame: The prices.
        """
        filters = {"products": products, "markets": markets}
        return self._shortcut(
            "olive_oil", start, end, member_states, filters, tidy=tidy
        )

    def wine_prices(
        self,
        start: Bound = None,
        end: Bound = None,
        member_states: Values = None,
        descriptions: Values = None,
        *,
        tidy: bool = False,
    ) -> pd.DataFrame:
        """
        Fetch weekly wine prices (EUR/hl) by description.

        Args:
            start (Bound): First period or day.
            end (Bound): Last period or day.
            member_states (Values): Member-state codes.
            descriptions (Values): Wine descriptions
                (``codes("wine", "descriptions")``).
            tidy (bool): Return the tidy long shape.

        Returns:
            pd.DataFrame: The prices.
        """
        filters = {"descriptions": descriptions}
        return self._shortcut("wine", start, end, member_states, filters, tidy=tidy)

    def sugar_prices(
        self,
        start: Bound = None,
        end: Bound = None,
        regions: Values = None,
        contract_types: Values = None,
        *,
        tidy: bool = False,
    ) -> pd.DataFrame:
        """
        Fetch monthly white sugar prices (EUR/t) by region and contract type.

        The service has no date filter: the whole history (or the chosen
        marketing years) is fetched and cut by ``date``, the calendar month.

        Args:
            start (Bound): First period.
            end (Bound): Last period.
            regions (Values): ``EU Average``, ``Region 1`` to ``Region 3``.
            contract_types (Values): ``monthly`` or ``short``.
            tidy (bool): Return the tidy long shape.

        Returns:
            pd.DataFrame: The prices.
        """
        filters = {"regions": regions, "contract_types": contract_types}
        return self._shortcut("sugar", start, end, None, filters, tidy=tidy)

    def fertiliser_prices(
        self,
        start: Bound = None,
        end: Bound = None,
        products: Values = None,
        *,
        tidy: bool = False,
    ) -> pd.DataFrame:
        """
        Fetch monthly EU average fertiliser prices (EUR/t).

        Args:
            start (Bound): First period.
            end (Bound): Last period.
            products (Values): ``N (Nitrogen)``, ``P (Phosphorus)``,
                ``K (Potash)``.
            tidy (bool): Return the tidy long shape.

        Returns:
            pd.DataFrame: The prices.
        """
        filters = {"products": products}
        return self._shortcut("fertiliser", start, end, None, filters, tidy=tidy)

    # ------------------------------------------------------------------ #
    # Export
    # ------------------------------------------------------------------ #
    def _fetch(self, dataset: str, kwargs: Mapping[str, Any]) -> pd.DataFrame:
        """
        Run :meth:`prices` or :meth:`production` for a pandas result.

        Args:
            dataset (str): A key of :data:`DATASETS`.
            kwargs (Mapping[str, Any]): Arguments of :meth:`prices` or
                :meth:`production` (``as_polars`` is ignored).

        Returns:
            pd.DataFrame: The rows.
        """
        spec = _dataset(dataset)
        options = {k: v for k, v in kwargs.items() if k != "as_polars"}
        if spec.kind == "prices":
            return self.prices(spec.key, **options, as_polars=False)
        return self.production(spec.key, **options, as_polars=False)

    def _write(
        self,
        path: str | Path,
        fmt: FrameFormat,
        dataset: str,
        kwargs: Mapping[str, Any],
    ) -> Path:
        """
        Fetch a dataset and write the result.

        Args:
            path (str | Path): Destination.
            fmt (FrameFormat): Output format.
            dataset (str): A key of :data:`DATASETS`.
            kwargs (Mapping[str, Any]): Arguments of the dataset's method.

        Returns:
            Path: The path written.
        """
        frame = self._fetch(dataset, kwargs)
        written = write_frame(frame, path, fmt)
        _log.info("Wrote %d rows to %s", len(frame), written)
        return written

    def to_csv(self, path: str | Path, dataset: str, **kwargs: Any) -> Path:
        """
        Fetch a dataset and write a CSV.

        Args:
            path (str | Path): Destination ``.csv`` path.
            dataset (str): A key of :data:`DATASETS`.
            **kwargs (Any): Arguments of :meth:`prices` or :meth:`production`.

        Returns:
            Path: The path written.
        """
        return self._write(path, "csv", dataset, kwargs)

    def to_excel(self, path: str | Path, dataset: str, **kwargs: Any) -> Path:
        """
        Fetch a dataset and write an Excel workbook (sheet ``data``).

        Args:
            path (str | Path): Destination ``.xlsx`` path.
            dataset (str): A key of :data:`DATASETS`.
            **kwargs (Any): Arguments of :meth:`prices` or :meth:`production`.

        Returns:
            Path: The path written.
        """
        return self._write(path, "excel", dataset, kwargs)

    def to_parquet(self, path: str | Path, dataset: str, **kwargs: Any) -> Path:
        """
        Fetch a dataset and write a Parquet file.

        Args:
            path (str | Path): Destination ``.parquet`` path.
            dataset (str): A key of :data:`DATASETS`.
            **kwargs (Any): Arguments of :meth:`prices` or :meth:`production`.

        Returns:
            Path: The path written.
        """
        return self._write(path, "parquet", dataset, kwargs)

    def to_json(self, path: str | Path, dataset: str, **kwargs: Any) -> Path:
        """
        Fetch a dataset and write JSON records (ISO dates).

        Args:
            path (str | Path): Destination ``.json`` path.
            dataset (str): A key of :data:`DATASETS`.
            **kwargs (Any): Arguments of :meth:`prices` or :meth:`production`.

        Returns:
            Path: The path written.
        """
        return self._write(path, "json", dataset, kwargs)

    # ------------------------------------------------------------------ #
    # Incremental update
    # ------------------------------------------------------------------ #
    def new_observations(
        self,
        existing: pd.DataFrame | str | Path,
        dataset: str,
        *,
        include_revisions: bool = True,
        **kwargs: Any,
    ) -> pd.DataFrame:
        """
        Fetch only the tidy rows missing from an already-extracted set.

        The file-free building block behind :meth:`update_csv`: it fetches the
        tidy shape and returns the rows whose key (``date`` plus the
        dataset's dimensions, see :data:`DATASETS`) is not in ``existing``,
        plus, with ``include_revisions``, rows whose value has since been
        revised (member states revise recent prices).

        Args:
            existing (pd.DataFrame | str | Path): The prior tidy extract, or a
                path to its CSV (a missing file counts as empty).
            dataset (str): A key of :data:`DATASETS`.
            include_revisions (bool): Also return revised rows.
            **kwargs (Any): Arguments of :meth:`prices` or :meth:`production`.

        Returns:
            pd.DataFrame: The new (and revised) rows.
        """
        spec = _dataset(dataset)
        keys = ["date", *spec.dims]
        fresh = self._fetch(spec.key, {**kwargs, "tidy": True})
        prior = read_existing(existing, fresh, ["value"])
        new = select_new(
            fresh, prior, keys, ["value", "unit"], include_revisions=include_revisions
        )
        _log.info(
            "%s: %d new/revised rows versus the existing extract", spec.key, len(new)
        )
        return new

    def update_csv(
        self,
        path: str | Path,
        dataset: str,
        lookback_days: int = 90,
        **kwargs: Any,
    ) -> pd.DataFrame:
        """
        Incrementally update a tidy CSV with new and revised rows.

        The CSV always holds the tidy shape. On the first run the full extract
        from ``start`` is written. Later runs re-fetch only from
        ``lookback_days`` before the last stored date (member states revise
        recent prices; a series the API serves by year re-fetches from
        1 January of that day's year), then upsert on ``date`` and the
        dataset's dimensions: new rows are appended and changed values
        overwrite stale ones; stored history is kept.

        Args:
            path (str | Path): CSV to create or update in place.
            dataset (str): A key of :data:`DATASETS`.
            lookback_days (int): Days re-fetched before the last stored date.
            **kwargs (Any): Arguments of :meth:`prices` or :meth:`production`
                (``member_states`` and the filters). ``start`` is needed on
                the first run; given later, it overrides the look-back.

        Returns:
            pd.DataFrame: The rows newly added or revised; empty when the file
            was already up to date.

        Raises:
            ValueError: If the file does not exist yet and no ``start`` is given.
        """
        path = Path(path)
        spec = _dataset(dataset)
        keys = ["date", *spec.dims]
        options = {**kwargs, "tidy": True}
        last = _last_stored_date(path) if "start" not in options else None
        if last is not None:
            first = last - pd.Timedelta(days=lookback_days)
            if spec.period == "years":
                # The API is asked for whole years, so compare all their rows:
                # an annual row is dated 1 January, before the look-back day.
                first = pd.Timestamp(year=first.year, month=1, day=1)
            options["start"] = str(first.date())
        if "start" not in options:
            msg = f"{path} does not exist yet: give a start date for the first run."
            raise ValueError(msg)
        fresh = self._fetch(spec.key, options)
        prior = read_existing(path, fresh, ["value"])
        if prior.empty:
            write_frame(fresh, path, "csv")
            _log.info("Created %s with %d rows", path, len(fresh))
            return fresh
        delta = select_new(fresh, prior, keys, ["value", "unit"])
        if delta.empty:
            _log.info("%s is already up to date", path)
            return delta
        # The tidy shape sorts by its dimensions first, then by date.
        combined = upsert(prior, fresh, keys, [*spec.dims, "date"])
        write_frame(combined, path, "csv")
        _log.info(
            "Upserted %d new/revised rows into %s (%d rows total)",
            len(delta),
            path,
            len(combined),
        )
        return delta


def _last_stored_date(path: Path) -> pd.Timestamp | None:
    """
    Read the last ``date`` stored in a tidy CSV.

    Args:
        path (Path): The CSV.

    Returns:
        pd.Timestamp | None: The last day, or ``None`` when the file is
        missing, empty or holds only its header.
    """
    if not path.exists() or not path.stat().st_size:
        return None
    dates = pd.read_csv(path, usecols=["date"], dtype=str)["date"].dropna()
    if dates.empty:
        return None
    return pd.to_datetime(dates, format="ISO8601").max().normalize()


def _values(value: object) -> Values:
    """
    Narrow an arbitrary filter value to :data:`Values` for the type checkers.

    Text and numbers pass as one value, other iterables as several, and
    anything else (``None`` included) as nothing.

    Args:
        value (object): A filter value from a caller or the CLI.

    Returns:
        Values: The same value, typed.
    """
    if isinstance(value, (str, int)):
        return value
    if isinstance(value, Iterable):
        return [v if isinstance(v, (str, int)) else str(v) for v in value]
    return None


def _begins_after(row: Mapping[str, Any], last: pd.Timestamp) -> bool:
    """
    Tell whether a row's period begins after a chunk's last day.

    Args:
        row (Mapping[str, Any]): A raw record.
        last (pd.Timestamp): The chunk's last day.

    Returns:
        bool: ``True`` when the row belongs to a later chunk; rows without a
        readable ``beginDate`` stay.
    """
    text = str(row.get("beginDate") or "")
    begin = pd.to_datetime(text, format=_API_DATE, errors="coerce")
    return bool(not pd.isna(begin) and begin > last)


# --------------------------------------------------------------------------- #
# Command line
# --------------------------------------------------------------------------- #
# Bare boolean flags pinned to True by main(), so ``--tidy`` works anywhere.
_BOOL_FLAGS = ("tidy",)

# CLI arguments kept as typed: python-fire would read ``ES,FR`` as a tuple,
# ``2024`` as a number and ``2024/2025`` might look like arithmetic. Several
# values are separated by ``;`` or ``,``.
_RAW_TEXT_ARGS = (
    "dataset",
    "sector",
    "flow",
    "endpoint",
    "params",
    "name",
    "kind",
    "start",
    "end",
    "member_states",
)


def _split(value: object) -> list[str] | None:
    """
    Split a CLI multi-value argument on ``;`` or ``,``.

    Args:
        value (object): The raw argument (a string, a number, or a tuple
            Fire made).

    Returns:
        list[str] | None: The trimmed values, or ``None`` when not given.
    """
    if value is None:
        return None
    if isinstance(value, (list, tuple)):
        value = ",".join(str(v) for v in value)
    return [v.strip() for v in re.split(r"[;,]", str(value)) if v.strip()]


def _cli_filters(filters: Mapping[str, object]) -> dict[str, Values]:
    """
    Turn the CLI's extra ``--name value`` flags into filters.

    Fire passes them with underscores in place of hyphens; values with
    commas arrive as tuples.

    Args:
        filters (Mapping[str, object]): The extra flags.

    Returns:
        dict[str, Values]: Filter name to its values.
    """
    return {k.replace("-", "_"): _split(v) for k, v in filters.items()}


class _Cli:
    """
    Command-line facade over :class:`AgrifoodClient`, exposed through python-fire.

    Each method becomes a subcommand. Tables are returned as text; with
    ``--out`` the result is written instead (the suffix picks CSV, Excel,
    Parquet or JSON) and a bare filename goes into ``outputs/``. Arguments
    taking several values separate them with ``;`` or ``,``. A dataset's
    filters are given as flags: ``--product-codes BLTPAN,MAI``.

    The constructor's parameters become global flags, accepted with any
    command: ``--log-level`` and ``--log-file``.
    """

    def __init__(self, log_level: str = "WARNING", log_file: str | None = None) -> None:
        """
        Set up CLI logging and a default :class:`AgrifoodClient`.

        Tests replace ``_client`` with a client fed by a fake API.

        Args:
            log_level (str): Console log threshold: ``DEBUG``, ``INFO``,
                ``WARNING`` (default, quiet) or ``ERROR``. Log lines go to
                stderr, so command output on stdout stays clean.
            log_file (str | None): Append a full DEBUG log with timestamps to
                this file. A bare filename is written into ``outputs/``.
        """
        configure_logging(
            _log,
            log_level,
            resolve_out(log_file) if log_file else None,
            flag=_CLI_HANDLER_FLAG,
        )
        self._client = AgrifoodClient()

    @staticmethod
    def _show(frame: pd.DataFrame, out: str | None) -> str:
        """
        Render a frame as text, or write it to ``out``.

        Args:
            frame (pd.DataFrame): The result.
            out (str | None): Destination; the suffix picks the format.

        Returns:
            str: The table, or a status line naming the file written.
        """
        if out:
            written = write_frame(frame, resolve_out(out))
            _log.info("Wrote %d rows to %s", len(frame), written)
            return f"Wrote {len(frame):,} rows -> {written}"
        if frame.empty:
            return "No rows."
        return frame.to_string(index=False)

    def datasets(self, kind: str | None = None, out: str | None = None) -> str:
        """
        List the price and production datasets with their filters.

        Args:
            kind (str | None): ``prices`` or ``production``.
            out (str | None): Write here instead of printing.

        Returns:
            str: The table, or a status line when ``out`` is used.
        """
        frame = self._client.datasets(kind)
        if not out:
            frame = frame[["key", "kind", "frequency", "endpoint", "filters"]]
        return self._show(frame, out)

    def member_states(self) -> str:
        """
        List the member-state codes.

        Returns:
            str: The table.
        """
        return self._show(self._client.member_states(), None)

    def codes(
        self, dataset: str, name: str | None = None, out: str | None = None
    ) -> str:
        """
        List the values a dataset's filter accepts.

        Args:
            dataset (str): A dataset key, or ``trade``.
            name (str | None): The filter (``product_codes``, ``categories``).
            out (str | None): Write here instead of printing.

        Returns:
            str: The table, or a status line when ``out`` is used.
        """
        return self._show(self._client.codes(dataset, name), out)

    def prices(
        self,
        dataset: str,
        start: str | None = None,
        end: str | None = None,
        member_states: str | None = None,
        out: str | None = None,
        *,
        tidy: bool = False,
        **filters: object,
    ) -> str:
        """
        Fetch a price series, e.g. ``prices cereals --start 2024 --member-states FR``.

        Args:
            dataset (str): A price dataset (``cereals``, ``beef``, ...).
            start (str | None): First period or day (``2024``, ``2024-06``).
            end (str | None): Last period or day (today if not given).
            member_states (str | None): Member-state codes.
            out (str | None): Write here instead of printing.
            tidy (bool): Return the tidy long shape.
            **filters (object): The dataset's filters as flags, e.g.
                ``--product-codes BLTPAN,MAI`` or ``--weeks 1,2``.

        Returns:
            str: The table, or a status line when ``out`` is used.
        """
        frame = self._client.prices(
            dataset,
            as_text(start),
            as_text(end),
            _split(member_states),
            tidy=tidy,
            as_polars=False,
            **_cli_filters(filters),
        )
        return self._show(frame, out)

    def production(
        self,
        sector: str,
        start: str | None = None,
        end: str | None = None,
        member_states: str | None = None,
        out: str | None = None,
        *,
        tidy: bool = False,
        **filters: object,
    ) -> str:
        """
        Fetch production volumes, e.g. ``production cereals --start 2020``.

        Args:
            sector (str): ``cereals``, ``oilseeds``, ``beef``, ``pigmeat``,
                ``poultry``, ``sheep_goat`` or ``dairy``.
            start (str | None): First period.
            end (str | None): Last period.
            member_states (str | None): Member-state codes.
            out (str | None): Write here instead of printing.
            tidy (bool): Return the tidy long shape.
            **filters (object): The dataset's filters as flags, e.g.
                ``--crops "Soft wheat"``.

        Returns:
            str: The table, or a status line when ``out`` is used.
        """
        frame = self._client.production(
            sector,
            as_text(start),
            as_text(end),
            _split(member_states),
            tidy=tidy,
            as_polars=False,
            **_cli_filters(filters),
        )
        return self._show(frame, out)

    def trade(
        self,
        flow: str,
        member_states: str | None = None,
        out: str | None = None,
        **filters: object,
    ) -> str:
        """
        Fetch weekly TAXUD trade, e.g. ``trade export --sectors Cereals --weeks 10``.

        Args:
            flow (str): ``export`` or ``import``.
            member_states (str | None): Reporting member states.
            out (str | None): Write here instead of printing.
            **filters (object): ``--partners``, ``--sectors``, ``--products``,
                ``--cn8-codes``, ``--taric10-codes``, ``--import-categories``,
                ``--marketing-years``, ``--months``, ``--weeks``.

        Returns:
            str: The table, or a status line when ``out`` is used.
        """
        frame = self._client.trade(
            flow, _split(member_states), as_polars=False, **_cli_filters(filters)
        )
        return self._show(frame, out)

    def query(
        self, endpoint: str, params: str | None = None, out: str | None = None
    ) -> str:
        """
        Read any service (``organic/prices``, ``sugar/production``, code lists, ...).

        Args:
            endpoint (str): The service path.
            params (str | None): Parameters as ``name=value`` pairs separated
                by ``&`` or ``;``, e.g. ``"years=2024&memberStateCodes=FR"``.
            out (str | None): Write here instead of printing.

        Returns:
            str: The table, or a status line when ``out`` is used.
        """
        options = dict(
            parse_qsl(str(params or "").replace(";", "&"), strict_parsing=False)
        )
        return self._show(self._client.query(endpoint, options), out)

    def update_csv(
        self,
        path: str,
        dataset: str,
        start: str | None = None,
        lookback_days: int = 90,
        member_states: str | None = None,
        **filters: object,
    ) -> str:
        """
        Incrementally update a tidy CSV and report the row count.

        Args:
            path (str): CSV to create or update; a bare name goes to ``outputs/``.
            dataset (str): A dataset key (``cereals``, ``beef_production``, ...).
            start (str | None): First period on the initial run.
            lookback_days (int): Days re-fetched before the last stored date.
            member_states (str | None): Member-state codes.
            **filters (object): The dataset's filters as flags.

        Returns:
            str: A status line with the number of rows added or revised.
        """
        kwargs: dict[str, Any] = dict(_cli_filters(filters))
        if member_states is not None:
            kwargs["member_states"] = _split(member_states)
        path = resolve_out(path)
        if start and _last_stored_date(Path(path)) is None:
            kwargs["start"] = as_text(start)
        changed = self._client.update_csv(
            path, dataset, lookback_days=lookback_days, **kwargs
        )
        return f"Wrote {len(changed):,} new/revised rows -> {path}"


# Fire stores parse functions on the methods themselves; registering them here
# means fire.Fire(_Cli, ...) behaves the same in tests as through main().
set_parse_fns(_Cli, dict.fromkeys(_RAW_TEXT_ARGS, str))


def main() -> None:
    """
    Run the Fire-generated command-line interface.

    An expected error (unknown dataset or filter, bad date, HTTP failure)
    prints a concise ``Error: ...`` message on stderr and exits with code 1
    (a :class:`SystemExit`); the traceback goes to the log.
    """
    run(
        _Cli,
        name="eu-agrifood-api",
        logger=_log,
        expected=(ValueError, RuntimeError, requests.RequestException),
        bool_flags=_BOOL_FLAGS,
    )


if __name__ == "__main__":
    main()
