"""
This module holds the price and production series by key, the trade service and the member states.

Pure data and helpers, no HTTP.
"""

from __future__ import annotations  # For postponed evaluation of annotations

from typing import TYPE_CHECKING  # For imports needed only by the type checker

from pyagrifood.models import CodeList, Dataset, Measure  # For the registry records

if TYPE_CHECKING:
    # Imported only for type checking; these names are used purely in annotations.
    import datetime as dt  # For the date bound type alias
    from collections.abc import Iterable  # For the filter values type alias

    #: A filter value: one code or several.
    type Values = str | int | Iterable[str | int] | None

    #: A period bound: a label (``2024``, ``2024-Q2``, ``2024-06``, a day) or a date.
    type Bound = str | int | dt.date | None


#: Member-state codes as the API spells them (Greece is ``EL``), with the United
#: Kingdom, whose own rows go up to 1 February 2020, and the EU aggregates some
#: services publish.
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
    "UK": "United Kingdom (up to 1 February 2020)",
    "EU": "European Union",
    "EU+UK": "European Union + UK",
}


def _camel(name: str) -> str:
    """
    This function turns a snake_case filter name into the API's camelCase spelling.

    Args:
        name (str): Such as ``product_codes``.

    Returns:
        str: Such as ``productCodes``.
    """
    head, *rest = name.split("_")
    return head + "".join(part.title() for part in rest)


def _filters(*names: str, **renamed: str) -> tuple[tuple[str, str], ...]:
    """
    This function builds a filter table, camelCasing names unless the API spells them apart.

    Args:
        *names (str): Filter names whose API name is their camelCase form.
        **renamed (str): Filter names whose API name differs.

    Returns:
        tuple[tuple[str, str], ...]: ``(python name, API parameter)`` pairs.
    """
    return tuple((n, _camel(n)) for n in names) + tuple(renamed.items())


def _codes(**lists: tuple[str, str]) -> tuple[tuple[str, CodeList], ...]:
    """
    This function builds a code-list table.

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
        "Fruit and vegetable prices along the supply chain, weekly and monthly",
        "weekly",
        _filters("years", "products", "product_stages", "varieties"),
        # The service answers weekly and monthly prices together, and both can
        # start on the same day: period_type ("Week", "Month") tells them apart.
        (*_MS, "variety", "product_stage", "market", "period_type"),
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
        # "Butter, incl. dehydrated butter and ghee, and other fats ...; dairy spreads"
        (
            (
                "categories",
                CodeList("dairy/production/categories", "category", commas=True),
            ),
        ),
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


_MONTH_NAMES = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)

# Filter values, in lower case, that a service only knows by another spelling:
# (dataset key, filter) -> {value given: value sent}.
_SPELLINGS: dict[tuple[str, str], dict[str, str]] = {
    # The only months filter that takes names; the others take numbers.
    ("sheep_goat_production", "months"): {
        text: name
        for number, name in enumerate(_MONTH_NAMES, start=1)
        for text in (str(number), f"{number:02d}")
    },
    # The answers call class SE by a name that the filter ignores.
    ("pigmeat", "pig_classes"): {"average s + e": "SE"},
}


def _spelled(spec: Dataset, name: str, values: list[str]) -> list[str]:
    """
    This function spells filter values the way the dataset's service knows them.

    Args:
        spec (Dataset): The dataset.
        name (str): The filter.
        values (list[str]): Its values; a comma separates several in one text.

    Returns:
        list[str]: The values to send, those of :data:`_SPELLINGS` replaced.
    """
    spellings = _SPELLINGS.get((spec.key, name))
    if spellings is None:
        return values
    parts = [part.strip() for value in values for part in value.split(",")]
    return [spellings.get(part.casefold(), part) for part in parts]


def _dataset(name: str, kind: str | None = None) -> Dataset:
    """
    This function returns a dataset by key.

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
