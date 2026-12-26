"""
This module builds the query parameters: filter values, member states, date bounds and year chunks.

Pure helpers, no HTTP.
"""

from __future__ import annotations  # For postponed evaluation of annotations

import math  # For spotting NaN filter values
import re  # For spotting days that can be read two ways
from numbers import Integral, Real  # For numbers of any type, NumPy's included
from typing import TYPE_CHECKING  # For imports needed only by the type checker

import pandas as pd  # For missing values and the day arithmetic
from wrapkit.frames import period_end, period_start  # For the period bounds of a label

if TYPE_CHECKING:
    # Imported only for type checking; these names are used purely in annotations.
    import datetime as dt  # For the date bound type alias
    from collections.abc import Iterable  # For the filter values type alias

    #: A filter value: one code or several.
    type Values = str | int | Iterable[str | int] | None

    #: A period bound: a label (``2024``, ``2024-Q2``, ``2024-06``, a day) or a date.
    type Bound = str | int | dt.date | None


# The API's date format, both in parameters and in answers.
_API_DATE = "%d/%m/%Y"

# A day, a month and a year in figures, the year last: 01/09/2025, 1.9.2025, 01-09-25.
_YEAR_LAST = re.compile(r"\s*(\d{1,2})[/.\- ](\d{1,2})[/.\- ](\d{4}|\d{2})(?!\d)")

# ISO spellings the API does not use, mapped to its codes.
_MEMBER_STATE_ALIASES = {"GR": "EL", "GB": "UK"}


# --------------------------------------------------------------------------- #
# Small helpers
# --------------------------------------------------------------------------- #
def _missing(value: object) -> bool:
    """
    This function tells whether a scalar is a missing value.

    Args:
        value (object): Any value.

    Returns:
        bool: ``True`` for ``None``, ``NaN``, ``NaT`` and ``pd.NA``.
    """
    if value is None or value is pd.NA or value is pd.NaT:
        return True
    return isinstance(value, float) and math.isnan(value)


def _text(value: object) -> str:
    """
    This function returns one filter value as text, a whole number without decimals.

    pandas turns a column of years into floats when a row lacks one, and
    ``2024.0`` would match nothing.

    Args:
        value (object): Text, a number of any type, or another value.

    Returns:
        str: Such as ``2024`` for ``2024``, ``2024.0`` and NumPy's integers.
    """
    if isinstance(value, Real) and not isinstance(value, Integral):
        number = float(value)
        return str(int(number)) if number.is_integer() else str(number)
    return str(value).strip()


def _as_list(values: Values) -> list[str]:
    """
    This function normalises a filter value to a list of non-empty strings.

    A single string or number is one value; ``None`` gives an empty list and
    missing entries are skipped.

    Args:
        values (Values): One value, several, or none.

    Returns:
        list[str]: The values as trimmed strings.
    """
    if values is None:
        return []
    items: list[object] = (
        [values] if isinstance(values, (str, int, Real)) else list(values)
    )
    texts = [_text(v) for v in items if not _missing(v)]
    return [t for t in texts if t]


def _filter(values: Values, name: str) -> list[str]:
    """
    This function normalises a filter value, refusing one that is given but empty.

    ``None`` means no filter. A filter given with no value (``[]``, ``""``
    or only missing entries) would otherwise be dropped and the query would
    return every row.

    Args:
        values (Values): One value, several, or none.
        name (str): The filter's name, for the error message.

    Returns:
        list[str]: The values as trimmed strings (empty for ``None``).

    Raises:
        ValueError: If the filter is given but holds no value.
    """
    items = _as_list(values)
    if values is not None and not items:
        msg = (
            f"{name} was given but holds no value (it is empty or all missing); "
            "pass None for no filter."
        )
        raise ValueError(msg)
    return items


def _joined(text: str) -> str:
    """
    This function rewrites the names in a text as ``a,b``, without spaces around the separators.

    Args:
        text (str): Names separated by ``,`` or ``;``.

    Returns:
        str: The text for comparing names that may hold separators themselves.
    """
    return ",".join(p.strip() for p in re.split(r"[,;]", text) if p.strip())


def _find(name: str, text: str) -> re.Match[str] | None:
    """
    This function finds a name between two separators of a text, in any letter case.

    Args:
        name (str): The name; it may hold separators itself.
        text (str): Names separated by ``,`` or ``;``.

    Returns:
        re.Match[str] | None: Its place in ``f",{_joined(text)},"``.
    """
    name = re.escape(f",{_joined(name)},")
    return re.search(name, f",{_joined(text)},", re.IGNORECASE)


