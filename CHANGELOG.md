# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com),
and this project adheres to [Semantic Versioning](https://semver.org).

## [Unreleased]

### Fixed

- wrapkit is now pinned at v0.2.4 (was v0.2.1). Incremental updates keep
  codes such as `"NA"` as text when they read back the stored CSV (they
  were read as missing, so those rows turned into duplicates), and no
  longer crash when a compared column goes between missing and a value. A
  cache entry left half-written by a crash is re-fetched instead of raising.
  A zero-byte stored CSV now counts as no prior extract.
- wrapkit is now pinned at v0.2.5 (was v0.2.4). Incremental updates match
  a numeric key whether it reads `110` or `110.0` (a key column turns
  float when a fetch has a gap in it), so a revised row replaces the
  stored one instead of being added next to it.
- `update_csv` now catches revisions to the previous year in the annual
  production series (`cereals_production`, `oilseeds_production`). The
  look-back already fetched that year, but its rows are dated 1 January,
  before the look-back day, so they were dropped before the compare and a
  revised value was never written. Series the API serves by year
  (production and fertiliser prices) now compare every row of the years
  they re-fetch, from 1 January of the look-back day's year. Stored rows
  keep the same keys; only revised values change.
- The `update-csv` command no longer ignores `--start` when the stored CSV
  holds only its header (for example after a first run that found no
  rows). It stopped with "give a start date for the first run"; it now
  fetches from `--start`, as on a first run.

## [0.1.1] - 2026-11-03

### Changed

- `.gitignore` now also ignores LaTeX build files (`*.aux`, `*.log`,
  `*.synctex.gz`, `*.fdb_latexmk` and the like) and Jupyter checkpoints
  (`.ipynb_checkpoints/`). No change to the package.

## [0.1.0] - 2026-11-03

### Added

- `AgrifoodClient` for the European Commission's Agri-food Data Portal API:
  the dataset registry (`datasets`, `DATASETS`), member states and code lists
  (`member_states`, `codes`), prices for 22 series (`prices`), one shortcut
  per sector (`cereal_prices`, `rice_prices`, `oilseed_prices`,
  `beef_prices`, `pigmeat_prices`, `poultry_prices`, `egg_prices`,
  `sheep_goat_prices`, `dairy_prices`, `raw_milk_prices`, `fruit_veg_prices`,
  `olive_oil_prices`, `wine_prices`, `sugar_prices`, `fertiliser_prices`),
  production for seven sectors (`production`), weekly TAXUD trade (`trade`),
  any other service (`query`), the `to_csv`/`to_excel`/`to_parquet`/`to_json`
  writers, `new_observations` and `update_csv`.
- One snake_case spelling for every service's filters, sent under the API's
  own parameter names (`productCodes`, `pigClasses`, `weekNumbers`, ...).
- Period bounds (`2024`, `2024-Q2`, `2024-06`, a day) for every series,
  fetched in calendar-year chunks that keep the weeks across New Year; a
  `date` column for every row, from its begin date, year and month, quarter
  or year/month label.
- Parsing of the API's `dd/mm/yyyy` dates and of price strings with a euro
  sign and a decimal point or comma; nullable integers for weeks and years.
- "No results found" answers treated as empty; short messages for error
  answers, and no retry of the 500 the API sends for malformed parameters.
- Tidy long output (`tidy=True`) with units, measures for production series,
  and polars output (`as_polars=True`, `polars` extra).
- Incremental tidy CSV updates that re-fetch a look-back window and upsert on
  the dataset's dimensions.
- On-disk JSON cache (24 h), client-side throttle, retries with back-off.
- python-fire CLI (`eu-agrifood-api`) with `datasets`, `member-states`,
  `codes`, `prices`, `production`, `trade`, `query` and `update-csv`, dataset
  filters as flags, `--out` to CSV/Excel/Parquet/JSON, `--log-level` and
  `--log-file`.
- Shared plumbing from [wrapkit](https://github.com/hmorao95/wrapkit) v0.2.1
  (logging, cache, retries and throttle, tidy and polars helpers,
  incremental upserts, writers, the CLI runner).
- Network-mocked test suite with fixtures trimmed from live answers, one
  opt-in live test, Sphinx docs.

[Unreleased]: https://github.com/hmorao95/eu-agrifood-api/compare/v0.1.1...HEAD
[0.1.1]: https://github.com/hmorao95/eu-agrifood-api/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/hmorao95/eu-agrifood-api/releases/tag/v0.1.0
