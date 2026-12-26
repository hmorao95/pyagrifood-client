"""This module defines the records of :mod:`pyagrifood`: :class:`Dataset`, :class:`Measure` and :class:`CodeList`."""

from __future__ import annotations  # For postponed evaluation of annotations

from dataclasses import dataclass  # For the immutable registry types
from typing import TYPE_CHECKING  # For imports needed only by the type checker

if TYPE_CHECKING:
    # Imported only for type checking; these names are used purely in annotations.
    import datetime as dt  # For the date bound type alias
    from collections.abc import Iterable  # For the filter values type alias

    #: A filter value: one code or several.
    type Values = str | int | Iterable[str | int] | None

    #: A period bound: a label (``2024``, ``2024-Q2``, ``2024-06``, a day) or a date.
    type Bound = str | int | dt.date | None


# --------------------------------------------------------------------------- #
# The dataset registry
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Measure:
    """
    This class describes one value column of a dataset and where its unit comes from.

    Attributes:
        column (str): The snake_case value column (``price``, ``tonnes``).
        unit (str | None): A fixed unit, when the answer carries none.
        unit_column (str | None): The column holding each row's unit.
    """

    column: str
    unit: str | None = None
    unit_column: str | None = None


@dataclass(frozen=True)
class CodeList:
    """
    This class is a service that lists the values a filter accepts.

    Attributes:
        endpoint (str): The service below :data:`BASE_URL`.
        column (str): Column name used when the service answers plain strings.
        commas (bool): Whether a value of the list holds commas. The API
            separates several values at commas, so it cannot be asked for such
            a value: the client leaves the filter out and selects the rows.
    """

    endpoint: str
    column: str
    commas: bool = False


@dataclass(frozen=True)
class Dataset:
    """
    This class describes one price or production series of the portal.

    Attributes:
        key (str): Short name used throughout the package (``cereals``).
        kind (str): ``prices`` or ``production``.
        sector (str): The portal's sector (``cereals``, ``beef``, ...).
        endpoint (str): The service below :data:`BASE_URL`.
        title (str): Human-readable description.
        frequency (str): ``weekly``, ``monthly`` or ``annual``.
        filters (tuple[tuple[str, str], ...]): Python filter name and API
            parameter, in the order they are sent.
        dims (tuple[str, ...]): The dimension columns of the tidy shape; with
            ``date``, the upsert key of :meth:`AgrifoodClient.update_csv`.
        measures (tuple[Measure, ...]): The value columns.
        codes (tuple[tuple[str, CodeList], ...]): Filter name and its code list.
        period (str): How ``start``/``end`` reach the API: ``dates``
            (``beginDate``/``endDate``), ``years`` (the ``years`` filter) or
            ``none`` (filtered after download).
        dates (str): Where a row's ``date`` comes from: ``begin_date``,
            ``year_month`` (``year`` and ``month``) or ``ym`` (``2024/09``).
        member_states (bool): Whether the service takes ``memberStateCodes``.
    """

    key: str
    kind: str
    sector: str
    endpoint: str
    title: str
    frequency: str
    filters: tuple[tuple[str, str], ...]
    dims: tuple[str, ...]
    measures: tuple[Measure, ...]
    codes: tuple[tuple[str, CodeList], ...] = ()
    period: str = "dates"
    dates: str = "begin_date"
    member_states: bool = True

    @property
    def params(self) -> dict[str, str]:
        """
        This method maps each Python filter name to its API parameter.

        Returns:
            dict[str, str]: ``{"product_codes": "productCodes", ...}``.
        """
        return dict(self.filters)

    @property
    def code_lists(self) -> dict[str, CodeList]:
        """
        This method maps each filter that has a code list to it.

        Returns:
            dict[str, CodeList]: ``{"product_codes": CodeList(...), ...}``.
        """
        return dict(self.codes)
