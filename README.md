# eu-agrifood-api

[![CI](https://github.com/hmorao95/eu-agrifood-api/actions/workflows/ci.yml/badge.svg)](https://github.com/hmorao95/eu-agrifood-api/actions/workflows/ci.yml)
[![Python](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![uv](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/uv/main/assets/badge/v0.json)](https://github.com/astral-sh/uv)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![Checked with mypy](https://img.shields.io/badge/mypy-checked-2a6db2.svg)](https://mypy-lang.org/)
[![Keep a Changelog](https://img.shields.io/badge/changelog-Keep%20a%20Changelog-orange.svg)](CHANGELOG.md)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

A small, typed Python wrapper for the API of the European Commission's
[Agri-food Data Portal](https://agridata.ec.europa.eu/) (DG AGRI): the EU
market prices, production and trade data the Commission collects from the
member states.

The portal's keyless REST API has one service per sector and dataset, each
with its own filter names, calendars and formats. This wrapper puts them
behind one interface:

- **Prices** for 22 series: cereals, rice, oilseeds and protein crops, beef
  (carcasses, live animals, cuts), pigmeat (carcasses and piglets, cuts),
  poultry, eggs, sheep and goat meat, dairy products, raw milk, fruit and
  vegetables along the supply chain, olive oil, wine, sugar and fertilisers,
  weekly or monthly, by product, member state and market stage.
- **Production** for seven sectors (crop area, production and yield;
  slaughterings; dairy volumes) and **weekly extra-EU trade** from customs
  (TAXUD) data.
- Turns `dd/mm/yyyy` dates into datetimes and price strings such as
  `"€673.74"` or `"€266,86"` into floats; adds a `date` column (the start of
  each period) to every series.
- Takes `start`/`end` periods (`2024`, `2024-Q2`, `2024-06`, a day) for every
  series and fetches long ranges in calendar-year chunks, without losing the
  weeks that straddle New Year.
- Reshapes to a tidy long shape with units, returns polars on request, exports
  to CSV/Excel/Parquet/JSON and keeps a tidy CSV current with incremental
  upserts.
- Lists the datasets, their filters and the portal's code lists (products,
  stages, markets, categories), and reads any other service with `query`.
- Caches raw JSON answers on disk (24 h), throttles requests and retries
  throttled or failed calls.

No API key is needed.

## Quickstart

You need [git](https://git-scm.com/downloads) and
[uv](https://docs.astral.sh/uv/) installed.

```bash
git clone https://github.com/hmorao95/eu-agrifood-api.git
cd eu-agrifood-api
uv sync

# What is there, and which filters each series takes
uv run eu-agrifood-api datasets
uv run eu-agrifood-api codes cereals product_codes

# Weekly French breadmaking wheat prices since 2020, tidy, saved to outputs/
uv run eu-agrifood-api prices cereals --start 2020 --member-states FR --product-codes BLTPAN --tidy --out wheat.csv
```

A bare output filename is written into the repo's `outputs/` folder (its
contents are gitignored). Pass a path with a directory to write elsewhere.

The package is not on PyPI. It depends on
[wrapkit](https://github.com/hmorao95/wrapkit), which is installed from GitHub
by tag, so install it from a clone (as above) or from GitHub. The import name
is `pyagrifood`.

## Usage from Python

```python
from pyagrifood import AgrifoodClient

client = AgrifoodClient()

# What is there
client.datasets()  # key, endpoint, frequency, filters, code lists
client.member_states()  # codes as the API spells them (Greece is EL)
client.codes("cereals", "product_codes")  # BLTPAN, DUR, MAI, ORGFOUR, ...
client.codes("beef", "categories")

# Prices: one shortcut per sector ...
wheat = client.cereal_prices(
    "2020", "2025", member_states="FR", product_codes="BLTPAN", tidy=True
)
pigs = client.pigmeat_prices("2024", member_states=["ES", "DE"], pig_classes="E")
butter = client.dairy_prices("2015", products=["BUTTER", "SMP"])
milk = client.raw_milk_prices("2020", member_states="IE")
olive = client.olive_oil_prices("2023-10", member_states="ES")
fert = client.fertiliser_prices("2021", tidy=True)

# ... or any price dataset by key, with its own filters
cuts = client.prices("beef_cuts_monthly", "2024", member_states="DE")
cereal_week = client.prices(
    "cereals", member_states="FR", marketing_years="2025/2026", weeks=[1, 2, 3]
)
wide = client.prices("oilseeds", "2025-07", products="Rapeseed", as_polars=True)

# Production and weekly trade
crops = client.production("cereals", "2015", "2024", "FR", crops="Barley", tidy=True)
slaughter = client.production("pigmeat", "2024", member_states="DK")
exports = client.trade(
    "export", "FR", sectors="Cereals", marketing_years="2025/2026", weeks=10
)

# Any other service
client.query("organic/prices", {"years": 2024, "memberStateCodes": "FR"})

# Export and incremental update (always the tidy shape)
client.to_parquet("pigs.parquet", "pigmeat", start="2020", member_states="ES")
client.update_csv("wheat.csv", "cereals", start="2010", member_states="FR")
```

A single string is one value; pass a list (or a comma-separated string) for
several. Filter values are matched by the API, mostly case-sensitively:
`codes(dataset, filter)` lists them.

## Data

### Prices

`prices(dataset, start, end, member_states, **filters)` reads any of these;
the shortcut methods fix the dataset and name its main filters.

| Key | Shortcut | Service | Freq. | Filters besides `member_states` | Tidy dimensions |
|---|---|---|---|---|---|
| `cereals` | `cereal_prices` | `cereal/prices` | weekly | `product_codes`, `stage_codes`, `market_codes`, `marketing_years`, `months`, `weeks` | product, stage, market |
| `rice` | `rice_prices` | `rice/prices` | weekly | `stages`, `types`, `varieties`, `marketing_years`, `weeks` | stage, type, variety |
| `oilseeds` | `oilseed_prices` | `oilseeds/prices` | weekly | `products`, `product_types`, `markets`, `market_stages`, `marketing_years`, `weeks` | product, type, stage, market |
| `protein_crops` | | `oilseeds/crops/prices` | monthly | `products`, `product_types`, `market_stages`, `marketing_years`, `months` | product, type, stage |
| `beef` | `beef_prices` | `beef/prices` | weekly | `categories`, `product_codes` (SEUROP grades), `years`, `months`, `weeks` | category, grade |
| `beef_live` | | `liveAnimal/prices` | weekly | `categories`, `years`, `months`, `weeks` | category |
| `beef_cuts` | | `beef/cuts/prices` | weekly | `categories`, `price_types`, `years`, `months`, `weeks` | category, price type |
| `beef_cuts_monthly` | | `beef/cuts/prices/month` | monthly | `categories`, `price_types`, `years`, `months` | category, price type |
| `pigmeat` | `pigmeat_prices` | `pigmeat/prices` | weekly | `pig_classes` (`S`, `E`, `R`, `SE`, `Piglet`), `marketing_years`, `months`, `weeks` | class |
| `pigmeat_cuts` | | `pigmeat/cuts/prices` | weekly | `categories`, `price_types`, `marketing_years`, `months`, `weeks` | category, price type |
| `pigmeat_cuts_monthly` | | `pigmeat/cuts/prices/month` | monthly | `categories`, `price_types`, `marketing_years`, `months` | category, price type |
| `poultry` | `poultry_prices` | `poultry/prices` | weekly | `products`, `price_types`, `years`, `months`, `weeks` | product, price type |
| `poultry_monthly` | | `poultry/prices/month` | monthly | `products`, `price_types`, `years`, `months` | product, price type |
| `eggs` | `egg_prices` | `poultry/egg/prices` | weekly | `farming_methods`, `marketing_years`, `months`, `weeks` | farming method |
| `sheep_goat` | `sheep_goat_prices` | `sheepAndGoat/prices` | weekly | `product_codes` (`EU_H`, `EU_L`), `market_codes`, `marketing_years`, `months`, `weeks` | category, market |
| `dairy` | `dairy_prices` | `dairy/prices` | weekly | `products`, `years`, `weeks` | product |
| `raw_milk` | `raw_milk_prices` | `rawMilk/prices` | monthly | `products`, `years`, `months` | product |
| `fruit_veg` | `fruit_veg_prices` | `fruitAndVegetable/pricesSupplyChain` | weekly | `products`, `product_stages`, `varieties`, `years` | variety, stage, market |
| `olive_oil` | `olive_oil_prices` | `oliveOil/prices` | weekly | `products`, `markets`, `marketing_years`, `weeks` | product, market |
| `wine` | `wine_prices` | `wine/prices` | weekly | `descriptions`, `years`, `months`, `weeks` | description |
| `sugar` | `sugar_prices` | `sugar/prices` | monthly | `regions`, `contract_types`, `marketing_years`, `months` (no member states) | region, contract type |
| `fertiliser` | `fertiliser_prices` | `fertiliser/prices` | monthly | `products`, `years`, `quarters`, `months` (EU average only) | product |

Every member-state series also has `member_state_code` and
`member_state_name` as dimensions; `EU` (and for some products `EU+UK`) is
the EU average. Prices are in euros; the `unit` column is kept as published
(`€/100Kg`, `100 KG`, `TONNES`, `Euro / HL.`, `P` for piglets per head), so it
names the quantity rather than the currency in some sectors. Oilseed and
poultry rows say "national currency/…", but their values are in euros like
the rest (Hungarian and Polish prices match the euro ones).

### Production

`production(sector, start, end, member_states, **filters)`:

| Sector | Service | Freq. | Filters | Measures (unit) |
|---|---|---|---|---|
| `cereals` | `cereal/production` | annual | `crops`, `years` | `gross_production` (1000 t), `area` (1000 ha), `yield` (t/ha) |
| `oilseeds` | `oilseeds/production` | annual | `crops`, `crop_type` (`protein`, `oilseeds`), `years` | as cereals |
| `beef` | `beef/production` | monthly | `categories`, `years`, `months` | `tonnes` (1000 t), `heads` (1000 head), `kg_per_head` |
| `pigmeat` | `pigmeat/production` | monthly | `years`, `months` | as beef |
| `poultry` | `poultry/production` | monthly | `animals`, `years`, `months` | as beef |
| `sheep_goat` | `sheepAndGoat/production` | monthly | `meats`, `items`, `years`, `months` | as beef |
| `dairy` | `dairy/production` | monthly | `categories`, `years`, `months` | `production`, `fat`, `protein` (units per row) |

The API does not state the crop and meat units; they are the portal's
(thousand tonnes, thousand hectares, thousand head) and agree with the
magnitudes (French barley 2024: 9,783 thousand t on 1,808 thousand ha,
5.41 t/ha). The tidy shape names the measure in a `measure` column.

### Trade

`trade(flow, member_states, **filters)` reads the weekly TAXUD extra-EU
`export` or `import` data: one row per marketing year, week, reporting member
state, partner and CN8/TARIC code, with `euro_value`, `kg`, `kg_equivalent`,
`unit_value` and `coefficient`. The filters are `partners`, `sectors`,
`products`, `cn8_codes`, `taric10_codes`, `import_categories` (imports),
`marketing_years`, `months` and `weeks`. There is no date filter and the
services are slow (a code list can take 20 seconds), so narrow by sector,
marketing year and week. `codes("trade", "sectors")` (or `export_products`,
`import_cn8_codes`, ...) lists the values. Trade has no tidy shape.

### Not covered

These services are left to `query(endpoint, params)`, which returns their
rows in snake_case as the API sends them:

- `organic/prices` (organic and conventional prices side by side),
- `oliveOil/production` (needs `granularity=annual` or `monthly`),
  `rice/production`, `sugar/production`,
- the CMEF and PMEF indicators (`cmefIndicators/values`,
  `indicators/pmef/values`),
- the per-service code lists not attached to a filter here
  (`oliveOil/memberStates`, `rice/memberStates`, ...).

Balance sheets and the other portal dashboards that have no API service are
not available.

## Dates, weeks and marketing years

`start` and `end` bound the observation periods, both inclusive. For series
with dates (all weekly and most monthly prices) they become the API's
`beginDate`/`endDate`, which return only the rows whose **whole** period lies
inside: `end="2024"` stops at the last week that ends by 31 December. No
`end` means today; with no `start` either, the whole history (or what the
period filters select) is fetched. For fertiliser and production, `start` and
`end` choose the `years` sent; for sugar, which has no such filter, the
history is fetched; both are then cut by `date`.

`date` is the start of each row's period: the week's Monday, the first of the
month, or 1 January for annual data. The default frames also keep
`begin_date`, `end_date` and the API's week, month and (marketing) year
fields.

`weeks` and `months` count in each service's own year: marketing years start
in July for cereals and oilseeds (`marketing_years="2025/2026"`, week 1 is
the first week of July), in September for rice and in August for wine, while
dairy, beef and poultry weeks are calendar weeks. Some services (pigmeat, for
one) publish the week that spans New Year twice, as week 53 and as week 1;
the default frame keeps both rows, the tidy shape (and so `update_csv`) one.

## How the API's formats are normalised

| As the API sends it | Here |
|---|---|
| `"beginDate": "08/09/2025"` | `begin_date` as a datetime |
| `"price": "€673.74"`, `"€266,86"` (cereals), `"528.9824"` (sugar), `330.0` (fertiliser) | `price` as a float (`673.74`, `266.86`, ...) |
| `"price": null` (some `EU+UK` averages) | NaN; the tidy shape drops the row |
| `"price": "€,00"` (some cereal quotes) | `0.0`, as published (it usually means no quote) |
| `"month": "January"`, `"Jan"`, `5`; `"quarter": "Q1"`; `"ym": "2025/09"` | the row's `date` |
| camelCase fields (`memberStateCode`, `kgPerHead`) | snake_case columns |
| HTTP 404 "No results found for the selected parameter(s)" | an empty frame |
| HTTP 500 with `technicalErrorMessage` ("Date format must be dd/MM/yyyy") | a one-line `RuntimeError`, not retried |

## Cache

Raw JSON answers are cached on disk and reused for `cache_ttl_hours` (24 by
default). `cache_dir` chooses where:

```python
from pyagrifood import DEFAULT_CACHE_DIR, AgrifoodClient

AgrifoodClient()  # default: ~/.cache/pyagrifood
AgrifoodClient(cache_dir=DEFAULT_CACHE_DIR)  # the same, spelled out
AgrifoodClient(cache_dir="my_cache")  # a directory of your choice
AgrifoodClient(cache_dir=None)  # no on-disk cache
```

The default directory is resolved when the client is built. The CLI always
caches in the default directory. "No results found" answers are cached too.

## Requests and limits

### Request limits

The portal publishes no number. Its
[API guide](https://agridata.ec.europa.eu/extensions/API_Documentation/GeneralInfo.html)
(read 5 December 2026) says only that a rate limiting policy protects the
API against abuse. This client therefore sends at most one request per second
(`pyagrifood.RATE_LIMIT`).

The client enforces that rate: requests go out one at a time, spaced at
least one second apart, retries included; cache hits do not wait. Every
client in a Python process shares this one budget. To slow down, pass a
lower rate, e.g. `AgrifoodClient(requests_per_second=0.5)`. Asking for more
than one per second raises `RateLimitError`; `None` or `0` means one per
second, and the throttle cannot be turned off. Separate processes are not
coordinated: two scripts running at once together send twice the rate.

### Requests

Date ranges are fetched one calendar year per request (`chunk_years`); a year
of cereal prices for every member state is about 16,000 rows (6 MB). A 429,
502, 503 or 504 answer or a dropped connection is retried with exponential
back-off (`max_retries`). A 429 or 503 with a `Retry-After` of up to 120
seconds is waited out in full; a longer one is not retried and raises the
API's error. A 500 is not retried: the API uses it for malformed
parameters, and also when its gateway has suspended the backend for a while,
which a few seconds of retrying does not fix.

## Output shapes

### Tidy output

`tidy=True` on the price and production methods returns the long shape
shared by these wrappers:

| Column | Holds |
|---|---|
| `date` | start of the week, month or year (`datetime64[ns]`) |
| dimensions | `member_state_code`, `member_state_name` and the dataset's own (see the tables above); production adds `measure` |
| `value` | float; rows without a value are dropped |
| `unit` | as published, or the production unit |

Rows are sorted by the dimensions, then `date`. The default output keeps every
field of the API, in snake_case, typed, with `date` first and rows sorted by
`date`.

### Polars

With the extra installed (`eu-agrifood-api[polars]`), `as_polars=True` on
`prices`, `production` and `trade` returns a `polars.DataFrame`, with or
without `tidy`. The sector shortcuts return pandas.

### Incremental updates

`update_csv(path, dataset, ...)` keeps a tidy CSV of any price or production
dataset. The first run writes the full extract from `start`; later runs
re-fetch from `lookback_days` (90 by default) before the last stored date
(from 1 January of that day's year for the series the API serves by year:
production and fertiliser prices), since member states revise recent
prices, upsert on `date` and the dataset's
dimensions, and leave the file untouched when nothing changed. It returns
only the new/revised rows. `new_observations(existing, dataset, ...)` returns
that delta for a DataFrame or CSV path without writing anything.

```python
client.update_csv("pigs.csv", "pigmeat", member_states="ES", start="2015")
delta = client.new_observations(
    "pigs.csv", "pigmeat", member_states="ES", start="2026-09"
)
```

## Command line

Every method of the CLI is a subcommand; run `uv run eu-agrifood-api --help`.

```bash
uv run eu-agrifood-api datasets
uv run eu-agrifood-api datasets --kind production
uv run eu-agrifood-api member-states
uv run eu-agrifood-api codes cereals stage_codes
uv run eu-agrifood-api codes trade sectors

uv run eu-agrifood-api prices cereals --start 2024 --member-states FR,DE --product-codes BLTPAN,MAI --tidy
uv run eu-agrifood-api prices pigmeat --start 2024-06 --member-states ES --pig-classes E --out pigs.xlsx
uv run eu-agrifood-api prices cereals --member-states FR --marketing-years 2025/2026 --weeks 1,2,3
uv run eu-agrifood-api prices fertiliser --start 2020 --tidy --out fert.parquet

uv run eu-agrifood-api production cereals --start 2015 --member-states FR --crops Barley --tidy
uv run eu-agrifood-api trade export --member-states FR --sectors Cereals --marketing-years 2025/2026 --weeks 10

uv run eu-agrifood-api query organic/prices --params "years=2024&memberStateCodes=FR"
uv run eu-agrifood-api update-csv wheat.csv cereals --start 2010 --member-states FR --product-codes BLTPAN
```

A dataset's filters are flags (`--product-codes`, `--pig-classes`,
`--marketing-years`, ...). Arguments that take several values separate them
with `;` or `,`. `--out` picks the format from the suffix (`.csv`, `.xlsx`,
`.parquet`, `.json`). A failed command prints a one-line `Error: ...` and
exits with code 1.

## Logging

The library logs to the `pyagrifood` logger and stays silent until you attach
a handler. Requests, cache hits, throttle sleeps and each chunk go out at
`DEBUG`; retries after a 429/5xx answer at `WARNING`; one summary line per
fetch, export or incremental update at `INFO`.

```python
import logging

logging.basicConfig(format="%(asctime)s %(name)s %(levelname)s %(message)s")
logging.getLogger("pyagrifood").setLevel(logging.INFO)
```

On the command line, two flags work with any command (before or after it):

```bash
# Colored log lines on stderr; stdout keeps only the command's output
uv run eu-agrifood-api prices dairy --start 2024 --log-level info

# Also append a full DEBUG log with timestamps (bare names go to outputs/)
uv run eu-agrifood-api update-csv pigs.csv pigmeat --member-states ES --start 2015 --log-file agrifood.log
```

`--log-level` takes `debug`, `info`, `warning` (the default, which keeps the
CLI quiet) or `error`. When a command fails, the full traceback goes to the log
(visible with `--log-level debug`, always kept in `--log-file`).

## Development

```bash
uv sync
uv run pytest               # network-mocked tests + coverage
uv run pytest -m live       # one smoke test against the real API
```

Full quality gate (mirrors CI):

```bash
uv run ruff check . && uv run ruff format --check .
uv run codespell src tests README.md CHANGELOG.md
uv run deptry src
uv run interrogate -c pyproject.toml src tests   # docstring coverage >= 95%
uv run mypy
uv run ty check
uv run pytest
uv run --group docs sphinx-build -W --keep-going -b html docs docs/_build/html
```

In a clone, `uv sync` uses Python 3.12, set in `.python-version` (uv downloads
it if needed). On Windows, avoid 3.10 and 3.11 in a clone whose path has
non-ASCII characters, such as `C:\Users\João\...`. Those versions read the
editable install's `.pth` file in the ANSI code page, so the path comes out
garbled and `import pyagrifood` fails with `ModuleNotFoundError`. On 3.10,
setting `PYTHONUTF8=1` fixes it. On 3.11 it does not, so move the clone to an
ASCII-only path or set `PYTHONPATH=src`. A regular, non-editable install is not
affected.

## Citation

If you use this wrapper, please cite it (see [CITATION.cff](CITATION.cff)):

> Morão, H. (2026). *eu-agrifood-api* (v0.1.4) [Software].
> https://github.com/hmorao95/eu-agrifood-api

Please also credit the data source: European Commission, Directorate-General
for Agriculture and Rural Development, Agri-food Data Portal
(agridata.ec.europa.eu).

## Data and terms

The MIT License ([LICENSE](LICENSE)) covers this code only, not the data.

Data: © European Union, European Commission, Directorate-General for
Agriculture and Rural Development (DG AGRI),
[Agri-food Data Portal](https://agridata.ec.europa.eu/), from data the
member states notify to the Commission (and customs data from DG TAXUD).
The Commission's [legal notice](https://commission.europa.eu/legal-notice_en)
licenses EU-owned content under
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) unless stated
otherwise (Commission Decision 2011/833/EU on the reuse of Commission
documents). Reuse, commercial use included, is allowed if you give
appropriate credit, for example "Source: European Commission, DG AGRI,
Agri-food Data Portal", and indicate your changes. Content the EU does not
own, and logos and trade marks, are not covered.

The portal's own legal notice could not be read on 2026-12-05; the terms
above are the Commission's general ones.

The test fixtures are real portal answers; their source and changes are in
[tests/fixtures/NOTICE.md](tests/fixtures/NOTICE.md). This project is not
affiliated with or endorsed by the European Commission.
