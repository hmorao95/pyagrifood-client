"""
This module handles incremental updates: what a stored CSV holds and what ``update_csv`` must fetch.

Pure helpers, no HTTP.
"""

from __future__ import annotations  # For postponed evaluation of annotations

import datetime as dt  # For dates given as parameters
import warnings  # For telling the user that a series' history is missing
from collections.abc import Iterable  # For telling one filter value from several
from numbers import Real  # For numbers of any type, NumPy's included
from typing import TYPE_CHECKING, Any, NamedTuple  # For type-only imports and records

import pandas as pd  # For reading the stored CSV's dates
from wrapkit.incremental import (
    SchemaChangeError,  # For an extract to rebuild
    key_strings,  # For comparing stored and fetched series
)

from pyagrifood.datasets import (
    DATASETS,  # For datasets with the same columns
)
from pyagrifood.query import (
    _API_DATE,  # For the API date format
    _as_list,  # For filter values as lists
    _find,  # For finding a value that may hold commas
    _joined,  # For one spelling of the separators
    _member_states,  # For normalising member-state codes
    _missing,  # For missing parameter values
    _text,  # For numbers as the API reads them
)

if TYPE_CHECKING:
    # Imported only for type checking; these names are used purely in annotations.
    from collections.abc import Mapping, Sequence  # For record and key type hints
    from pathlib import Path  # For the CSV path type hint

    from pyagrifood.models import Dataset  # For the dataset type hint

    #: A filter value: one code or several.
    type Values = str | int | Iterable[str | int] | None

    #: A period bound: a label (``2024``, ``2024-Q2``, ``2024-06``, a day) or a date.
    type Bound = str | int | dt.date | None


# How many series a warning names before it only counts the rest.
_SHOWN = 3

# How long before the look-back window a series may end and still be asked for on
# every run. One that ended earlier is asked for only once it has new rows.
_ENDED_AFTER = pd.Timedelta(days=366)

# Filter values that come back under another name: (filter, value) -> the name in
# the rows, both in lower case.
_ANSWERED = {("pig_classes", "se"): "average s + e"}

# The value, in lower case, with which a filter asks for everything. Without the
# filter the service answers one price type only, so the value has to be sent.
_EVERY = {("poultry", "price_types"): "all"}

# The API's parameters that take a date.
_DATE_PARAMETERS = ("beginDate", "endDate")

# How many values of a filter the user left out one request may name.
_MOST = 100