def _member_states(values: Values) -> list[str]:
    """
    This function normalises member-state codes: upper case, ``GR`` as ``EL``, ``GB`` as ``UK``.

    A comma separates codes, as in the request itself, so each one in a text
    such as ``"GR,FR"`` is normalised.

    Args:
        values (Values): One code or several.

    Returns:
        list[str]: The codes as the API spells them (see :func:`_filter`
        for an empty filter).
    """
    parts = [part for v in _as_list(values) for part in v.upper().split(",")]
    codes = _filter(None if values is None else parts, "member_states")
    return [_MEMBER_STATE_ALIASES.get(c, c) for c in codes]


def _blank(bound: Bound) -> bool:
    """
    This function tells whether a period bound was left out.

    Args:
        bound (Bound): The bound.

    Returns:
        bool: ``True`` for ``None`` or blank text.
    """
    return bound is None or not str(bound).strip()


def _label(bound: Bound) -> str:
    """
    This function returns a period bound as text, refusing a day that can be read two ways.

    ``01/09/2025`` is 1 September to the API and 9 January to pandas, which
    reads the month first when it can and the day first when it cannot.

    Args:
        bound (Bound): The bound.

    Returns:
        str: The bound as text.

    Raises:
        ValueError: For a day whose month is unclear, or with a two-digit year.
    """
    label = str(bound)
    if match := _YEAR_LAST.match(label):
        figures = {int(match[1]), int(match[2])}
        both_months = len(figures) > 1 and max(figures) <= 12  # ruff: ignore[magic-value-comparison] - months of a year
        if both_months or len(match[3]) == 2:  # ruff: ignore[magic-value-comparison] - a year without its century
            msg = (
                f"{label!r} can be read day first or month first: write the day "
                "as year-month-day, such as 2025-09-30."
            )
            raise ValueError(msg)
    return label


def _bounds(start: Bound, end: Bound) -> tuple[pd.Timestamp, pd.Timestamp] | None:
    """
    This function turns ``start``/``end`` into inclusive first and last days.

    A period label covers its period: ``end="2024"`` is 31 December 2024 and
    ``end="2024-06"`` 30 June 2024. No ``end`` means today; no ``start``
    means no date bounds at all.

    Args:
        start (Bound): First period or day.
        end (Bound): Last period or day.

    Returns:
        tuple[pd.Timestamp, pd.Timestamp] | None: ``(first day, last day)``,
        or ``None`` when no ``start`` is given.

    Raises:
        ValueError: For ``end`` without ``start``, an unparsable bound, a day
            such as ``01/09/2025`` (see :func:`_label`) or ``start`` after
            ``end``.
    """
    if _blank(start):
        if not _blank(end):
            msg = "Give a start with the end (or neither)."
            raise ValueError(msg)
        return None
    low = period_start(_label(start)).normalize()
    if _blank(end):
        high = pd.Timestamp.today().normalize()
    else:
        label = _label(end)
        stop = period_end(label)
        # A year, quarter or month ends just before the next one starts.
        high = (stop - pd.Timedelta(days=1)) if stop != period_start(label) else stop
        high = high.normalize()
    if low > high:
        msg = f"start ({low.date()}) is after end ({high.date()})."
        raise ValueError(msg)
    return low, high


def _year_chunks(
    low: pd.Timestamp, high: pd.Timestamp, years: int
) -> list[tuple[pd.Timestamp, pd.Timestamp]]:
    """
    This function splits an inclusive day range into chunks of whole calendar years.

    Args:
        low (pd.Timestamp): First day.
        high (pd.Timestamp): Last day.
        years (int): Calendar years per chunk.

    Returns:
        list[tuple[pd.Timestamp, pd.Timestamp]]: ``(first, last)`` days of
        each chunk, in order; together they cover the range exactly.
    """
    chunks: list[tuple[pd.Timestamp, pd.Timestamp]] = []
    first = low
    while first <= high:
        following = pd.Timestamp(year=first.year + years, month=1, day=1)
        last = min(following - pd.Timedelta(days=1), high)
        chunks.append((first, last))
        first = following
    return chunks


def _api_date(stamp: pd.Timestamp) -> str:
    """
    This function formats a day as the API expects it.

    Args:
        stamp (pd.Timestamp): The day.

    Returns:
        str: ``dd/mm/yyyy``.
    """
    return stamp.strftime(_API_DATE)
