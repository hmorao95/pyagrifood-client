"""
This module is the client for the European Commission's Agri-food Data Portal API.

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
    decimal point (``"€680.03"``) or a decimal comma (``"€137,79"``), or a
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
CSV current (:meth:`~AgrifoodClient.update_csv`). Every call goes to the API;
nothing is stored on disk unless you export it.

This module is the only one that makes HTTP requests. The dataset catalogue,
the filters and dates, the DataFrame helpers and the incremental helpers live
in :mod:`pyagrifood.datasets`, :mod:`pyagrifood.query`,
:mod:`pyagrifood.frames` and :mod:`pyagrifood.incremental`; the command line
is in :mod:`pyagrifood.cli`.

Data source (no API key needed):
    https://agridata.ec.europa.eu/

Example:
    >>> from pyagrifood import AgrifoodClient
    >>> client = AgrifoodClient()
    >>> client.cereal_prices("2024", "2025", member_states="FR", tidy=True)
    >>> client.prices("pigmeat", "2024-06", member_states=["ES", "DE"], pig_classes="E")
    >>> client.production("cereals", "2020", "2024", crops="Barley")

Command line:
    pyagrifood-client datasets
    pyagrifood-client prices cereals --start 2024 --member-states FR --product-codes BLTPAN --tidy
    pyagrifood-client update-csv pigs.csv pigmeat --member-states ES --start 2015
"""

from __future__ import annotations  # For postponed evaluation of annotations

import re  # For the no-data message and service path checks
from collections.abc import Iterator  # For filters given as iterators
from pathlib import Path  # For the output file paths
from typing import (
    TYPE_CHECKING,  # For imports needed only by the type checker
    Any,  # For the decoded JSON values
    Literal,  # For the as_polars overload flags
    overload,  # For the pandas or polars return overloads
    override,  # For marking the BaseClient hooks
)

import pandas as pd  # For the result frames and the chunk overlap
from wrapkit.client import BaseClient  # For the shared HTTP client base
from wrapkit.frames import as_polars as _to_polars  # For converting results to polars
from wrapkit.http import RateLimit, RetryPolicy  # For the request limit and retry rules
from wrapkit.incremental import (
    read_existing,  # For reading an earlier extract
    select_new,  # For finding new and revised rows
    update_frame,  # For the shared CSV update
)
from wrapkit.io import write_frame  # For writing frames to files
from wrapkit.log import package_logger  # For the package logger

from pyagrifood.datasets import (
    _TRADE_CODES,  # For the trade code lists
    _TRADE_FILTERS,  # For the trade filter names
    _TRADE_FLOWS,  # For checking the trade flow
    _TRADE_VALUES,  # For the trade value columns
    DATASETS,  # For the dataset registry
    MEMBER_STATES,  # For the member-state listing
    _dataset,  # For looking up a dataset
    _spelled,  # For filter values as a service spells them
)
from pyagrifood.frames import (
    _frame,  # For building frames from answers
    _integers,  # For whole-number columns as Int64
    _series_frame,  # For typing the series rows
    _to_tidy,  # For the tidy output shape
)
from pyagrifood.incremental import (
    _absent,  # For filter values without any row
    _asked,  # For the filter values an update names
    _begins_after,  # For dropping rows a later chunk fetches
    _check_dims,  # For refusing an extract made by an older version
    _check_frequency,  # For keeping weekly and monthly prices apart
    _check_measures,  # For keeping beef and dairy production apart
    _held,  # For the filter values an extract holds
    _is_every,  # For a filter value that asks for everything
    _last_stored_date,  # For the last date in a stored CSV
    _late_filters,  # For asking for late series alone
    _late_series,  # For stored series that end before the look-back window
    _quiet,  # For late series without newer rows
    _some,  # For naming a few series in the log
    _split_added,  # For telling added filter values from stored ones
    _split_ended,  # For leaving out series that ended long ago
    _values,  # For narrowing filter values
    _warn_new_series,  # For warning about series without their history
)
from pyagrifood.query import (
    _api_date,  # For the dates the API expects
    _as_list,  # For filter values as lists
    _bounds,  # For the inclusive date bounds
    _filter,  # For checking a filter value
    _find,  # For finding a name that may hold commas
    _member_states,  # For normalising member-state codes
    _year_chunks,  # For splitting a range into year chunks
)