def _last_stored_date(path: Path) -> pd.Timestamp | None:
    """
    This function reads the last ``date`` stored in a tidy CSV.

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


class _Added(NamedTuple):
    """
    This class holds the values of one filter that the stored file does not hold yet.

    Attributes:
        name (str): The filter (``member_states``).
        values (list[str]): The values to fetch from the file's first date.
        narrowed (dict[str, list[str]]): The filters to change for that
            request; the others stay as the user gave them.
    """

    name: str
    values: list[str]
    narrowed: dict[str, list[str]]


def _filter_columns(spec: Dataset) -> dict[str, str]:
    """
    This function maps each filter whose values are a tidy column to that column.

    Other filters come back in another form (``product_codes`` of ``cereals``
    as ``product_name``), so the file cannot tell which of their values it
    holds.

    Args:
        spec (Dataset): The dataset.

    Returns:
        dict[str, str]: Such as ``{"member_states": "member_state_code",
        "products": "product"}``.
    """
    columns = {"member_states": "member_state_code", "pig_classes": "pig_class"}
    columns |= {name: codes.column for name, codes in spec.codes}
    return {name: col for name, col in columns.items() if col in spec.dims}


def _filter_values(frame: pd.DataFrame, spec: Dataset) -> dict[str, pd.Series[Any]]:
    """
    This function returns, row by row, the value each filter of :func:`_filter_columns` has.

    Args:
        frame (pd.DataFrame): A stored or fetched tidy extract.
        spec (Dataset): Its dataset.

    Returns:
        dict[str, pd.Series[Any]]: The column of each filter.
    """
    return {name: frame[col] for name, col in _filter_columns(spec).items()}


def _key(name: str, value: object) -> str:
    """
    This function returns the form in which asked and stored filter values are compared.

    Args:
        name (str): The filter.
        value (object): A value given for it, or stored in its column.

    Returns:
        str: The value in lower case, as the rows name it (class ``SE`` is
        stored as ``Average S + E``), with one spelling of the separators in it.
    """
    text = _joined(str(value)).casefold()
    return _ANSWERED.get((name, text), text)


def _split_names(
    spec: Dataset, name: str, values: Iterable[str], held: Iterable[str]
) -> list[str]:
    """
    This function splits the text of a filter into the values it names.

    A comma separates values, as in the request itself. Where a value may hold
    commas itself (``categories`` of ``dairy_production``), the known values are
    looked for first, and the rest stays together, since only the answer tells
    how many values it names.

    Args:
        spec (Dataset): The dataset.
        name (str): The filter.
        values (Iterable[str]): What was given for it.
        held (Iterable[str]): The known values, from :func:`_held`.

    Returns:
        list[str]: The values.
    """
    if name not in {n for n, codes in spec.codes if codes.commas}:
        return _as_list(part for value in values for part in value.split(","))
    found: list[str] = []
    rest = ",".join(values)
    for known in sorted(held, key=len, reverse=True):
        if match := _find(known, rest):
            found.append(match[0].strip(","))
            rest = f"{match.string[: match.start()]},{match.string[match.end() :]}"
    return _as_list([*found, _joined(rest)])


def _is_every(spec: Dataset, name: str, values: Iterable[str]) -> bool:
    """
    This function tells whether a filter asks for everything (``price_types="All"``).

    Args:
        spec (Dataset): The dataset.
        name (str): The filter.
        values (Iterable[str]): Its values.

    Returns:
        bool: ``True`` when one of the values stands for all of them.
    """
    every = _EVERY.get((spec.key, name))
    return every is not None and every in {_key(name, v) for v in values}


def _asked(
    spec: Dataset, options: Mapping[str, Any], held: Mapping[str, set[str]]
) -> dict[str, list[str]]:
    """
    This function lists the values the user names for each filter of :func:`_filter_columns`.

    Args:
        spec (Dataset): The dataset.
        options (Mapping[str, Any]): Arguments of the dataset's method.
        held (Mapping[str, set[str]]): The stored values, from :func:`_held`.

    Returns:
        dict[str, list[str]]: The values by filter, without the filters left
        out or given empty. One that asks for everything names no value, so it
        is left out too; but not while the file holds fewer than two values,
        when it may have been made without it.
    """
    asked: dict[str, list[str]] = {}
    for name in _filter_columns(spec):
        parts = _split_names(spec, name, _as_list(options.get(name)), held[name])
        if not parts or (len(held[name]) > 1 and _is_every(spec, name, parts)):
            continue
        asked[name] = _member_states(parts) if name == "member_states" else parts
    return asked


def _held(frame: pd.DataFrame, spec: Dataset) -> dict[str, set[str]]:
    """
    This function lists the filter values a tidy extract holds, as :func:`_key` writes them.

    Args:
        frame (pd.DataFrame): A stored or fetched tidy extract.
        spec (Dataset): Its dataset.

    Returns:
        dict[str, set[str]]: The values by filter, for the filters of
        :func:`_filter_columns`.
    """
    return {
        name: {_key(name, v) for v in column.dropna().unique()}
        for name, column in _filter_values(frame, spec).items()
    }


def _split_added(
    asked: Mapping[str, list[str]], held: Mapping[str, set[str]]
) -> tuple[list[_Added], dict[str, list[str]] | None]:
    """
    This function separates the filter values a file does not hold from those it does.

    The requests it describes cover the user's selection once: one per filter
    with added values, then one for what is left, the values already stored.

    Args:
        asked (Mapping[str, list[str]]): The values asked for, by filter.
        held (Mapping[str, set[str]]): The stored values, from :func:`_held`.

    Returns:
        tuple[list[_Added], dict[str, list[str]] | None]: The added values, and
        the filters to change for the rest of the selection (empty when nothing
        was added), or ``None`` when no stored value is asked for.
    """
    added: list[_Added] = []
    narrowed: dict[str, list[str]] = {}
    for name, values in asked.items():
        new = [v for v in values if _key(name, v) not in held[name]]
        if len(new) == len(values):
            added.append(_Added(name, new, dict(narrowed)))
            return added, None
        if new:
            added.append(_Added(name, new, {**narrowed, name: new}))
            narrowed[name] = [v for v in values if v not in new]
    return added, narrowed


def _absent(
    spec: Dataset, name: str, values: Iterable[str], got: set[str]
) -> list[str]:
    """
    This function lists the values of a filter for which no row came back.

    Args:
        spec (Dataset): The dataset.
        name (str): The filter.
        values (Iterable[str]): The values asked for.
        got (set[str]): The values in the answer, from :func:`_held`.

    Returns:
        list[str]: The values without a row. One that asks for everything has
        rows when there are any.
    """
    return [
        v
        for v in _split_names(spec, name, values, got)
        if _key(name, v) not in got and not (got and _is_every(spec, name, [v]))
    ]


def _late_series(
    stored: pd.DataFrame,
    spec: Dataset,
    asked: Mapping[str, list[str]],
    start: pd.Timestamp,
) -> pd.DataFrame:
    """
    This function finds the stored series that end before the look-back window.

    Args:
        stored (pd.DataFrame): The stored rows.
        spec (Dataset): The dataset.
        asked (Mapping[str, list[str]]): The values asked for, by filter: other
            series are left alone.
        start (pd.Timestamp): The first day of the window.

    Returns:
        pd.DataFrame: The last stored row of each such series, the latest first.
    """
    dates = pd.to_datetime(stored["date"], format="ISO8601")
    wanted = dates.notna()
    for name, column in _filter_values(stored, spec).items():
        if name in asked:
            keys = {v: _key(name, v) for v in column.dropna().unique()}
            wanted &= column.map(keys).isin([_key(name, v) for v in asked[name]])
    rows = stored.assign(date=dates)[wanted].sort_values("date", ascending=False)
    last = rows.drop_duplicates([*spec.dims])
    return last[last["date"] < start]


def _late_filters(
    late: pd.DataFrame, spec: Dataset, asked: Mapping[str, list[str]]
) -> dict[str, list[str]]:
    """
    This function narrows the filters to the values that the late series have.

    Args:
        late (pd.DataFrame): The late series, from :func:`_late_series`.
        spec (Dataset): The dataset.
        asked (Mapping[str, list[str]]): The values asked for, by filter.

    Returns:
        dict[str, list[str]]: The filters to change. One that the user left
        out stays out when a value is missing or holds a comma, which cannot
        be asked for, or when there are too many for one request.
    """
    narrowed: dict[str, list[str]] = {}
    for name, column in _filter_values(late, spec).items():
        values = column.unique().tolist()
        if name in asked:
            held = {_key(name, v) for v in values}
            narrowed[name] = [v for v in asked[name] if _key(name, v) in held]
        elif len(values) <= _MOST and not any(pd.isna(v) or "," in v for v in values):
            narrowed[name] = values
    return narrowed


def _names(frame: pd.DataFrame, keys: Sequence[str]) -> list[str]:
    """
    This function names the series of each row.

    Args:
        frame (pd.DataFrame): Stored or fetched rows.
        keys (Sequence[str]): The columns that identify a series.

    Returns:
        list[str]: Such as ``FR / BUTTER``, in the order of the rows.
    """
    rows = key_strings(frame, keys).itertuples(index=False, name=None)
    return [" / ".join(part for part in row if part) for row in rows]


def _split_ended(
    late: pd.DataFrame, recent: pd.DataFrame, keys: Sequence[str], start: pd.Timestamp
) -> tuple[pd.DataFrame, list[str]]:
    """
    This function sets apart the late series that ended long ago.

    Args:
        late (pd.DataFrame): The late series, from :func:`_late_series`.
        recent (pd.DataFrame): The rows fetched for the look-back window.
        keys (Sequence[str]): The columns that identify a series.
        start (pd.Timestamp): The first day of the window.

    Returns:
        tuple[pd.DataFrame, list[str]]: The series to read again, which end at
        most ``_ENDED_AFTER`` before the window or have rows in it, and the
        names of the others.
    """
    names = pd.Series(_names(late, keys), index=late.index, dtype="object")
    again = (late["date"] >= start - _ENDED_AFTER) | names.isin(_names(recent, keys))
    return late[again], names[~again].tolist()


def _quiet(late: pd.DataFrame, found: pd.DataFrame, keys: Sequence[str]) -> list[str]:
    """
    This function names the late series that still have no row after their last stored one.

    Args:
        late (pd.DataFrame): The last stored row of each late series.
        found (pd.DataFrame): The rows fetched for them.
        keys (Sequence[str]): The columns that identify a series.

    Returns:
        list[str]: The series.
    """
    rows = found.sort_values("date")
    newest = dict(zip(_names(rows, keys), rows["date"], strict=True))
    return [
        name
        for name, last in zip(_names(late, keys), late["date"], strict=True)
        if name not in newest or newest[name] <= last
    ]


def _some(names: list[str]) -> str:
    """
    This function lists the first few series for a message and counts the rest.

    Args:
        names (list[str]): The series.

    Returns:
        str: Such as ``FR / BUTTER; DE / BUTTER; IT / BUTTER and 4 more``.
    """
    more = f" and {len(names) - _SHOWN} more" if len(names) > _SHOWN else ""
    return "; ".join(names[:_SHOWN]) + more


def _warn_new_series(
    path: Path,
    stored: pd.DataFrame,
    recent: pd.DataFrame,
    keys: Sequence[str],
    *,
    first: pd.Timestamp,
    start: pd.Timestamp,
    last: pd.Timestamp,
) -> None:
    """
    This function warns about fetched series the file does not hold, whose history was not fetched.

    Args:
        path (Path): The stored CSV.
        stored (pd.DataFrame): Its rows.
        recent (pd.DataFrame): The rows fetched from ``start`` on.
        keys (Sequence[str]): The columns that identify a series.
        first (pd.Timestamp): The first stored date.
        start (pd.Timestamp): The first date fetched.
        last (pd.Timestamp): The last stored date.
    """
    if start <= first:
        return
    known = key_strings(stored[[*keys]].drop_duplicates(), keys)
    known_keys = set(known.itertuples(index=False, name=None))
    fetched = key_strings(recent[[*keys]].drop_duplicates(), keys)
    new = [
        row
        for row in fetched.itertuples(index=False, name=None)
        if row not in known_keys
    ]
    if not new:
        return
    shown = _some([" / ".join(part for part in row if part) for row in new])
    msg = (
        f"{path} did not hold {len(new)} of the series fetched ({shown}), "
        f"and only their rows from {start.date()} on were fetched. If a filter "
        f"was added or widened, run update_csv once with start='{first.date()}' "
        "to add their earlier rows (on the command line, with "
        f"--lookback-days {(last - first).days})."
    )
    # The frames above: _fetch_update, update_csv, then the caller.
    warnings.warn(msg, UserWarning, stacklevel=4)


def _check_dims(columns: Iterable[object], spec: Dataset, source: str) -> None:
    """
    This function refuses a stored tidy extract that lacks one of its dataset's dimensions.

    Without the column, rows that differ only in that dimension cannot be told
    apart, so the extract cannot be updated: it has to be fetched again.

    Args:
        columns (Iterable[object]): The stored columns.
        spec (Dataset): The dataset.
        source (str): What was read, for the message.

    Raises:
        SchemaChangeError: If a dimension is missing.
    """
    stored = set(columns)
    missing = [dim for dim in spec.dims if dim not in stored]
    if missing:
        msg = (
            f"{source} lacks the column(s) {', '.join(missing)} of the tidy "
            f"{spec.key} data, so it cannot be updated. It was made by an "
            "older version or changed since: move or delete it and fetch it "
            "again from its first start date."
        )
        raise SchemaChangeError(msg)


def _check_frequency(dates: pd.Series, spec: Dataset, source: str) -> None:
    """
    This function refuses weekly data for a monthly dataset with the same columns, and the reverse.

    Nothing in a tidy row names its dataset, but weeks begin on a Monday and
    months on their first day. Dates that fit both, such as one Monday that is
    the first of its month, pass.

    Args:
        dates (pd.Series): The stored dates.
        spec (Dataset): The dataset asked for.
        source (str): What was read, for the message.

    Raises:
        ValueError: If the dates belong to a dataset of the other frequency.
    """
    others = [
        other
        for other in DATASETS.values()
        if (other.kind, other.dims) == (spec.kind, spec.dims)
        and other.frequency != spec.frequency
    ]
    if not others:
        return
    days = pd.to_datetime(dates.dropna(), format="ISO8601")
    months = bool((days.dt.day == 1).all())
    # A few chosen weeks may all begin on the first of a month, but on Mondays.
    mondays = bool((days.dt.day_of_week == 0).all())
    wrong = not months if spec.frequency == "monthly" else months and not mondays
    if not wrong:
        return
    msg = (
        f"{source} holds {others[0].frequency} data "
        f"({' or '.join(other.key for other in others)}), not "
        f"the {spec.frequency} data of {spec.key}. Keep each dataset in a file "
        "of its own: give another path, or the dataset this one was made with. "
        "If both are in it already, delete it and fetch it again."
    )
    raise ValueError(msg)


def _check_measures(stored: pd.DataFrame, spec: Dataset, source: str) -> None:
    """
    This function refuses production rows whose measures the dataset does not have.

    ``beef_production`` and ``dairy_production`` have the same columns and
    frequency, but one counts heads and the other fat and protein.

    Args:
        stored (pd.DataFrame): The stored rows.
        spec (Dataset): The dataset asked for.
        source (str): What was read, for the message.

    Raises:
        ValueError: If a measure belongs to another dataset.
    """
    if "measure" not in spec.dims:
        return
    own = [measure.column for measure in spec.measures]
    others = sorted(set(stored["measure"].dropna()) - set(own))
    if not others:
        return
    msg = (
        f"{source} holds measures of another dataset ({', '.join(others)}): "
        f"{spec.key} has {', '.join(own)}. Keep each dataset in a file of its "
        "own: give another path, or the dataset this one was made with. If both "
        "are in it already, delete it and fetch it again."
    )
    raise ValueError(msg)


def _plain(value: object, name: str) -> str | int:
    """
    This function returns one parameter value in a form the API reads.

    Args:
        value (object): Text, a number, or a date for a parameter that takes one.
        name (str): The parameter.

    Returns:
        str | int: Text and Python integers as they are, other numbers as
        text, and a date as ``dd/mm/yyyy``.

    Raises:
        TypeError: For any other value, a missing one included.
    """
    if isinstance(value, (str, int)):
        return value
    if not _missing(value):
        if isinstance(value, dt.date) and name in _DATE_PARAMETERS:
            return value.strftime(_API_DATE)
        if isinstance(value, Real):
            return _text(value)
    msg = (
        f"{name} cannot be {value!r}: give text or a number, or a list of them, "
        f"and a date only for {' and '.join(_DATE_PARAMETERS)} (None leaves a "
        "parameter out)."
    )
    raise TypeError(msg)


def _values(value: object, name: str = "The value") -> Values:
    """
    This function turns an arbitrary parameter value into :data:`Values`.

    Text, a number or a date passes as one value, another iterable as several
    (without its missing entries).

    Args:
        value (object): A parameter value from a caller or the CLI.
        name (str): The parameter (see :func:`_plain`).

    Returns:
        Values: The values, typed; ``None`` for ``None``.
    """
    if value is None:
        return None
    if isinstance(value, Iterable) and not isinstance(value, str):
        items = list(value)
        # With nothing but missing values the first of them raises.
        present = [v for v in items if not _missing(v)] or items
        return [_plain(v, name) for v in present]
    return _plain(value, name)


def _begins_after(row: Mapping[str, Any], last: pd.Timestamp) -> bool:
    """
    This function tells whether a row's period begins after a chunk's last day.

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
