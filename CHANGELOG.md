# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com),
and this project adheres to [Semantic Versioning](https://semver.org).

## [Unreleased]

## [0.4.0] - 2026-12-26

### Fixed

- `member_states="GR,FR"` left Greece out without a message, although
  `["GR", "FR"]` works: `GR` was turned into the API's `EL` only when it stood
  alone, and the API skips a code it does not know. Each code of a
  comma-separated text is now read as in a list, in every method and shortcut.
  The command line was not affected.

  **Files written with `member_states` as a text that holds `GR` and a comma**
  lack Greece. Fetch them again. A file kept with `update_csv` is complete if it
  was updated a second time with 0.3.0 and without a `start`; otherwise the next
  such update adds Greece from the file's first date.
- `member_states()` (and the `member-states` command) now lists `UK`, under
  which the API has the United Kingdom's own prices up to 1 February 2020. `GB`
  is accepted for it. Long extracts made by going through that list held the
  `EU+UK` average but no British prices; calls without `member_states` were
  complete. Leave `UK` out of an `update_csv` that goes through the list when the
  file begins after that date: a state without rows is asked for over the whole
  range on every run.
- `production("sheep_goat", months=6)` always returned an empty frame. This one
  service takes English month names, according to the API's description, where
  the others take numbers. Numbers from 1 to 12 are now sent as names; names
  work as before. Fetch again any extract of `sheep_goat` production made with
  numbers in `months`: it is empty.
- A day written as in the API, `start="01/09/2025"`, was read as 9 January, while
  `13/09/2025` was read as 13 September, so a range could begin or end months off
  without a message. The same held for `01.09.2025`, `01-09-2025`, for `end` and
  on the command line. Such a day now raises a `ValueError` that asks for the
  form `2025-09-01`, and so does one with a two-digit year. Days with one reading
  and months such as `09/2025` are taken as before.

  **Fetch again extracts whose `start` or `end` was typed that way** with a day
  of 12 or less: they hold too many or too few periods.
- `query` left out a parameter, without a message, when its value was a single
  NumPy number (`table["year"].max()`), a float or a date, so the API answered as
  if it had not been given: every year for `{"years": numpy.int64(2024)}`, the
  whole history for `beginDate` and `endDate` given as dates. Numbers of any type
  are now sent, a whole float as `2024` instead of `2024.0` (which matched
  nothing in a list), and a date for `beginDate` or `endDate` goes out as
  `dd/mm/yyyy`. A value that cannot be sent, such as NaN or a date for `years`,
  raises a `TypeError`. The filters of the other methods take the same numbers,
  where a single one raised a `TypeError` before.

  **Fetch again what `query` returned for such values**: it holds more rows than
  asked for.
- `update_csv` with `pig_classes="SE"` or, for `poultry`, `price_types="All"`
  fetched the whole history on every run and warned that no rows had come back,
  which was false (since 0.3.0). The API answers `SE` as `Average S + E` and
  `All` as the price types themselves, and the update looked for the names given.
  Both now cost one request over the look-back window, as other values do.
  `All` still brings the whole history when the file holds one price type only.

  The rows of such files are right. But the warning advised leaving the value
  out, and **whoever did should put it back**: run `update_csv` once with
  `price_types="All"` (or `pig_classes` with `SE`) and the file's first date as
  `start`, or on the command line with a `--lookback-days` that reaches back to
  it. Without `All`, retail prices came up to 13 weeks late and their revisions
  were missed; with `E` alone, `Average S + E` stopped.
- When `update_csv` left the EU out of a `pigmeat` file for more than 90 days and
  then asked for it again, the class `Average S + E` kept a hole for good: the
  request that fills such holes named the class as the file does, and the API
  ignores that name. It now asks for `SE`, and `pig_classes="Average S + E"`
  works everywhere. **`pigmeat` files in which the EU has fewer weeks of
  `Average S + E` than of `E`** keep their hole: run `update_csv` once with the
  file's first date as `start`, or on the command line, which does not use
  `--start` for a file that exists, with a `--lookback-days` that reaches back to
  that date.
- `production("dairy", categories=...)` and `update_csv` with `dairy_production`
  never returned the category "Butter, incl. dehydrated butter and ghee, and
  other fats and oils derived from milk; dairy spreads", and said nothing when it
  was named along with others. The API reads the commas in the name as the end of
  a value. When a value of `categories` holds a comma, the client now leaves the
  filter out of the request, which downloads every category, and selects the rows
  itself, also on the command line. A list of names without commas is sent as
  before.

  **Fetch again extracts of dairy production made with that category in
  `categories`**: they lack it. A file kept with `update_csv` gets its history
  with the next update.
- The `query` command turned a plus sign in `--params` into a space, so
  `memberStateCodes=UK,EU+UK` returned the UK only. A plus sign is now kept; type
  a space as it is or as `%20`, also where a copied web address has `+` for it. A
  parameter given twice
  (`memberStateCodes=FR&memberStateCodes=DE`) kept its last value without a
  message; it now ends in an error that shows the form with commas. Fetch again
  what such commands wrote with `--out`. `query` in Python was not affected.
- `datasets("price")`, and `datasets --kind price` on the command line, ended in
  a `KeyError` with a full traceback. Any other `kind` than `prices` and
  `production` now raises a `ValueError` that names the two.
- `update_csv` on a file shorter than the look-back added rows from before the
  file's first date and reported them as new, also when the same command with the
  same `--start` ran twice. The look-back now stops at the first stored date, so
  the second run changes nothing. An earlier `start`, from Python, still
  lengthens the file. The rows such runs added are right; no file has to be
  fetched again.
- `update_csv` with a weekly dataset on the file of its monthly counterpart, or
  the reverse, mixed the two without a message: `poultry` and `poultry_monthly`,
  `beef_cuts` or `pigmeat_cuts` and their monthly versions, `dairy` and
  `raw_milk` have the same columns. So do `beef_production` and
  `dairy_production`, whose measures differ. `update_csv` now raises a
  `ValueError` that says what the file holds, before any request, and
  `new_observations` raises it too.

  **Delete a file that was updated with two datasets and fetch it again.** A
  weekly update of a file that already holds both weekly and monthly prices is
  not refused; a row dated on the first of a month that is not a Monday shows that
  the file holds both.

  `beef_cuts` and `pigmeat_cuts` (the monthly ones too), and
  `cereals_production` and `oilseeds_production`, still cannot be told apart, and
  nothing stops an update that mixes them. Rows with the same date and dimensions
  overwrite each other, and the others stand side by side. The README now says so:
  use one file for each.

## [0.3.0] - 2026-12-24

### Fixed

- A member state that reported later than the look-back window of `update_csv`
  (90 days by default) after the others kept a hole in the file, without a
  warning: the prices between its last stored row and the window were never
  fetched. A stored series of your selection that ends before the window is now
  read again from its own last date, in a separate request narrowed to such
  series; without any, no request is added. A series that ended more than a year
  before the window is not asked for until new rows of it turn up in the window,
  and the log names it.

  **Files that already have such a hole keep it**, as it cannot be seen once
  later rows are stored: run `update_csv` once with a `start` before the hole, or
  on the command line with a `--lookback-days` that reaches back to it.
- A member state added to `member_states` on a later run of `update_csv` got
  only the prices of the look-back window (90 days by default), without a
  warning, so the file held years of France and three months of Germany. The
  same happened to an added product or other filter value. A member state the
  file does not hold is now fetched from the file's first date, and so is a new
  value of a filter that is a column of the file (`products` of `dairy`,
  `categories` of `beef`). The rest of the selection keeps to the look-back
  window, and a `start` you give is still used as it is. Series that come in
  another way (a filter dropped, `product_codes` of `cereals`) still get the
  window only, now with a `UserWarning` that says how to add the earlier rows.

  **Check files whose selection grew.** Rows missed by an earlier version are
  not added on their own, as the file already holds the member state: run
  `update_csv` once with the file's first date as `start`, or on the command
  line with a `--lookback-days` that reaches back to it.
- The tidy shape of `fruit_veg` (`fruit_veg_prices(..., tidy=True)`,
  `prices fruit_veg --tidy`, `update_csv`, `new_observations`) mixed weekly
  and monthly prices in one series with nothing to tell them apart, and kept
  only one of the two when a week and a month began on the same day (in the
  answer for September and October 2025, 327 of 4,016 prices were dropped). It
  now has a `period_type` column (`Week`, `Month`) after `market`, and keeps
  both. The default shape already had the column and keeps its rows.

  **Rebuild stored `fruit_veg` files.** A CSV made by an earlier version has no
  `period_type` column and may lack prices. `update_csv` and
  `new_observations` now stop with a
  `wrapkit.incremental.SchemaChangeError` that says so and leave the file as
  it is: move or delete it, then run `update_csv` again with the first
  `start`.

### Changed

- Require wrapkit 0.11.2 (`wrapkit>=0.11.2,<0.12`), whose `update_frame`
  checks the columns of a CSV that holds only a header. `update_csv` no
  longer empties such a file first: one in the columns the update writes is
  still a first run (so `--start` applies), but one in other columns now
  raises `wrapkit.incremental.SchemaChangeError` and is left as it is, like a
  stored file with rows, instead of being overwritten.

## [0.2.0] - 2026-12-20

The first release on PyPI (`pip install pyagrifood-client`).

### Added

- A "Data and terms" section in the README (replacing "Data source &
  license"): the MIT License covers the code only; the data are © European
  Union under CC BY 4.0 per the Commission's legal notice, with credit and
  changes indicated. `tests/fixtures/NOTICE.md` states where the fixtures
  come from.

### Changed

- The first release on PyPI. Publishing a GitHub release now builds the
  package and uploads it to PyPI as `pyagrifood-client` (Trusted Publishing,
  from the release tag only, after checking that the tag and the package
  versions agree); there is no manual trigger. The docs are published to
  <https://hmorao95.github.io/pyagrifood-client/> from `main`, instead of only
  being built in CI. CI spell-checks `docs/` too. The README installs with
  `pip install pyagrifood-client`, shows the clone-and-`uv sync` steps for
  working on the code, gains a Documentation section, the GitHub release and
  Downloads badges and a note that the project is independent of the
  European Commission.
- The test fixtures are now synthetic: every price, quantity, area, yield,
  weight and trade value from the portal's answers, and the error answers'
  time stamps, were replaced with made-up values from a seeded generator
  (`tests/fixtures/make_synthetic.py`), so the repository holds no portal
  data. The fixtures keep the answers' shape, keys, codes, labels and
  periods; the tests check the new values.
- README "Data and terms": dropped the caveat that the Agri-food Data Portal's
  own legal notice could not be read. The portal's footer links "Legal notice"
  to the Commission's legal notice (checked 20 December 2026), so the CC BY 4.0
  terms the section gives are the portal's own.
- `update_csv` now runs on wrapkit's shared update,
  `wrapkit.incremental.update_frame`, instead of chaining its steps here. What
  it adds, keeps and returns is unchanged, and so are the look-back window, a
  header-only file counting as a first run, and the CLI's status line, but:
  - the first run's file is now sorted by the dataset's dimensions, then
    `date`, as later runs already were (it used to keep the fetch order);
  - a stored file with other columns raises
    `wrapkit.incremental.SchemaChangeError` instead of being merged into a
    mixed file.
- Require wrapkit 0.11 (`wrapkit>=0.11,<0.12`). Every answer the client
  receives is now recorded with its time and hashes, and the client can record
  and replay snapshots; files written through `wrapkit.io.write_frame` are now
  the same bytes on every run and OS (CSV with `\n` line endings).
- Require wrapkit 0.9 (`wrapkit>=0.9,<0.10`).
- Require wrapkit 0.8 (`wrapkit>=0.8,<0.9`).
- `AgrifoodClient` is built on wrapkit's `BaseClient` (`wrapkit.client`),
  which now provides the session, the User-Agent, the timeout, the shared
  throttle and the retries; this needs wrapkit 0.7 (`wrapkit>=0.7,<0.8`). The
  constructor, methods, return values, errors and their messages, the log
  lines, `repr`, the rate limit and the CLI are unchanged; the client still
  keeps no cache. Small differences:
  - the User-Agent names the installed version (`pyagrifood-client/0.2.0`;
    it said `0.1`), and it is added to each request instead of being stored
    in the headers of the session the client creates;
  - a session passed in keeps its own User-Agent, as before, but one that
    carries only the stock `python-requests` User-Agent now sends the
    client's;
  - a transport error is re-raised as the same `requests` exception type,
    without the original chained to it;
  - `session` is a read-only property (it was a plain attribute), and the
    client gains `user_agent`, `base_url` and `retries` attributes, a
    `close()` method and `with` support (closing a session it created, never
    one passed in).
- Require wrapkit 0.7 (`wrapkit>=0.7,<0.8`).
- Require wrapkit 0.6 (`wrapkit>=0.6,<0.7`), whose `write_frame`
  refuses Excel output to a `.xls` name instead of writing an `.xlsx`
  workbook under it.
- Code moved from `core.py` to the standard wrapper layout: `cli.py` (the
  Fire CLI, `main()` and the new console-script entry point `cli()`),
  `client.py` (`AgrifoodClient`, `BASE_URL`, `RATE_LIMIT`), `exceptions.py`
  (`RateLimitError`), `models.py` (`Dataset`, `Measure`, `CodeList`),
  `datasets.py` (`DATASETS`, `MEMBER_STATES`), `query.py`, `frames.py` and
  `incremental.py`; `__version__` is set in `__init__.py`. The console
  script now targets `pyagrifood.cli:cli`. Public imports from `pyagrifood`
  are unchanged. The docs gain Installation and Usage pages, taken from the
  README, and the tests are split into one `test_<module>.py` per module.
- Renamed to `pyagrifood-client` (was `eu-agrifood-api`): the PyPI distribution and the repository (and the console command, where it carried the old name). The import package is unchanged.
- Published to PyPI as `pyagrifood-client`; wrapkit now comes from PyPI
  (`wrapkit>=0.4,<0.5`).
- **Breaking:** Python 3.12 is now the minimum supported version (3.10
  reached end of life in October 2026); 3.10 and 3.11 users keep the last
  release that supports them.
- Lock refreshed; soupsieve 4.x (security fixes).
- The request limit is now stated and enforced: `RATE_LIMIT`, one request
  per second, since the portal has a rate limiting policy but publishes no
  number. `requests_per_second` may only slow the client down: a faster rate
  raises `RateLimitError`, and `None` (the new default) or `0` now means one
  per second instead of turning the throttle off. All clients in a process
  share one budget. The README section "Request limits" says how.
- wrapkit is now pinned at
  [v0.3.1](https://github.com/hmorao95/wrapkit/releases/tag/v0.3.1) (was
  v0.2.10): the shared, limit-bound throttle, and a server's `Retry-After`
  of up to 120 s is waited out in full instead of being cut to 30 s.
- Pre-commit hooks are pinned to commit SHAs, with ruff and codespell at the
  versions in `uv.lock`. New hooks check `pyproject.toml`
  (validate-pyproject), that `uv.lock` is current (uv-lock) and the GitHub
  workflows (zizmor, actionlint, check-github-workflows).
- An `.editorconfig` and a pull-request template are added.
- Every import carries a comment on what the module uses it for, and every
  docstring summary starts with "This module", "This class", "This method" or
  "This function".
- CI also runs the tests on Python 3.13 (a `test` job on 3.12 and 3.13), so
  every Python version the classifiers claim is tested.

### Removed

- **Breaking:** the on-disk response cache is gone. Provider terms restrict
  storing their content, so the wrapper no longer keeps API answers on disk
  by itself. Removed: the `cache_dir` and `cache_ttl_hours` arguments of
  `AgrifoodClient` (and its `cache_dir` attribute; `repr()` now shows the
  timeout) and the `DEFAULT_CACHE_DIR` constant (no longer exported from
  `pyagrifood`). Every call now goes to the API; a repeat of the same request,
  "No results found" answers included, is sent again. The one-request-per-second
  limit (`RATE_LIMIT`, enforced by the shared throttle) still applies to every
  request, so repeated calls now take longer. Old cache folders (by default
  `~/.cache/pyagrifood`) are no longer read and can be deleted by hand.

### Security

- Workflow actions are pinned to commit SHAs, and `actions/checkout` no
  longer leaves the job's GitHub token in the checkout
  (`persist-credentials: false`); no job pushes. The CI workflow's token is
  read-only (`permissions: contents: read`), and in the docs workflow only
  the deploy job may write to Pages.
- Dependabot proposes only releases at least seven days old (`cooldown`);
  security updates are not delayed.
- wrapkit is now required at `>=0.5,<0.6` (was `>=0.4,<0.5`, locked at
  0.4.0), for the security fixes in its 0.4.1. `to_excel` and `--out` with
  an `.xlsx` file wrote text from the API that starts with `=`, in a cell
  or a column name, as a live formula, which ran when the file was opened;
  it is now stored as text. A CLI error outside the expected ones now
  prints its traceback masked like the log and exits 1, instead of
  reaching Python's own handler.

## [0.1.4] - 2026-12-01

### Fixed

- wrapkit is now pinned at
  [v0.2.10](https://github.com/hmorao95/wrapkit/releases/tag/v0.2.10) (was
  v0.2.9): a cached answer whose file time is ahead of the clock is now
  fetched again instead of being served as fresh.
- A filter given but empty (`member_states=[]`, `product_codes=[]`, a
  trade filter of only blank values, or an empty CLI flag) now raises
  `ValueError` instead of being dropped, which returned every row.

## [0.1.3] - 2026-11-18

### Fixed

- On Windows, a clone whose path has non-ASCII characters (such as
  `C:\Users\João\...`) left `pyagrifood` unimportable when `uv sync` built the
  environment on Python 3.10 or 3.11, which read the editable install's `.pth`
  file in the ANSI code page. The development environment now defaults to
  Python 3.12 (`.python-version`), which reads it as UTF-8. CI still runs the
  checks on 3.10. The README gives workarounds for 3.10 and 3.11.

### Security

- wrapkit is now pinned at
  [v0.2.9](https://github.com/hmorao95/wrapkit/releases/tag/v0.2.9) (was
  v0.2.6), which brings these fixes:
  - Cache entries are written through a temp file created exclusively under a
    random name, owner-only on POSIX. Another account that can write the
    cache directory can no longer redirect the write to another file, and two
    writes of the same entry no longer break each other. An entry that is not
    a regular file is ignored.
  - v0.2.9's other fixes mask an API key in more log records and in the
    CLI's one-line error message. The Agri-food API needs no key, so they
    change nothing here.
  - Also from v0.2.7 and v0.2.8:
    - Month bounds written `2024-6`, `06/2024`, `Jun 2024` or `2024.06` now
      cover the whole month; as an `end` they used to stop at the month's
      first day.
    - The SDMX month spelling `2024-M06` now means June 2024. It was read as
      1 January 2024, so an `end` bound kept only that day.
    - A failed TLS certificate check now fails at once. It used to be retried
      four times, about 15 s of waiting, before the same error.
    - A cache lifetime of 0 now always refetches. An entry written a moment
      earlier could still be served when its file time was a hair ahead of
      the clock.
    - `--out ./data.csv` now writes to the current directory, as a path with
      a folder should; it used to land in `outputs/data.csv`.
    - `snake` spells out accents and German letters instead of turning them
      into underscores. The Agri-food API's field names are ASCII, so no
      column is renamed.

## [0.1.2] - 2026-11-04

### Fixed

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
- wrapkit is now pinned at v0.2.6 (was v0.2.1), which brings these fixes:
  - Codes such as `"NA"` (Namibia) stay text when the stored CSV is read back;
    they used to turn blank, so those rows were re-added as duplicates.
  - Stored numbers read back exactly, so on pandas before 3.1 unchanged values
    no longer count as revisions and rewrite the file on every run.
  - A zero-byte stored CSV counts as no prior extract.
  - Comparing a column that goes between missing and a value no longer crashes
    the update.
  - A numeric key matches whether it reads `110` or `110.0`, so a revised row
    replaces the stored one instead of being added next to it.
  - A cache entry left half-written by a crash is fetched again instead of
    raising.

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

[Unreleased]: https://github.com/hmorao95/pyagrifood-client/compare/v0.4.0...HEAD
[0.4.0]: https://github.com/hmorao95/pyagrifood-client/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/hmorao95/pyagrifood-client/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/hmorao95/pyagrifood-client/compare/v0.1.4...v0.2.0
[0.1.4]: https://github.com/hmorao95/pyagrifood-client/compare/v0.1.3...v0.1.4
[0.1.3]: https://github.com/hmorao95/pyagrifood-client/compare/v0.1.2...v0.1.3
[0.1.2]: https://github.com/hmorao95/pyagrifood-client/compare/v0.1.1...v0.1.2
[0.1.1]: https://github.com/hmorao95/pyagrifood-client/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/hmorao95/pyagrifood-client/releases/tag/v0.1.0
