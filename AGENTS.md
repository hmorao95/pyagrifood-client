# Agent guide

Instructions for AI coding agents working in this repository. Human contributors
may find it useful too.

## What this is

`pyagrifood-client` is a small, typed Python wrapper for the API of the
European Commission's Agri-food Data Portal (DG AGRI,
`api.tech.ec.europa.eu/agrifood/api`, keyless JSON): EU weekly and monthly
market prices by product, member state and market stage for cereals, rice,
oilseeds, meat, eggs, dairy, fruit and vegetables, olive oil, wine, sugar and
fertilisers; production volumes; weekly TAXUD trade; and the portal's code
lists. The import package is `pyagrifood`. It mirrors the design of
[`eia-api`](https://github.com/hmorao95/eia-api): one client class
(`AgrifoodClient`), typed pandas DataFrames with an opt-in tidy shape and
polars output, date-range chunking, CSV/Excel/Parquet/JSON export,
incremental CSV updates and a python-fire CLI. There is no response cache.

Layout:

- `src/pyagrifood/`: the package.
  - `__init__.py`: re-exports the public API and holds `__version__`.
  - `__main__.py`: only enables `python -m pyagrifood` (runs `cli.cli`).
  - `cli.py`: the Fire CLI (`_Cli`, `_split`, `_cli_filters`, `main()`) and
    the console-script entry point `cli()`.
  - `client.py`: the `AgrifoodClient` client (a subclass of wrapkit's
    `BaseClient`), the only module that makes HTTP requests, with the error
    texts and the constants (`BASE_URL`, `RATE_LIMIT`).
  - `exceptions.py`: re-exports wrapkit's `RateLimitError`.
  - `models.py`: `Dataset`, `Measure`, `CodeList`.
  - `datasets.py`: `DATASETS`, `MEMBER_STATES`, the trade service and the
    dataset lookup.
  - `query.py`: filter values, member states, date bounds and year chunks.
  - `frames.py`: numbers, dates, the typed series frame and the tidy shape.
  - `incremental.py`: the helpers behind `update_csv` / `new_observations`.
- `tests/`: network-mocked pytest suite, one `test_<module>.py` per module,
  plus `test_live.py` (one test marked `live`). `fakes.py` holds the fake
  Agri-food service and HTTP stubs; `conftest.py` the shared fixtures.
  `tests/fixtures/` holds synthetic answers in the shape of the portal's, one
  file per service path (`cereal/prices` -> `cereal_prices.json`), with
  made-up values written by `tests/fixtures/make_synthetic.py`; keep any new
  fixture synthetic (see below).
- `docs/`: Sphinx site (the Docs workflow builds it; the site deploys to
  GitHub Pages, https://hmorao95.github.io/pyagrifood-client/, from `main`).
- `outputs/`: default destination for CLI extracts (contents gitignored).

Shared plumbing comes from [`wrapkit`](https://github.com/hmorao95/wrapkit),
a PyPI dependency (`wrapkit>=0.11.2,<0.12`): the client base class
(`wrapkit.client.BaseClient`: the session, `close` and `with`, the User-Agent,
the timeout, the throttle and the retries), the package logger, the CLI log
handlers and the `main()` runner, period parsing,
`snake`, the tidy frame and polars conversion, the incremental helpers
(`read_existing`, `select_new`, `upsert`), the file writer and the Fire
helpers. Fix shared bugs there, release it to PyPI, then bump the
requirement here.

What stays here: the dataset registry (`DATASETS`: services, filter names
and their API spellings, tidy dimensions, measures and units, code lists,
how dates reach the API and where a row's `date` comes from), the trade
filters and code lists, price-string and `dd/mm/yyyy` parsing, year chunks
with overlap, the "No results found" and error-body handling, the tidy
mapping (`_to_tidy`) and the CLI commands (dataset filters arrive as Fire
`**kwargs`).

`AgrifoodClient` declares its settings as `BaseClient` class attributes
(`RATE_LIMIT` under the `api.tech.ec.europa.eu` throttle key, the retry
statuses 429/502/503/504 with a 2 s back-off, `force_user_agent = False` so a
caller's session keeps its own User-Agent) and overrides two documented hooks:
`_check` (the short error messages; "No results found" passes) and
`_repr_fields` (`repr` shows `timeout` and `chunk_years`). The client never
passes a `cache_dir`, so wrapkit's opt-in cache stays off.

## Setup

```bash
uv sync
uv run pyagrifood-client --help
```

No API key is needed.

## Quality gate (must pass before every commit)

CI runs exactly these; run them locally first:

```bash
uv run ruff check .
uv run ruff format --check .
uv run codespell src tests docs README.md CHANGELOG.md
uv run deptry src
uv run interrogate -c pyproject.toml src tests         # docstring coverage >= 95%
uv run mypy                                             # strict
uv run ty check
uv run pytest                                           # also checks pyproject == CITATION
uv run --group docs sphinx-build -W --keep-going -b html docs docs/_build/html
```

`uv run pytest` also enforces test coverage >= 95% (`fail_under` in
`[tool.coverage.report]`). CI runs the checks on Python 3.12, the supported
floor, and the tests on 3.12 and 3.13. The docs build (warnings are errors)
runs in `.github/workflows/docs.yml`; the site deploys to GitHub Pages
(https://hmorao95.github.io/pyagrifood-client/) from `main`.

`uv run pytest -m live` runs one smoke test against the real API; CI does not.

Do not weaken the gate to make it pass. Fix the code, or if a rule is genuinely
wrong for a case, add a narrowly-scoped ignore with a comment explaining why.

`uvx pre-commit run --all-files` runs the hooks in `.pre-commit-config.yaml`
(install them once with `uvx pre-commit install`). Besides the file checks,
ruff, codespell, mypy and ty, they check `pyproject.toml`
(validate-pyproject), that `uv.lock` matches it (uv-lock), and the workflows
(zizmor, actionlint, check-github-workflows). mypy and ty run through
`uv run`, at the locked versions; every other hook is pinned to a commit SHA.
Update them with `uvx pre-commit autoupdate --freeze`, then set ruff and
codespell back to the versions in `uv.lock` if it moved them past those.

`.python-version` pins the local environment to Python 3.12, the supported
floor; CI's quality job sets `UV_PYTHON` to the same version.

## The API, as found

- The OpenAPI spec is at `https://api.tech.ec.europa.eu/agrifood/v3/api-docs`
  (also `.yaml`); the portal's guide is at
  `agridata.ec.europa.eu/extensions/DataPortal/API_Documentation.html`. The
  old `ec.europa.eu/agrifood/api` addresses redirect to the new domain.
- Answers are bare JSON lists (records, or plain strings for most code
  lists); there is no paging. A query matching nothing is an HTTP 404 with
  an `APIError` body ("No results found for the selected parameter(s)"):
  `_request` returns `None`. An unknown service is a different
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
- Prices are strings: `"€680.03"`, `"€137,79"` (cereals: decimal comma),
  `"€,00"`, `"638.7976"` (sugar), or numbers (fertiliser), sometimes `null`.
  Values are euros even where `unit` says "national currency".
- `fruitAndVegetable/pricesSupplyChain` answers weekly and monthly prices of
  the same series in one list, told apart by `periodType` (`Week`, `Month`;
  the spec also names `Third` and `Year`). Both can start on the same day, so
  `period_type` is a dimension of the tidy `fruit_veg` shape. No parameter
  selects one of them.
- `months` and `weeks` count in each service's own (marketing) year; some
  services take `years`, others `marketingYears` (`yyyy/yyyy`, pigmeat and
  eggs a plain year). Filters by code (`productCodes`) come back as names
  (`productName`), and pig class `SE` as `Average S + E`, which the filter does
  not know (`_ANSWERED`, `_SPELLINGS`). Commas separate several values, so a
  value containing a comma cannot be sent: `CodeList(commas=True)` marks a list
  that has one, and the client then selects the rows itself.
- According to the API's description, `sheepAndGoat/production` takes English
  month names in `months`; the others take numbers.
- The TAXUD trade services are slow (a code list took 18 s).

Keep live exploration small and polite: a few filtered requests, one at a
time.

## Conventions

- **Docstrings**: Google style with typed `Args:` / `Returns:` / `Raises:`;
  `interrogate` and the ruff `D`/`DOC` rules enforce this.
- **Typing**: `mypy --strict` and `ty` must pass; annotate everything.
- **Exceptions**: assign the message to a `msg` variable, then `raise` (ruff `EM`).
- **HTTP**: every request goes through the single `AgrifoodClient._request`
  choke point, which sends it with `BaseClient._send` (throttle, retries,
  the DEBUG request line, `_check`'s error messages). Tests mock
  that method (or put a fake session underneath); never hit the network in the
  default test run.
- **No caching**: the client never stores API answers on disk (provider terms
  restrict storing their content); do not add a response cache back.
- **New datasets**: add a `Dataset` to `_DATASET_LIST` (filters, dims,
  measures, code lists, `period` and `dates`), a fixture named after the
  service path, and tests; a shortcut method only for a main sector series.
- **Imports**: this package never imports fire directly; wrapkit's CLI helpers
  import it lazily.

## Tests

- Feed the fake service in `tests/fakes.py` (`FakeAgrifood.request`,
  which reads the fixture for a service path, or an override in
  `fake.tables`, and applies the member-state, year and containment date
  filters) by monkeypatching `AgrifoodClient._request` (the `client`
  fixture), or pass a `FakeSession`.
- New fixtures: copy the shape of a live answer, cut to a few rows, add the
  file's value fields to `RANGES` in `tests/fixtures/make_synthetic.py` and
  run it (`uv run python tests/fixtures/make_synthetic.py`), so no portal
  value is committed; then update the tests that check values.
- CLI tests drive fire directly: `fire.Fire(cli._Cli, command=[...])`.
- Add tests for every new behavior; keep coverage healthy.

## Citation and data terms

Keep `CITATION.cff` and the README citation in step with each release (the
author e-mail is the GitHub no-reply address), and keep the README "Data and
terms" section true: the MIT License covers the code only, the European
Commission's reuse terms and credit line are stated, and nothing that DG AGRI's
terms forbid redistributing is committed or shipped in the package. The
fixtures in `tests/fixtures/` are synthetic and hold no portal data, as
`tests/fixtures/NOTICE.md` says; update it when you add or replace one.

## Writing for human readers

- Code comments, docstrings, docs, changelog entries, commit messages and PR
  descriptions are read later by someone who was not in the session that
  wrote them. Write for that person.
- Describe the final code and what you verified, not what you tried. Start
  with the behaviour a user sees, or the problem being fixed, then the
  implementation. Name functions, files and parameters as they are spelled
  in the code.
- Leave out rejected approaches, intermediate edits, the tools and local
  commands you used, branch or draft status and the history of the session,
  unless the reader needs them to understand the change.
- A PR description says what changed and why. It does not list the checks CI
  runs; it does mention what a reviewer cannot see from CI, such as a run
  against the live service or a decision about the data terms.
- Keep existing comments that are still useful; change them only when the
  change makes them wrong.
- Before you finish, reread each text you changed as a reader who has none of
  the session's context.

## Code review

- Review thoroughly: report bugs, regressions, missing or weak tests, unclear
  code, needless complexity and anything that departs from this guide.
- Number the findings and order them from most to least severe. Give the file
  and line for each, and say whether it blocks the merge.
- Review the change itself: leave pre-existing problems in code it does not
  touch out of the review, and do not hold human authors to rules meant only
  for agents (committing as the repo owner, for example).

## Git and releases

- Work on a branch (`feature/…`, `fix/…`, `chore/…`), open a PR, and squash-merge
  once CI is green.
- **Commit as the repo owner.** Do not skip hooks or bypass signing.
- **Releasing** (SemVer): move the `[Unreleased]` changelog items under a new
  version; bump the version in `pyproject.toml`, `CITATION.cff`,
  `__version__` in `src/pyagrifood/__init__.py`, the README citation and
  `uv.lock` (`uv lock`); commit, push, wait for CI; then
  `git tag -a vX.Y.Z` and `gh release create vX.Y.Z`.
- A published GitHub release publishes to PyPI as `pyagrifood-client`:
  `.github/workflows/publish.yml` (uv build + `uv publish` via PyPI Trusted
  Publishing, no token) runs on `release: published`, from the release tag, and
  first checks that the tag, `pyproject`, `CITATION` and `__version__` versions
  agree. It needs the `pypi` environment and the PyPI trusted publisher.
