"""
This module handles incremental updates: the last stored date and the new rows for ``update_csv``.

Pure helpers, no HTTP.
"""

from __future__ import annotations  # For postponed evaluation of annotations

from collections.abc import Iterable  # For telling one filter value from several
from typing import TYPE_CHECKING, Any  # For type-only imports and record values

import pandas as pd  # For reading the stored CSV's dates
from wrapkit.incremental import SchemaChangeError  # For an extract to rebuild

from pyagrifood.query import _API_DATE  # For the API date format

if TYPE_CHECKING:
    # Imported only for type checking; these names are used purely in annotations.
    import datetime as dt  # For the date bound type alias
    from collections.abc import Mapping  # For the record type hint
    from pathlib import Path  # For the CSV path type hint

    from pyagrifood.models import Dataset  # For the dataset type hint

    #: A filter value: one code or several.
    type Values = str | int | Iterable[str | int] | None

    #: A period bound: a label (``2024``, ``2024-Q2``, ``2024-06``, a day) or a date.
    type Bound = str | int | dt.date | None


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


def _values(value: object) -> Values:
    """
    This function narrows an arbitrary filter value to :data:`Values` for the type checkers.

    Text and numbers pass as one value, other iterables as several, and
    anything else (``None`` included) as nothing.

    Args:
        value (object): A filter value from a caller or the CLI.

    Returns:
        Values: The same value, typed.
    """
    if isinstance(value, (str, int)):
        return value
    if isinstance(value, Iterable):
        return [v if isinstance(v, (str, int)) else str(v) for v in value]
    return None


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
