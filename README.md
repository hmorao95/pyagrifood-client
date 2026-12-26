# pyagrifood-client
*This project is independent and not affiliated with or endorsed by the European Commission.*
*It was built to make research data extraction from the Agri-food Data Portal less burdensome and more reproducible: every request is rate-limited and logged.*

[![CI](https://github.com/hmorao95/pyagrifood-client/actions/workflows/ci.yml/badge.svg)](https://github.com/hmorao95/pyagrifood-client/actions/workflows/ci.yml)
[![Docs](https://github.com/hmorao95/pyagrifood-client/actions/workflows/docs.yml/badge.svg)](https://github.com/hmorao95/pyagrifood-client/actions/workflows/docs.yml)
[![PyPI](https://img.shields.io/pypi/v/pyagrifood-client.svg)](https://pypi.org/project/pyagrifood-client/)
[![GitHub release](https://img.shields.io/github/v/release/hmorao95/pyagrifood-client)](https://github.com/hmorao95/pyagrifood-client/releases)
[![Downloads](https://static.pepy.tech/badge/pyagrifood-client/month)](https://pepy.tech/projects/pyagrifood-client)
[![Python](https://img.shields.io/badge/python-3.12%2B-blue.svg)](https://www.python.org/downloads/)
[![uv](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/uv/main/assets/badge/v0.json)](https://github.com/astral-sh/uv)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![Checked with mypy](https://img.shields.io/badge/mypy-checked-2a6db2.svg)](https://mypy-lang.org/)
[![zizmor](https://img.shields.io/badge/%F0%9F%8C%88-zizmor-white?labelColor=white)](https://zizmor.sh/)
![Keep a Changelog](https://img.shields.io/badge/changelog-Keep%20a%20Changelog-orange.svg)
![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)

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
  `"€680.03"` or `"€137,79"` into floats; adds a `date` column (the start of
  each period) to every series.
- Takes `start`/`end` periods (`2024`, `2024-Q2`, `2024-06`, a day) for every
  series and fetches long ranges in calendar-year chunks, without losing the
  weeks that straddle New Year.
- Reshapes to a tidy long shape with units, returns polars on request, exports
  to CSV/Excel/Parquet/JSON and keeps a tidy CSV current with incremental
  upserts.
- Lists the datasets, their filters and the portal's code lists (products,
  stages, markets, categories), and reads any other service with `query`.
- Throttles requests and retries throttled or failed calls. Nothing is
  cached: every call goes to the API, and nothing is written to disk unless
  you export it.

No API key is needed.

## Quickstart

Install it from PyPI (Python 3.12 or newer):

```bash
pip install pyagrifood-client      # or: uv add pyagrifood-client
```

For polars output, install the `polars` extra:

```bash
pip install "pyagrifood-client[polars]"      # or: uv add "pyagrifood-client[polars]"
```

The import name is `pyagrifood` and the command is `pyagrifood-client`.

To work on the code instead, you need [git](https://git-scm.com/downloads) and
[uv](https://docs.astral.sh/uv/):

```bash
git clone https://github.com/hmorao95/pyagrifood-client.git
cd pyagrifood-client
uv sync
```

Then, in a uv project (after `pip install`, drop the `uv run`):

```bash
# What is there, and which filters each series takes
uv run pyagrifood-client datasets
uv run pyagrifood-client codes cereals product_codes

# Weekly French breadmaking wheat prices since 2020, tidy, saved to outputs/
uv run pyagrifood-client prices cereals --start 2020 --member-states FR --product-codes BLTPAN --tidy --out wheat.csv
```

A bare output filename is written into an `outputs/` folder in the current
directory. Pass a path with a directory to write elsewhere.

## Usage from Python

```python
from pyagrifood import AgrifoodClient

client = AgrifoodClient()

# What is there
client.datasets()  # key, endpoint, frequency, filters, code lists
client.member_states()  # codes as the API spells them (EL is Greece, UK the United Kingdom)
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
| `fruit_veg` | `fruit_veg_prices` | `fruitAndVegetable/pricesSupplyChain` | weekly and monthly | `products`, `product_stages`, `varieties`, `years` | variety, stage, market, period type |
| `olive_oil` | `olive_oil_prices` | `oliveOil/prices` | weekly | `products`, `markets`, `marketing_years`, `weeks` | product, market |
| `wine` | `wine_prices` | `wine/prices` | weekly | `descriptions`, `years`, `months`, `weeks` | description |
| `sugar` | `sugar_prices` | `sugar/prices` | monthly | `regions`, `contract_types`, `marketing_years`, `months` (no member states) | region, contract type |
| `fertiliser` | `fertiliser_prices` | `fertiliser/prices` | monthly | `products`, `years`, `quarters`, `months` (EU average only) | product |

Every member-state series also has `member_state_code` and `member_state_name` as
dimensions; `EU` (and for some products `EU+UK`) is the EU average. The United
Kingdom's own rows are under `UK`, up to 1 February 2020. Prices are in euros;
the `unit` column is kept as published (`€/100Kg`, `100 KG`, `TONNES`,
`Euro / HL.`, `P` for piglets per head), so it names the quantity rather than the
currency in some sectors. Oilseed and poultry rows say "national currency/…", but
their values are in euros like the rest (Hungarian and Polish prices match the
euro ones).

`fruit_veg` answers hold weekly and monthly prices of the same variety, stage
and market. The `period_type` column (`Week`, `Month`) tells them apart, in
the default and the tidy shape; there is no API filter for it, so select one
before you read a series:

```python
fruit = client.fruit_veg_prices("2025", member_states="AT", tidy=True)
weekly = fruit[fruit["period_type"] == "Week"]
```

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

`months` takes numbers from 1 to 12 in every sector. By the API's description, the
`sheep_goat` service itself wants English month names, so numbers are sent to it
as names, and you can give names too (`months=["June", "July"]`).

One category of `dairy` holds commas in its name, "Butter, incl. dehydrated
butter and ghee, and other fats and oils derived from milk; dairy spreads", and
the API reads a comma as the end of a value. `categories` takes the name all the
same, alone or among others and on the command line: the client then asks for
all categories and keeps the ones you named. It does the same for several
categories in one text, since only the answer shows where a name ends; give a list
to ask for those alone. No other filter does this.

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
period filters select) is fetched. Write a day as `2025-09-01`: a text such as
`01/09/2025` or `1.9.2025`, which can be 1 September or 9 January, raises
`ValueError`. For fertiliser and production, `start` and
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
| `"price": "€680.03"`, `"€137,79"` (cereals), `"638.7976"` (sugar), `672.0` (fertiliser) | `price` as a float (`680.03`, `137.79`, ...) |
| `"price": null` (some `EU+UK` averages) | NaN; the tidy shape drops the row |
| `"price": "€,00"` (some cereal quotes) | `0.0`, as published (it usually means no quote) |
| `"month": "January"`, `"Jan"`, `5`; `"quarter": "Q1"`; `"ym": "2025/09"` | the row's `date` |
| camelCase fields (`memberStateCode`, `kgPerHead`) | snake_case columns |
| HTTP 404 "No results found for the selected parameter(s)" | an empty frame |
| HTTP 500 with `technicalErrorMessage` ("Date format must be dd/MM/yyyy") | a one-line `RuntimeError`, not retried |

## Requests and limits

### Request limits

The portal publishes no number. Its
[API guide](https://agridata.ec.europa.eu/extensions/API_Documentation/GeneralInfo.html)
(read 5 December 2026) says only that a rate limiting policy protects the
API against abuse. This client therefore sends at most one request per second
(`pyagrifood.RATE_LIMIT`).

The client enforces that rate: requests go out one at a time, spaced at
least one second apart, retries included. Every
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

With the extra installed (`pyagrifood-client[polars]`), `as_polars=True` on
`prices`, `production` and `trade` returns a `polars.DataFrame`, with or
without `tidy`. The sector shortcuts return pandas.

### Incremental updates

`update_csv(path, dataset, ...)` keeps a tidy CSV of any price or production
dataset. The first run writes the full extract from `start`; later runs re-fetch
from `lookback_days` (90 by default) before the last stored date (from 1 January
of that day's year for the series the API serves by year: production and
fertiliser prices), since member states revise recent prices, upsert on `date`
and the dataset's dimensions, and leave the file untouched when nothing changed.
The look-back stops at the file's first date: to lengthen a file backwards, run
`update_csv` from Python with an earlier `start` (the command line uses `--start`
only for the first run). It returns only the new/revised rows. The update is
wrapkit's `update_frame`: the file is sorted by the dimensions, then `date`, and
has the same bytes on every run, and a stored file with other columns raises
`wrapkit.incremental.SchemaChangeError` instead of mixing rows.
`new_observations(existing, dataset, ...)` returns that delta for a DataFrame or
CSV path without writing anything.

Use one file per dataset. The file does not say which dataset it holds, and
some have the same columns. Weekly and monthly prices (`poultry` and
`poultry_monthly`, the cuts, `dairy` and `raw_milk`) are told apart by their
dates, and `beef_production` and `dairy_production` by their measures: naming
the wrong one raises `ValueError`. `beef_cuts` and `pigmeat_cuts` (the monthly
ones too), and `cereals_production` and `oilseeds_production`, are **not** told
apart, and nothing stops an update that mixes them. Rows with the same date and
dimensions then overwrite each other (the API's own examples name minced meat for
beef and for pigs), and the others stand side by side.

Selections can grow. A member state in `member_states` that the file does not
hold yet is fetched from the file's first date, and so is a new value of a filter
that is also a column of the file (`products` of `dairy`, `categories` of
`beef`); the rest keeps to the look-back window, and a run that adds nothing
makes no extra request. A state or value for which the portal has no data is
asked for over that whole range on every run, with a warning in the log, and so
is `price_types="All"` of `poultry` while the file holds one price type only.
When a filter is dropped, or comes back in another form (`product_codes` of
`cereals` come back as names), the file cannot tell which series are missing:
their rows of the look-back window are stored and a `UserWarning` says how to add
the earlier ones, by running `update_csv` once with the file's first date as
`start` (on the command line, with a larger `--lookback-days`). A `start` you
give is used as it is.

Late reports are caught up. The window counts from the last date in the whole
file; a stored series that ends before it, such as a member state that reports
months after the others, is read again from its own last date, in a separate
request narrowed to the late series. This holds for a year: a series whose last
row is more than 366 days before the window counts as ended and is not asked
for, and the log names it. If new rows of it turn up in the window, it is read
again from its last date, so it has no gap. To ask for it anyway, run
`update_csv` once with a `start` before its last date (on the command line, with
a larger `--lookback-days`). Do the same for a gap that is already in the middle
of a stored series, which cannot be seen.

A tidy `fruit_veg` file made with version 0.2.0 or earlier has no `period_type`
column and may lack prices, so both methods refuse it with that error: move
or delete the file and run `update_csv` again with the first `start`.

```python
client.update_csv("pigs.csv", "pigmeat", member_states="ES", start="2015")
delta = client.new_observations(
    "pigs.csv", "pigmeat", member_states="ES", start="2026-09"
)
```

## Command line

Every method of the CLI is a subcommand; run `uv run pyagrifood-client --help`.

```bash
uv run pyagrifood-client datasets
uv run pyagrifood-client datasets --kind production
uv run pyagrifood-client member-states
uv run pyagrifood-client codes cereals stage_codes
uv run pyagrifood-client codes trade sectors

uv run pyagrifood-client prices cereals --start 2024 --member-states FR,DE --product-codes BLTPAN,MAI --tidy
uv run pyagrifood-client prices pigmeat --start 2024-06 --member-states ES --pig-classes E --out pigs.xlsx
uv run pyagrifood-client prices cereals --member-states FR --marketing-years 2025/2026 --weeks 1,2,3
uv run pyagrifood-client prices fertiliser --start 2020 --tidy --out fert.parquet

uv run pyagrifood-client production cereals --start 2015 --member-states FR --crops Barley --tidy
uv run pyagrifood-client trade export --member-states FR --sectors Cereals --marketing-years 2025/2026 --weeks 10

uv run pyagrifood-client query organic/prices --params "years=2024&memberStateCodes=FR"
uv run pyagrifood-client update-csv wheat.csv cereals --start 2010 --member-states FR --product-codes BLTPAN
```

A dataset's filters are flags (`--product-codes`, `--pig-classes`,
`--marketing-years`, ...). Arguments that take several values separate them with
`;` or `,`. In the `--params` of `query`, where `;` and `&` separate the
parameters, only commas do, each parameter is given once, and a space is typed as
it is or as `%20`. A `+` stays a plus sign, as in `EU+UK`; in text copied from a
web address that writes spaces as `+`, change them back. `--out` picks the format
from the suffix (`.csv`, `.xlsx`, `.parquet`, `.json`). A failed command prints a
one-line `Error: ...` and exits with code 1.

## Logging

The library logs to the `pyagrifood` logger and stays silent until you attach
a handler. Requests, throttle sleeps and each chunk go out at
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
uv run pyagrifood-client prices dairy --start 2024 --log-level info

# Also append a full DEBUG log with timestamps (bare names go to outputs/)
uv run pyagrifood-client update-csv pigs.csv pigmeat --member-states ES --start 2015 --log-file agrifood.log
```

`--log-level` takes `debug`, `info`, `warning` (the default, which keeps the
CLI quiet) or `error`. When a command fails, the full traceback goes to the log
(visible with `--log-level debug`, always kept in `--log-file`).

## Layout

<!-- docs-layout-start -->

The package follows the [layout shared by every wrapkit-based
wrapper](https://github.com/hmorao95/wrapkit#wrapper-layout): `client.py` is
the only module that makes HTTP requests and `cli.py` holds the command line
and its entry point `pyagrifood.cli:cli`.

```text
src/pyagrifood/
  __init__.py          Public package interface for `pyagrifood`.
  __main__.py          Run the command-line interface as
                       `python -m pyagrifood`.
  cli.py               The python-fire command line of `pyagrifood`.
  client.py            The client for the European Commission's Agri-food Data
                       Portal API.
  datasets.py          The price and production series by key, the trade
                       service and the member states.
  exceptions.py        Exceptions raised by `pyagrifood`.
  frames.py            DataFrame helpers: numbers, dates, the typed series
                       frame and the tidy shape.
  incremental.py       Incremental updates: what a stored CSV holds and what
                       `update_csv` must fetch.
  models.py            Records of `pyagrifood`: `Dataset`, `Measure` and
                       `CodeList`.
  query.py             Query parameters: filter values, member states, date
                       bounds and year chunks.
tests/
  conftest.py          Shared pytest fixtures.
  fakes.py             The fake Agri-food service and HTTP stubs shared by the
                       tests.
  test_cli.py          Tests for `pyagrifood.cli`: the Fire commands, errors
                       and logging.
  test_client.py       Tests for `pyagrifood.client`: prices, production,
                       trade, code lists, HTTP.
  test_datasets.py     Tests for `pyagrifood.datasets`: the dataset registry
                       and its lookup.
  test_frames.py       Tests for `pyagrifood.frames`: numbers, months,
                       quarters, tidy and polars.
  test_incremental.py  Tests for `pyagrifood.incremental`: `update_csv` and
                       `new_observations`.
  test_init.py         Tests for the package interface: versions.
  test_live.py         Live smoke test against the real Agri-food API (opt in
                       with `-m live`).
  test_main.py         Tests for `python -m pyagrifood` and the console-script
                       entry point.
  test_query.py        Tests for `pyagrifood.query`: date bounds and year
                       chunks.
  fixtures/            Synthetic answers; NOTICE.md says how they were made.
docs/                  Sphinx site.
```

<!-- docs-layout-end -->

## Development

```bash
uv sync
uv run pytest               # network-mocked tests + coverage
uv run pytest -m live       # one smoke test against the real API
```

Full quality gate (mirrors CI):

```bash
uv run ruff check . && uv run ruff format --check .
uv run codespell src tests docs README.md CHANGELOG.md
uv run deptry src
uv run interrogate -c pyproject.toml src tests   # docstring coverage >= 95%
uv run mypy
uv run ty check
uv run pytest
uv run --group docs sphinx-build -W --keep-going -b html docs docs/_build/html
```

The package needs Python 3.12 or later. In a clone, `uv sync` uses Python
3.12, set in `.python-version` (uv downloads it if needed). CI runs the checks
on 3.12 and the tests on 3.12 and 3.13.

## Documentation

A Sphinx documentation site lives under `docs/`: installation, a usage guide,
the package layout, the API reference generated from the docstrings and the
changelog. CI builds it on every push and pull request
([Docs workflow](https://github.com/hmorao95/pyagrifood-client/actions/workflows/docs.yml),
warnings are errors) and publishes it to
<https://hmorao95.github.io/pyagrifood-client/> from `main`. To build it
locally:

```bash
uv sync --group docs
uv run sphinx-build -W --keep-going -b html docs docs/_build/html
```

then open `docs/_build/html/index.html`.

## Citation

If you use this wrapper, please cite it (see `CITATION.cff`):

> Morão, H. (2026). *pyagrifood-client* (v0.3.0) [Software].
> https://github.com/hmorao95/pyagrifood-client

Please also credit the data source: European Commission, Directorate-General
for Agriculture and Rural Development, Agri-food Data Portal
(agridata.ec.europa.eu).

## Data and terms

The MIT License (`LICENSE`) covers this code only, not the data.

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

The portal's "Legal notice" link, in its page footer, points to that same
Commission legal notice (checked 20 December 2026), so the terms above are
the portal's own.

The files in `tests/fixtures/` are synthetic: made-up values in the shape of
the portal's answers, with no portal data (see `tests/fixtures/NOTICE.md`).
This project is not affiliated with or endorsed by the European Commission.