if TYPE_CHECKING:
    # Imported only for type checking; these names are used purely in annotations.
    import datetime as dt  # For the date bound type alias
    from collections.abc import (
        Iterable,  # For the filter values type alias
        Mapping,  # For the parameter mapping type hints
        Sequence,  # For the query pair type hints
    )

    import polars as pl  # For the polars return type hints
    import requests  # For the response type hints
    from wrapkit.io import FrameFormat  # For the file format type hint

    #: A filter value: one code or several.
    type Values = str | int | Iterable[str | int] | None

    #: A period bound: a label (``2024``, ``2024-Q2``, ``2024-06``, a day) or a date.
    type Bound = str | int | dt.date | None
    from pyagrifood.models import Dataset  # For the dataset type hint


# Package name, also the logger name.
_PACKAGE = "pyagrifood"

# Distribution name, for the polars install hint.
_DIST = "pyagrifood-client"

#: Root of the Agri-food Data Portal API (the ``api.tech.ec.europa.eu`` domain;
#: the older ``ec.europa.eu/agrifood/api`` addresses redirect there).
BASE_URL = "https://api.tech.ec.europa.eu/agrifood/api"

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

# Retries with exponential back-off from 2 s; the ``max_retries`` argument sets
# their number.
_RETRY_POLICY = RetryPolicy(statuses=_RETRY_STATUSES, backoff=2.0)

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


