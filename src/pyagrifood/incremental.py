"""
Incremental updates: the last stored date and the new rows for ``update_csv``.

Pure helpers, no HTTP.
"""

from __future__ import annotations

from collections.abc import Iterable  # Tells one filter value from several.
from typing import TYPE_CHECKING, Any

import pandas as pd  # The tabular data type returned throughout.

from pyagrifood.query import _API_DATE

if TYPE_CHECKING:
    # Imported only for type checking; these names are used purely in annotations.
    import datetime as dt
    from collections.abc import Mapping
    from pathlib import Path

    #: A filter value: one code or several.
    type Values = str | int | Iterable[str | int] | None

    #: A period bound: a label (``2024``, ``2024-Q2``, ``2024-06``, a day) or a date.
    type Bound = str | int | dt.date | None


def _last_stored_date(path: Path) -> pd.Timestamp | None:
    """
    Read the last ``date`` stored in a tidy CSV.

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


def _values(value: object) -> Values:
    """
    Narrow an arbitrary filter value to :data:`Values` for the type checkers.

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
    Tell whether a row's period begins after a chunk's last day.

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
