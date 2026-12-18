"""
This module holds DataFrame helpers: numbers, dates, the typed series frame and the tidy shape.

Pure helpers, no HTTP.
"""

from __future__ import annotations  # For postponed evaluation of annotations

import math  # For the NaN of an unreadable price
import re  # For reading price strings
from typing import TYPE_CHECKING, Any  # For type-only imports and record values

import pandas as pd  # For the typed series and tidy frames
from wrapkit.frames import snake, tidy_frame  # For snake_case columns and tidy shape

from pyagrifood.query import _API_DATE, _missing  # For API dates and missing values

if TYPE_CHECKING:
    # Imported only for type checking; these names are used purely in annotations.
    import datetime as dt  # For the date bound type alias
    from collections.abc import (
        Iterable,  # For the filter values type alias
        Mapping,  # For the record type hints
        Sequence,  # For the rows type hints
    )

    #: A filter value: one code or several.
    type Values = str | int | Iterable[str | int] | None

    #: A period bound: a label (``2024``, ``2024-Q2``, ``2024-06``, a day) or a date.
    type Bound = str | int | dt.date | None
    from pyagrifood.models import Dataset  # For the dataset type hint


# Month names (and abbreviations) by their first three letters.
_MONTHS = {
    name: number
    for number, name in enumerate(
        (
            "jan",
            "feb",
            "mar",
            "apr",
            "may",
            "jun",
            "jul",
            "aug",
            "sep",
            "oct",
            "nov",
            "dec",
        ),
        start=1,
    )
}


def _to_number(value: object) -> float:
    """
    This function parses a price as the API writes it.

    Accepts numbers and text such as ``"€673.74"``, ``"€266,86"``,
    ``"€,00"`` or ``"528.9824"``: currency signs and spaces are dropped, a
    single comma is a decimal comma, and with both separators the last one is
    the decimal mark.

    Args:
        value (object): A number, a price string, or a missing value.

    Returns:
        float: The number, or NaN when there is none.
    """
    if isinstance(value, bool) or _missing(value):
        return math.nan
    if isinstance(value, (int, float)):
        return float(value)
    text = re.sub(r"[^0-9,.\-]", "", str(value))
    if not re.search(r"\d", text):
        return math.nan
    if "," in text and "." in text:
        # The later separator is the decimal mark; the other groups thousands.
        decimal_comma = text.rfind(",") > text.rfind(".")
        text = (
            text.replace(".", "").replace(",", ".")
            if decimal_comma
            else text.replace(",", "")
        )
    elif text.count(",") == 1:
        text = text.replace(",", ".")
    elif text.count(",") > 1 or text.count(".") > 1:
        text = text.replace(",", "").replace(".", "")
    try:
        return float(text)
    except ValueError:
        return math.nan


def _month_number(value: object) -> int | None:
    """
    This function reads a month given as a number or an English (abbreviated) name.

    Args:
        value (object): ``5``, ``"5"``, ``"May"``, ``"January"`` or missing.

    Returns:
        int | None: The month number, or ``None`` when there is none.
    """
    if _missing(value):
        return None
    text = str(value).strip()
    if text.isdigit():
        number = int(text)
        return number if 1 <= number <= 12 else None  # ruff: ignore[magic-value-comparison] - months of a year
    return _MONTHS.get(text[:3].lower())


def _quarter_month(value: object) -> int | None:
    """
    This function returns the first month of a quarter label such as ``Q3``.

    Args:
        value (object): The quarter label, or missing.

    Returns:
        int | None: 1, 4, 7 or 10, or ``None``.
    """
    match = re.match(r"^\s*Q([1-4])\s*$", "" if _missing(value) else str(value))
    return 3 * int(match[1]) - 2 if match else None


def _parse_dates(series: pd.Series[Any]) -> pd.Series[Any]:
    """
    This function parses ``dd/mm/yyyy`` text into datetimes (NaT when unparsable).

    Args:
        series (pd.Series[Any]): The text column.

    Returns:
        pd.Series[Any]: A ``datetime64[ns]`` column.
    """
    return pd.to_datetime(series, format=_API_DATE, errors="coerce").astype(
        "datetime64[ns]"
    )


def _frame(rows: Sequence[Any], column: str = "value") -> pd.DataFrame:
    """
    This function builds a frame from an answer, with snake_case columns.

    Args:
        rows (Sequence[Any]): Records, or plain values (a code list).
        column (str): Column name for plain values.

    Returns:
        pd.DataFrame: The rows; text columns as ``string``.
    """
    if not rows:
        return pd.DataFrame()
    if not isinstance(rows[0], dict):
        frame = pd.DataFrame({column: list(rows)})
    else:
        frame = pd.DataFrame.from_records(list(rows))
        frame.columns = [snake(str(c)) for c in frame.columns]
    for col in frame.columns:
        if frame[col].dtype == object:
            frame[col] = frame[col].astype("string")
    return frame


