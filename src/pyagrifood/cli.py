"""
This module builds the python-fire command line of :mod:`pyagrifood`.

A small :class:`_Cli` facade that `python-fire
<https://github.com/google/python-fire>`_ turns into the ``pyagrifood-client``
command, :func:`main` and the console-script entry point :func:`cli`.
"""

from __future__ import annotations  # For postponed evaluation of annotations

import re  # For splitting multi-value arguments on ; or ,
from pathlib import Path  # For the path of the CSV to update
from typing import TYPE_CHECKING, Any  # For type-only imports and the filter values
from urllib.parse import parse_qsl  # For reading the query command's parameters

import requests  # For the network errors the CLI reports
from wrapkit.cli import (
    as_text,  # For passing date bounds on as text
    resolve_out,  # For placing bare file names under outputs/
    run,  # For running the Fire command line
    set_parse_fns,  # For keeping code-like arguments as text
)
from wrapkit.io import write_frame  # For writing frames by file extension
from wrapkit.log import configure_logging, package_logger  # For the CLI log handlers

from pyagrifood.client import AgrifoodClient  # For the client the commands call
from pyagrifood.datasets import _dataset  # For filters whose values may hold commas
from pyagrifood.incremental import _last_stored_date  # For checking a CSV holds rows

if TYPE_CHECKING:
    import datetime as dt  # For the date bound type alias
    from collections.abc import Iterable, Mapping  # For the filter type hints

    import pandas as pd  # For the frame type hint

    from pyagrifood.models import Dataset  # For the dataset type hint

    #: A filter value: one code or several.
    type Values = str | int | Iterable[str | int] | None

    #: A period bound: a label (``2024``, ``2024-Q2``, ``2024-06``, a day) or a date.
    type Bound = str | int | dt.date | None


# The package logger (the same one the client logs to); see
# :mod:`pyagrifood.client`.
_log = package_logger("pyagrifood")

# Marks the handlers the CLI installs, so reconfiguring replaces them.
_CLI_HANDLER_FLAG = "_pyagrifood_cli_handler"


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
    This function splits a CLI multi-value argument on ``;`` or ``,``.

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


def _cli_filters(
    filters: Mapping[str, object], spec: Dataset | None = None
) -> dict[str, Values]:
    """
    This function turns the CLI's extra ``--name value`` flags into filters.

    Fire passes them with underscores in place of hyphens; values with
    commas arrive as tuples. Where a value may hold commas itself, the text
    stays whole, and the client finds the values in it.

    Args:
        filters (Mapping[str, object]): The extra flags.
        spec (Dataset | None): The dataset, if the command has one.

    Returns:
        dict[str, Values]: Filter name to its values.
    """
    whole = {name for name, codes in spec.codes if codes.commas} if spec else set()
    named = {k.replace("-", "_"): v for k, v in filters.items()}
    return {
        k: v if k in whole and isinstance(v, str) else _split(v)
        for k, v in named.items()
    }


class _Cli:
    """
    This class is the command-line facade over :class:`AgrifoodClient`, exposed through python-fire.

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
        This method sets up CLI logging and a default :class:`AgrifoodClient`.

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
        This method renders a frame as text, or writes it to ``out``.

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
        This method lists the price and production datasets with their filters.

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
        This method lists the member-state codes.

        Returns:
            str: The table.
        """
        return self._show(self._client.member_states(), None)

    def codes(
        self, dataset: str, name: str | None = None, out: str | None = None
    ) -> str:
        """
        This method lists the values a dataset's filter accepts.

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
        This method fetches a price series, e.g. ``prices cereals --start 2024 --member-states FR``.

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
        This method fetches production volumes, e.g. ``production cereals --start 2020``.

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
            **_cli_filters(filters, _dataset(sector, "production")),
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
        This method fetches weekly TAXUD trade, e.g. ``trade export --sectors Cereals --weeks 10``.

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
        This method reads any service (``organic/prices``, ``sugar/production``, code lists, ...).

        Args:
            endpoint (str): The service path.
            params (str | None): Parameters as ``name=value`` pairs separated
                by ``&`` or ``;``, e.g. ``"years=2024&memberStateCodes=FR"``.
                Commas separate several values of one parameter; a space is
                typed as it is or as ``%20``.
            out (str | None): Write here instead of printing.

        Returns:
            str: The table, or a status line when ``out`` is used.

        Raises:
            ValueError: If a parameter is given twice.
        """
        # A plus sign belongs to the value (EU+UK), it is not a space.
        text = str(params or "").replace(";", "&").replace("+", "%2B")
        options: dict[str, str] = {}
        for name, value in parse_qsl(text, strict_parsing=False):
            if name in options:
                msg = (
                    f"{name} is given more than once: write its values in one "
                    f"parameter, separated by commas ({name}={options[name]},{value})."
                )
                raise ValueError(msg)
            options[name] = value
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
        This method incrementally updates a tidy CSV and reports the row count.

        Args:
            path (str): CSV to create or update; a bare name goes to ``outputs/``.
            dataset (str): A dataset key (``cereals``, ``beef_production``, ...).
            start (str | None): First period on the initial run. Not used once
                the file holds rows: only ``update_csv`` in Python can add
                earlier periods.
            lookback_days (int): Days re-fetched before the last stored date,
                as far back as the file's first date.
            member_states (str | None): Member-state codes.
            **filters (object): The dataset's filters as flags.

        Returns:
            str: A status line with the number of rows added or revised.
        """
        kwargs: dict[str, Any] = dict(_cli_filters(filters, _dataset(dataset)))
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
    This function runs the Fire-generated command-line interface.

    An expected error (unknown dataset or filter, bad date, HTTP failure)
    prints a concise ``Error: ...`` message on stderr and exits with code 1
    (a :class:`SystemExit`); the traceback goes to the log.
    """
    run(
        _Cli,
        name="pyagrifood-client",
        logger=_log,
        expected=(ValueError, RuntimeError, requests.RequestException),
        bool_flags=_BOOL_FLAGS,
    )


def cli() -> None:
    """
    This function runs the ``pyagrifood-client`` console script (and ``python -m pyagrifood``).

    The console-script wrapper passes the entry point's return value to
    ``sys.exit``; this returns ``None``, so a successful command exits 0 after
    Fire has printed its output. It runs :func:`main`.
    """
    main()
