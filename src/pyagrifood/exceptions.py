"""
This module defines the exceptions raised by :mod:`pyagrifood`.

``RateLimitError`` comes from ``wrapkit`` and is raised when a client is asked
to go faster than :data:`pyagrifood.client.RATE_LIMIT`; it is re-exported
here. A failed request raises ``requests``' own errors.
"""

from __future__ import annotations  # For postponed evaluation of annotations

from typing import TYPE_CHECKING  # For imports needed only by the type checker

if TYPE_CHECKING:
    # Imported only for type checking; these names are used purely in annotations.
    import datetime as dt  # For the date bound type alias
    from collections.abc import Iterable  # For the filter values type alias

    #: A filter value: one code or several.
    type Values = str | int | Iterable[str | int] | None

    #: A period bound: a label (``2024``, ``2024-Q2``, ``2024-06``, a day) or a date.
    type Bound = str | int | dt.date | None

from wrapkit.http import RateLimitError  # For re-exporting wrapkit's rate-limit error

__all__ = ["RateLimitError"]