def _integers(frame: pd.DataFrame, skip: Iterable[str]) -> pd.DataFrame:
    """
    This function turns numeric columns holding only whole numbers into ``Int64``.

    Weeks, years and month numbers come back as ``int64``, or as ``float64``
    when some rows lack them; both become nullable integers.

    Args:
        frame (pd.DataFrame): The frame (changed in place).
        skip (Iterable[str]): Value columns to leave as floats.

    Returns:
        pd.DataFrame: The same frame.
    """
    keep = set(skip)
    for col in frame.columns:
        series = frame[col]
        if col in keep or not pd.api.types.is_numeric_dtype(series):
            continue
        if pd.api.types.is_bool_dtype(series):
            continue
        values = series.dropna()
        if values.empty or (values == values.round()).all():
            frame[col] = series.astype("Int64")
    return frame


def _row_dates(frame: pd.DataFrame, spec: Dataset) -> pd.Series[Any]:
    """
    This function returns each row's ``date``: the start of its period.

    Args:
        frame (pd.DataFrame): The typed rows.
        spec (Dataset): Their dataset.

    Returns:
        pd.Series[Any]: A ``datetime64[ns]`` column.
    """
    if spec.dates == "begin_date" and "begin_date" in frame.columns:
        return frame["begin_date"]
    if spec.dates == "ym" and "ym" in frame.columns:
        return pd.to_datetime(frame["ym"], format="%Y/%m", errors="coerce").astype(
            "datetime64[ns]"
        )
    years = frame["year"] if "year" in frame.columns else pd.Series(pd.NA, frame.index)
    months = [
        _month_number(m) for m in frame.get("month", pd.Series(pd.NA, frame.index))
    ]
    quarters = [
        _quarter_month(q) for q in frame.get("quarter", pd.Series(pd.NA, frame.index))
    ]
    stamps = [
        pd.Timestamp(year=int(y), month=m or q or 1, day=1)
        if not _missing(y)
        else pd.NaT
        for y, m, q in zip(years, months, quarters, strict=True)
    ]
    return pd.Series(stamps, index=frame.index, dtype="datetime64[ns]")


def _series_frame(rows: Sequence[Mapping[str, Any]], spec: Dataset) -> pd.DataFrame:
    """
    This function types the rows of a price or production series.

    Dates become datetimes, prices and quantities floats, weeks and years
    nullable integers and text ``string``; a ``date`` column (the start of
    each row's period) comes first. Rows are sorted by ``date``, then the
    dimensions.

    Args:
        rows (Sequence[Mapping[str, Any]]): The records.
        spec (Dataset): Their dataset.

    Returns:
        pd.DataFrame: The typed frame.
    """
    values = [m.column for m in spec.measures]
    dims = [d for d in spec.dims if d != "measure"]
    if not rows:
        return pd.DataFrame(
            {
                "date": pd.Series(dtype="datetime64[ns]"),
                **{c: pd.Series(dtype="string") for c in dims},
                **{c: pd.Series(dtype="float64") for c in values},
            }
        )
    frame = _frame(rows)
    for col in ("begin_date", "end_date", "reference_period"):
        if col in frame.columns:
            frame[col] = _parse_dates(frame[col])
    for col in values:
        if col in frame.columns:
            frame[col] = frame[col].map(_to_number).astype("float64")
    frame = _integers(frame, values)
    frame.insert(0, "date", _row_dates(frame, spec))
    order = ["date", *(d for d in dims if d in frame.columns)]
    return frame.sort_values(order, kind="stable").reset_index(drop=True)


def _to_tidy(frame: pd.DataFrame, spec: Dataset) -> pd.DataFrame:
    """
    This function reshapes a series frame into the tidy long shape.

    Each measure becomes rows of ``value`` with its unit; production series
    name the measure in a ``measure`` column. Rows without a value are
    dropped, and so is the second copy of a week the API publishes twice
    (a week across New Year comes as week 53 and as week 1).

    Args:
        frame (pd.DataFrame): The typed frame.
        spec (Dataset): Its dataset.

    Returns:
        pd.DataFrame: ``date``, the dataset's dimensions, ``value``, ``unit``.
    """
    dims = [d for d in spec.dims if d != "measure"]
    parts: list[pd.DataFrame] = []
    for measure in spec.measures:
        if measure.column not in frame.columns:
            continue
        part = pd.DataFrame({"date": frame["date"]})
        for dim in dims:
            part[dim] = frame[dim] if dim in frame.columns else pd.NA
        if "measure" in spec.dims:
            part["measure"] = measure.column
        part["value"] = frame[measure.column]
        if measure.unit_column and measure.unit_column in frame.columns:
            part["unit"] = frame[measure.unit_column]
        else:
            part["unit"] = measure.unit
        parts.append(part)
    if not parts:
        return tidy_frame(pd.DataFrame(), spec.dims)
    long = pd.concat(parts, ignore_index=True)
    long = long[long["value"].notna()]
    long = long.drop_duplicates(subset=["date", *spec.dims], keep="first")
    return tidy_frame(long, spec.dims)
