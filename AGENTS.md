# Agent guide

Instructions for AI coding agents working in this repository. Human contributors
may find it useful too.

## What this is

`eu-agrifood-api` is a small, typed Python wrapper for the API of the
European Commission's Agri-food Data Portal (DG AGRI,
`api.tech.ec.europa.eu/agrifood/api`, keyless JSON): EU weekly and monthly
market prices by product, member state and market stage for cereals, rice,
oilseeds, meat, eggs, dairy, fruit and vegetables, olive oil, wine, sugar and
fertilisers; production volumes; weekly TAXUD trade; and the portal's code
lists. The import package is `pyagrifood`. It mirrors the design of
[`eia-api`](https://github.com/hmorao95/eia-api): one client class
(`AgrifoodClient`), typed pandas DataFrames with an opt-in tidy shape and
polars output, date-range chunking, CSV/Excel/Parquet/JSON export,
incremental CSV updates, an on-disk cache and a python-fire CLI.

Layout:

- `src/pyagrifood/`: the package (`core.py` is the whole implementation;
  `__init__.py` re-exports; `__main__.py` enables `python -m`).
- `tests/`: network-mocked pytest suite, plus one test marked `live`;
  `tests/fixtures/` holds small answers trimmed from the live API, one file
  per service path (`cereal/prices` -> `cereal_prices.json`).
- `docs/`: Sphinx site (the Docs workflow builds it; Pages deploys only once
  the repo is public).
- `outputs/`: default destination for CLI extracts (contents gitignored).

Shared plumbing comes from [`wrapkit`](https://github.com/hmorao95/wrapkit),
pinned by git tag in `pyproject.toml`: the package logger, the CLI log
handlers and the `main()` runner, the `DEFAULT_CACHE_DIR` sentinel and the
disk cache, retries and the throttle, the User-Agent, period parsing,
`snake`, the tidy frame and polars conversion, the incremental helpers
(`read_existing`, `select_new`, `upsert`), the file writer and the Fire
helpers. Fix shared bugs there, release a tag, then bump the pin here.

What stays here: the dataset registry (`DATASETS`: services, filter names
and their API spellings, tidy dimensions, measures and units, code lists,
how dates reach the API and where a row's `date` comes from), the trade
filters and code lists, price-string and `dd/mm/yyyy` parsing, year chunks
with overlap, the "No results found" and error-body handling, the tidy
mapping (`_to_tidy`) and the CLI commands (dataset filters arrive as Fire
`**kwargs`).

## Setup

```bash
uv sync
uv run eu-agrifood-api --help
```

No API key is needed.

## Quality gate (must pass before every commit)

CI runs exactly these; run them locally first:

```bash
uv run ruff check .
uv run ruff format --check .
uv run codespell src tests README.md CHANGELOG.md
uv run deptry src
uv run interrogate -c pyproject.toml src tests         # docstring coverage >= 95%
uv run mypy                                             # strict
uv run ty check
uv run pytest                                           # also checks pyproject == CITATION
uv run --group docs sphinx-build -W --keep-going -b html docs docs/_build/html
```

`uv run pytest` also enforces test coverage >= 95% (`fail_under` in
`[tool.coverage.report]`). CI runs the checks on Python 3.10 and the docs
build on 3.12.

`uv run pytest -m live` runs one smoke test against the real API; CI does not.

Do not weaken the gate to make it pass. Fix the code, or if a rule is genuinely
wrong for a case, add a narrowly-scoped ignore with a comment explaining why.

`.python-version` pins the local environment to Python 3.12, the oldest version
that reads `.pth` files as UTF-8. On Windows, 3.10 and 3.11 read them in the
ANSI code page, so the editable install breaks when the clone's path has
non-ASCII characters and `import pyagrifood` fails. The supported floor is
still 3.10: CI runs the checks there by setting `UV_PYTHON` for the job. Keep
that variable. A `--python` flag on `uv sync` alone does not hold, because the
next `uv run` reads `.python-version` and rebuilds `.venv` on 3.12.

To test 3.10 or 3.11 locally, use a separate environment with `src` on the
path, e.g.
`UV_PROJECT_ENVIRONMENT=$LOCALAPPDATA/Temp/eu-agrifood-api310 PYTHONPATH=src uv run -p 3.10 pytest`.

## The API, as found

- The OpenAPI spec is at `https://api.tech.ec.europa.eu/agrifood/v3/api-docs`
  (also `.yaml`); the portal's guide is at
  `agridata.ec.europa.eu/extensions/DataPortal/API_Documentation.html`. The
  old `ec.europa.eu/agrifood/api` addresses redirect to the new domain.
- Answers are bare JSON lists (records, or plain strings for most code
  lists); there is no paging. A query matching nothing is an HTTP 404 with
  an `APIError` body ("No results found for the selected parameter(s)"):
  `_request` returns (and caches) `None`. An unknown service is a different
  404 (`"message": "Runtime Error"`, `"description": "No matching resource
  ..."`), which is an error.
- Malformed parameters (ISO dates, `marketingYears=2024`) are HTTP 500 with a
  `technicalErrorMessage`; the gateway also answers 500 ("Address endpoint
  ... SUSPENDED") when the backend is down. 500 is not retried on purpose.
  Unknown parameters are ignored.
- `beginDate`/`endDate` are `dd/mm/yyyy` and return only rows whose whole
  period lies inside the range, hence the month of overlap between year
  chunks (`_rows`). Some services publish the New Year week twice (week 53
  and week 1, same price); the tidy shape keeps one.
- Prices are strings: `"€673.74"`, `"€266,86"` (cereals: decimal comma),
  `"€,00"`, `"528.9824"` (sugar), or numbers (fertiliser), sometimes `null`.
  Values are euros even where `unit` says "national currency".
- `months` and `weeks` count in each service's own (marketing) year; some
  services take `years`, others `marketingYears` (`yyyy/yyyy`, pigmeat and
  eggs a plain year). Filters by code (`productCodes`) come back as names
  (`productName`). Commas separate several values, so a value containing a
  comma cannot be sent.
- The TAXUD trade services are slow (a code list took 18 s).

Keep live exploration small and polite: a few filtered requests, one at a
time.

## Conventions

- **Docstrings**: Google style with typed `Args:` / `Returns:` / `Raises:`;
  `interrogate` and the ruff `D`/`DOC` rules enforce this.
- **Typing**: `mypy --strict` and `ty` must pass; annotate everything.
- **Exceptions**: assign the message to a `msg` variable, then `raise` (ruff `EM`).
- **HTTP**: every request goes through the single `AgrifoodClient._request`
  choke point, which handles caching, retries and error messages. Tests mock
  that method (or put a fake session underneath); never hit the network in the
  default test run.
- **Cache**: `cache_dir` defaults to the `DEFAULT_CACHE_DIR` sentinel, which
  the constructor resolves to `~/.cache/pyagrifood`; `cache_dir=None` (or `""`)
  means no on-disk cache. Never resolve the home directory at import.
- **New datasets**: add a `Dataset` to `_DATASET_LIST` (filters, dims,
  measures, code lists, `period` and `dates`), a fixture named after the
  service path, and tests; a shortcut method only for a main sector series.
- **Imports**: this package never imports fire directly; wrapkit's CLI helpers
  import it lazily.

## Tests

- `tests/conftest.py` points `Path.home` at a temporary directory for every
  test (autouse `fake_home`), so no test touches the real `~/.cache`.
- Feed the fake service in `tests/test_pyagrifood.py` (`FakeAgrifood.request`,
  which reads the fixture for a service path, or an override in
  `fake.tables`, and applies the member-state, year and containment date
  filters) by monkeypatching `AgrifoodClient._request` (the `client`
  fixture), or pass a `FakeSession`.
- New fixtures: trim live answers to a few rows; keep them small.
- CLI tests drive fire directly: `fire.Fire(core._Cli, command=[...])`.
- Add tests for every new behavior; keep coverage healthy.

## Git and releases

- Work on a branch (`feature/…`, `fix/…`, `chore/…`), open a PR, and squash-merge
  once CI is green.
- **Commit as the repo owner.** Do not skip hooks or bypass signing.
- **Releasing** (SemVer): move the `[Unreleased]` changelog items under a new
  version; bump the version in `pyproject.toml`, `CITATION.cff`, the README
  citation and `uv.lock` (`uv lock`); commit, push, wait for CI; then
  `git tag -a vX.Y.Z` and `gh release create vX.Y.Z`.
- Releases are GitHub releases only: the package is not on PyPI (it depends on
  wrapkit by git tag), so a GitHub release does **not** publish anywhere.
  `.github/workflows/publish.yml` runs only by hand.