def _error_text(resp: requests.Response) -> str:
    """
    This function extracts a short message from an error answer.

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
    This function tells the "nothing matched" 404 from other errors.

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
    This function validates a service path and strips slashes and a leading ``api/``.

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
class AgrifoodClient(BaseClient):  # ruff: ignore[too-many-public-methods] - one price shortcut per sector
    """
    This class is the client for the European Commission's Agri-food Data Portal API.

    One instance lists the datasets, member states and code lists and pulls
    prices, production and weekly trade into typed DataFrames, fetching long
    date ranges in calendar-year chunks. Retries and a request throttle are
    handled internally; every call goes to the API and no answer is stored on
    disk. No API key is needed. The session, User-Agent, timeout, throttle and
    retries come from :class:`wrapkit.client.BaseClient`.

    Args:
        timeout (float): Per-request timeout in seconds; the trade services
            can take half a minute.
        requests_per_second (float | None): Network requests per second.
            ``None`` or ``0`` means the limit,
            :data:`RATE_LIMIT` (one per second); a slower rate is allowed, a
            faster one raises :class:`RateLimitError`. The throttle cannot be
            turned off.
        max_retries (int): Retries after a 429/502/503/504 answer or a
            dropped connection, with exponential back-off.
        chunk_years (int): Calendar years per request for date ranges.
        session (requests.Session | None): Optional pre-configured session.
            A session given with its own User-Agent keeps it.
    """

    distribution = _DIST
    project_url = "https://github.com/hmorao95/pyagrifood-client"
    default_base_url = BASE_URL
    default_timeout = 120.0
    rate_limit = RATE_LIMIT
    throttle_key = _RATE_KEY
    retry_policy = _RETRY_POLICY
    logger = _log
    # A session passed in with its own User-Agent keeps it, as it always has;
    # the client's User-Agent replaces only the stock ``python-requests`` one.
    force_user_agent = False
    # Answers are decoded as requests decides (their charset, else a guess),
    # as before.
    response_encoding = None

    def __init__(
        self,
        timeout: float = 120.0,
        requests_per_second: float | None = None,
        max_retries: int = 4,
        chunk_years: int = 1,
        session: requests.Session | None = None,
    ) -> None:
        """
        This method initialises the client; performs no network access.

        Args:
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
        self.chunk_years = chunk_years
        # BaseClient owns the session (closed by close() and ``with`` when it
        # created it), the User-Agent and the throttle: one per host, shared
        # by every client in the process, gating every attempt.
        super().__init__(
            timeout=timeout,
            session=session,
            requests_per_second=requests_per_second,
            max_retries=max_retries,
        )

    @override
    def _repr_fields(self) -> dict[str, object]:
        """
        This method returns what ``repr`` shows: ``AgrifoodClient(timeout=..., chunk_years=...)``.

        Returns:
            dict[str, object]: ``timeout`` (BaseClient's field), then
            ``chunk_years``.
        """
        return {**super()._repr_fields(), "chunk_years": self.chunk_years}

    # ------------------------------------------------------------------ #
    # HTTP
    # ------------------------------------------------------------------ #
    @override
    def _check(self, resp: requests.Response, label: str) -> None:
        """
        This method turns an HTTP error into a short message; "No results found" passes.

        The "No results found" 404 is not an error: :meth:`_request` reads it
        as an empty answer.

        Args:
            resp (requests.Response): The answer.
            label (str): The service path.

        Raises:
            RuntimeError: If the API answers with an HTTP error.
        """
        if resp.status_code < 400:  # ruff: ignore[magic-value-comparison] - HTTP error statuses
            return
        try:
            body = resp.json()
        except ValueError:
            body = None
        if _is_no_data(resp.status_code, body):
            return
        msg = (
            f"Agri-food API error (HTTP {resp.status_code}) for {label}: "
            f"{_error_text(resp)}"
        )
        raise RuntimeError(msg)

    def _request(
        self, endpoint: str, params: Sequence[tuple[str, str]] = ()
    ) -> list[Any] | None:
        """
        This method performs one GET below :data:`BASE_URL` and returns the decoded JSON list.

        Calls the API (retrying 429/502/503/504 answers and dropped
        connections) and turns an HTTP error into a short message. Nothing is
        stored on disk. The "No results found" 404 is not an error: it comes
        back as ``None``.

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
        # BaseClient's _send throttles, retries, logs the request line and
        # runs _check, which raises for an HTTP error.
        resp = self._send("GET", endpoint, params=list(params), label=endpoint)
        try:
            body = resp.json()
        except ValueError:
            body = None
        payload: list[Any] | None
        if _is_no_data(resp.status_code, body):
            payload = None
        elif isinstance(body, list):
            payload = body
        else:
            msg = f"Unexpected answer for {endpoint}: {(resp.text or '')[:200]}"
            raise RuntimeError(msg)
        return payload

    def query(
        self, endpoint: str, params: Mapping[str, object] | None = None
    ) -> pd.DataFrame:
        """
        This method reads any service into a DataFrame.

        For the services without a dedicated method: ``organic/prices``,
        ``oliveOil/production`` (``granularity`` is required),
        ``rice/production``, ``sugar/production``, ``cmefIndicators/values``,
        ``indicators/pmef/values``, and every code list. Several values are
        separated by commas. The API's dates are ``dd/mm/yyyy``: a ``date`` or
        ``Timestamp`` is sent that way, a text as it is. Columns come back in
        snake_case and values as the API sends them; a list of plain values
        becomes one ``value`` column.

        Args:
            endpoint (str): The service path, e.g. ``"organic/prices"``.
            params (Mapping[str, object] | None): Parameters such as
                ``{"years": 2024, "memberStateCodes": ["FR", "DE"]}``:
                text and numbers (NumPy's too), one or several, and dates for
                ``beginDate`` and ``endDate``. ``None`` values are skipped; any
                other value raises ``TypeError``.

        Returns:
            pd.DataFrame: The rows (empty when nothing matched).
        """
        name = _endpoint(endpoint)
        pairs = [
            (str(k), ",".join(_as_list(_values(v, str(k)))))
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
        This method lists the price and production datasets with their filters.

        Args:
            kind (str | None): ``prices`` or ``production`` to list only that
                kind.

        Returns:
            pd.DataFrame: ``key``, ``kind``, ``sector``, ``endpoint``,
            ``title``, ``frequency``, ``filters`` and ``code_lists`` (both
            comma-separated); ``member_states`` says whether the dataset
            takes member-state codes.

        Raises:
            ValueError: For another ``kind``.
        """
        if kind not in {None, "prices", "production"}:
            msg = f"Unknown kind {kind!r}: use prices or production."
            raise ValueError(msg)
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
        This method lists the member-state codes the API uses.

        Returns:
            pd.DataFrame: ``code`` and ``name``; Greece is ``EL`` and the
            United Kingdom, with rows up to 1 February 2020, ``UK`` (``GR`` and
            ``GB`` are accepted as filters too), and ``EU``/``EU+UK`` are
            aggregates.
        """
        return pd.DataFrame(
            {"code": list(MEMBER_STATES), "name": list(MEMBER_STATES.values())}
        ).astype("string")

    def codes(self, dataset: str, name: str | None = None) -> pd.DataFrame:
        """
        This method lists the values a dataset's filter accepts, from the portal's code lists.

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
        This method translates member states and filters into API parameters.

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
                params.append((api, ",".join(_spelled(spec, name, values))))
        return params

    def _rows(
        self,
        spec: Dataset,
        params: list[tuple[str, str]],
        bounds: tuple[pd.Timestamp, pd.Timestamp] | None,
    ) -> list[dict[str, Any]]:
        """
        This method fetches a dataset's rows, chunking a date range by calendar years.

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
        This method fetches a price or production series into a typed frame.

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
        # Values that the API cannot be asked for: {column: text that names them}.
        chosen: dict[str, str] = {}
        for name, codes in spec.codes:
            if codes.commas and name in options:
                options[name] = values = _filter(options[name], name)
                if any(re.search(r"[,;]", v) for v in values):
                    chosen[codes.column] = ",".join(values)
                    del options[name]
        params = self._params(spec, member_states, options)
        rows = (
            self._rows(spec, params, bounds)
            if spec.period == "dates"
            else list(self._request(spec.endpoint, params) or [])
        )
        frame = _series_frame(rows, spec)
        for column, text in chosen.items():
            wanted = [v for v in frame[column].dropna().unique() if _find(v, text)]
            frame = frame[frame[column].isin(wanted)].reset_index(drop=True)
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
        This method fetches a price series: any price dataset of :data:`DATASETS`.

        ``start`` and ``end`` bound the observation periods, both inclusive:
        a weekly price is returned when its whole week lies inside, so
        ``end="2024"`` stops at the last week that ends by 31 December. No
        ``end`` means today; with no ``start`` either, the whole history (or
        what the period filters select) is fetched. A day is written
        ``2024-06-15``; one that can be read two ways (``05/06/2024``) raises
        ``ValueError``. The filters are the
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
        This method fetches production volumes for a sector.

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
                ``months`` (1 to 12; for ``sheep_goat`` also English names).
                A category of ``dairy`` may hold commas; the rows are then
                selected here, since the API cannot be asked for it.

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
        This method fetches weekly extra-EU trade from customs (TAXUD) data.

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
        This method runs :meth:`prices` for a shortcut, leaving out the filters not given.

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
        This method fetches weekly cereal prices (EUR/t) by product, market and stage.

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
        This method fetches weekly rice prices (EUR/t) by stage, type and variety.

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
        This method fetches weekly oilseed, meal and oil prices (EUR/t).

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
        This method fetches weekly beef carcass prices (EUR/100 kg) by category and grade.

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
        This method fetches weekly pig carcass prices (EUR/100 kg) and piglet prices.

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
        This method fetches weekly poultry prices (EUR/100 kg).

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
        This method fetches weekly egg prices (EUR/100 kg) by farming method.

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
        This method fetches weekly heavy and light lamb carcass prices (EUR/100 kg).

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
        This method fetches weekly dairy product prices (EUR/100 kg).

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
        This method fetches monthly raw milk prices paid to producers (EUR/100 kg).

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
        This method fetches fruit and vegetable prices along the supply chain.

        Rows name the variety (which includes the product, as in
        ``Tomatoes - Cherry/Special``), the stage (``Farmgate price``,
        ``Ex-packaging station price``, ...) and the market. The service
        answers weekly and monthly prices together: ``period_type``
        (``Week``, ``Month``) tells them apart in both shapes, so filter on it
        before reading a series.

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
        This method fetches weekly olive oil prices (EUR/100 kg) by category and market.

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
        This method fetches weekly wine prices (EUR/hl) by description.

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
        This method fetches monthly white sugar prices (EUR/t) by region and contract type.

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
        This method fetches monthly EU average fertiliser prices (EUR/t).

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
        This method runs :meth:`prices` or :meth:`production` for a pandas result.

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
        This method fetches a dataset and writes the result.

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
        This method fetches a dataset and writes a CSV.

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
        This method fetches a dataset and writes an Excel workbook (sheet ``data``).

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
        This method fetches a dataset and writes a Parquet file.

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
        This method fetches a dataset and writes JSON records (ISO dates).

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
        This method fetches only the tidy rows missing from an already-extracted set.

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

        Raises:
            SchemaChangeError: If ``existing`` lacks one of the dataset's
                dimensions (an extract made by an older version).
            ValueError: If ``existing`` holds weekly prices and ``dataset`` is
                its monthly counterpart, or the reverse, or if it holds
                measures that ``dataset`` does not have.
        """  # ruff: ignore[extraneous-docstring-exception] - raised by the helpers
        spec = _dataset(dataset)
        keys = ["date", *spec.dims]
        fresh = self._fetch(spec.key, {**kwargs, "tidy": True})
        prior = read_existing(existing, fresh, ["value"])
        source = str(existing) if isinstance(existing, (str, Path)) else "The extract"
        _check_dims(prior.columns, spec, source)
        _check_frequency(prior["date"], spec, source)
        _check_measures(prior, spec, source)
        new = select_new(
            fresh, prior, keys, ["value", "unit"], include_revisions=include_revisions
        )
        _log.info(
            "%s: %d new/revised rows versus the existing extract", spec.key, len(new)
        )
        return new

    def _fetch_late(
        self,
        spec: Dataset,
        stored: pd.DataFrame,
        recent: pd.DataFrame,
        options: dict[str, Any],
        start: pd.Timestamp,
    ) -> list[pd.DataFrame]:
        """
        This method re-reads the stored series that end before the look-back window.

        They are asked for together, from the earliest of their last dates, so
        no hole is left between their last stored rows and the window. One that
        ended more than a year before the window is left alone unless the
        window has rows of it.

        Args:
            spec (Dataset): The dataset.
            stored (pd.DataFrame): The rows of the file, read as text.
            recent (pd.DataFrame): The rows fetched for the window.
            options (dict[str, Any]): Arguments of the dataset's method,
                without ``start`` and without values the file does not hold.
            start (pd.Timestamp): The first day of the window.

        Returns:
            list[pd.DataFrame]: The tidy rows; no frame when no series is late.
        """
        asked = _asked(spec, options, _held(stored, spec))
        late, ended = _split_ended(
            _late_series(stored, spec, asked, start), recent, spec.dims, start
        )
        if ended:
            _log.info(
                "%s: %d series ended more than a year before %s and are not asked "
                "for (%s). A start before their last date asks for them",
                spec.key,
                len(ended),
                start.date(),
                _some(ended),
            )
        if late.empty:
            return []
        since = str(late["date"].min().date())
        _log.info(
            "%s: %d series end before %s: fetching them from %s on",
            spec.key,
            len(late),
            start.date(),
            since,
        )
        narrowed = _late_filters(late, spec, asked)
        found = self._fetch(spec.key, {**options, **narrowed, "start": since})
        if quiet := _quiet(late, found, spec.dims):
            _log.info(
                "%s: no newer rows for %d series (%s) from %s on. Updates ask "
                "for them again until they are a year late",
                spec.key,
                len(quiet),
                _some(quiet),
                since,
            )
        return [found]

    def _fetch_update(
        self,
        path: Path,
        spec: Dataset,
        options: dict[str, Any],
        last: pd.Timestamp,
        lookback_days: int,
    ) -> pd.DataFrame:
        """
        This method fetches what :meth:`update_csv` compares with a stored file.

        Filter values the file does not hold are fetched from its first stored
        date, one request range per filter that has any; the rest of the
        selection from ``lookback_days`` before the last stored date, but not
        from before the first one, and the series that end before that day from
        their own last date (see :meth:`_fetch_late`).

        Args:
            path (Path): The stored CSV.
            spec (Dataset): Its dataset.
            options (dict[str, Any]): Arguments of the dataset's method,
                without ``start``.
            last (pd.Timestamp): The last stored date.
            lookback_days (int): Days re-fetched before it.

        Returns:
            pd.DataFrame: The tidy rows.
        """
        stored = pd.read_csv(path, dtype=str, keep_default_na=False, na_values=[""])
        dates = pd.to_datetime(stored["date"].dropna(), format="ISO8601")
        first = dates.min().normalize()
        start = last - pd.Timedelta(days=lookback_days)
        if spec.period == "years":
            # The API is asked for whole years, so compare all their rows:
            # an annual row is dated 1 January, before the look-back day.
            start = pd.Timestamp(year=start.year, month=1, day=1)
        # The file begins where its first run began; only a start changes that.
        start = max(first, start)
        origin = str(first.date())
        held = _held(stored, spec)
        added, rest = _split_added(_asked(spec, options, held), held)
        frames: list[pd.DataFrame] = []
        for name, values, narrowed in added:
            names = ", ".join(values)
            _log.info(
                "%s holds no rows for %s %s: fetching them from %s on",
                path,
                name,
                names,
                origin,
            )
            history = self._fetch(spec.key, {**options, **narrowed, "start": origin})
            got = _held(history, spec)[name]
            if absent := _absent(spec, name, values, got):
                _log.warning(
                    "%s: no rows came back for %s %s from %s on. Until some do, "
                    "every update asks for that whole range again; leave them "
                    "out to avoid it",
                    spec.key,
                    name,
                    ", ".join(absent),
                    origin,
                )
            elif len(got | held[name]) == 1 and _is_every(spec, name, values):
                _log.warning(
                    "%s: only one of the %s came back for %s from %s on. Until "
                    "there is another, every update asks for that whole range "
                    "again; name that one instead to avoid it",
                    spec.key,
                    name,
                    names,
                    origin,
                )
            frames.append(history)
        if rest is not None:
            recent = self._fetch(
                spec.key, {**options, **rest, "start": str(start.date())}
            )
            _warn_new_series(
                path, stored, recent, spec.dims, first=first, start=start, last=last
            )
            frames.append(recent)
            frames += self._fetch_late(spec, stored, recent, {**options, **rest}, start)
        filled = [frame for frame in frames if not frame.empty]
        return pd.concat(filled, ignore_index=True) if filled else frames[0]

    def update_csv(
        self,
        path: str | Path,
        dataset: str,
        lookback_days: int = 90,
        **kwargs: Any,
    ) -> pd.DataFrame:
        """
        This method incrementally updates a tidy CSV with new and revised rows.

        The CSV always holds the tidy shape. On the first run the full extract
        from ``start`` is written. Later runs re-fetch only from
        ``lookback_days`` before the last stored date (member states revise
        recent prices; a series the API serves by year re-fetches from
        1 January of that day's year), and never from before the file's first
        date, then upsert on ``date`` and the
        dataset's dimensions: new rows are appended and changed values
        overwrite stale ones; stored history is kept. The update is wrapkit's
        ``update_frame``: rows are sorted by the dimensions, then ``date``,
        the file has the same bytes on every run, and a stored file with
        other columns raises ``wrapkit.incremental.SchemaChangeError``.

        Use one file per dataset. The file does not name its dataset.
        ``beef_cuts`` and ``pigmeat_cuts`` (or their monthly versions), and
        ``cereals_production`` and ``oilseeds_production``, have the same
        columns and cannot be told apart: in one file, rows with the same date
        and dimensions, such as minced meat of both, overwrite each other, and
        the others stand side by side.

        A member state named in ``member_states`` that the file does not hold
        yet is fetched from the file's first date, and so is a new value of a
        filter that is a column of the file (``products`` of ``dairy``,
        ``categories`` of ``beef``). One without any data is asked for again,
        over that whole range, on every run; a log warning says so. When
        another change of the filters brings in series the file does not hold
        (``product_codes`` of ``cereals``, a filter left out), only their
        rows of the look-back window are fetched and a ``UserWarning`` says
        how to add the earlier ones.

        A series whose own last date is before the window (a member state that
        reports late) is read again from that date. One that ended more than a
        year before the window is read again only when the window holds new
        rows of it; until then an info line in the log names it.

        Args:
            path (str | Path): CSV to create or update in place.
            dataset (str): A key of :data:`DATASETS`.
            lookback_days (int): Days re-fetched before the last stored date.
            **kwargs (Any): Arguments of :meth:`prices` or :meth:`production`
                (``member_states`` and the filters). ``start`` is needed on
                the first run; given later, it overrides the look-back, and
                one before the file's first date lengthens the file.

        Returns:
            pd.DataFrame: The rows newly added or revised; empty when the file
            was already up to date.

        Raises:
            ValueError: If the file does not exist yet and no ``start`` is
                given, or if it holds weekly prices and ``dataset`` is their
                monthly counterpart (``poultry`` and ``poultry_monthly``), or
                the reverse, or if it holds measures that ``dataset`` does not
                have (``beef_production`` and ``dairy_production``).
            SchemaChangeError: If the stored file has other columns, such as a
                ``fruit_veg`` file made before ``period_type`` was added; the
                file is left as it is.
        """  # ruff: ignore[extraneous-docstring-exception] - raised by _check_dims and update_frame
        path = Path(path)
        spec = _dataset(dataset)
        if path.exists() and path.stat().st_size:
            stored = pd.read_csv(path, dtype=str)
            _check_dims(stored.columns, spec, str(path))
            if "date" in stored.columns:
                _check_frequency(stored["date"], spec, str(path))
            _check_measures(stored, spec, str(path))
        keys = ["date", *spec.dims]
        # An iterator would be used up before the request is built from it.
        options = {
            name: list(value) if isinstance(value, Iterator) else value
            for name, value in {**kwargs, "tidy": True}.items()
        }
        last = _last_stored_date(path) if "start" not in options else None
        if last is not None:
            fresh = self._fetch_update(path, spec, options, last, lookback_days)
        elif "start" in options:
            fresh = self._fetch(spec.key, options)
        else:
            msg = f"{path} does not exist yet: give a start date for the first run."
            raise ValueError(msg)
        # The tidy shape sorts by its dimensions first, then by date.
        result = update_frame(
            path,
            fresh,
            keys,
            [*spec.dims, "date"],
            value_cols=["value", "unit"],
            number_cols=["value"],
        )
        if result.created:
            _log.info("Created %s with %d rows", path, result.rows)
        elif not result.written:
            _log.info("%s is already up to date", path)
        else:
            _log.info(
                "Upserted %d new/revised rows into %s (%d rows total)",
                len(result.changes),
                path,
                result.rows,
            )
        return result.changes
