"""
The fake Agri-food service and HTTP stubs shared by the tests.

:class:`FakeAgrifood` answers the client from the trimmed answers in
``tests/fixtures`` and mimics the API's filters; :class:`FakeSession` and
:class:`FakeResponse` stand in for ``requests`` underneath the client.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

import pandas as pd

FIXTURES = Path(__file__).parent / "fixtures"


def load(name: str) -> Any:
    """Read one fixture file."""
    return json.loads((FIXTURES / f"{name}.json").read_text("utf-8"))


def day(text: str) -> pd.Timestamp:
    """Parse an API date."""
    return pd.Timestamp(pd.to_datetime(text, format="%d/%m/%Y"))


class FakeAgrifood:
    """An in-memory stand-in for the Agri-food services."""

    def __init__(self) -> None:
        """Start with no overrides; fixtures are read on demand."""
        self.calls: list[tuple[str, dict[str, str]]] = []
        self.tables: dict[str, list[Any]] = {}

    def last(self, endpoint: str | None = None) -> dict[str, str]:
        """The parameters of the last request (to one service)."""
        return next(q for e, q in reversed(self.calls) if endpoint in {None, e})

    def rows(self, endpoint: str) -> list[Any]:
        """The full table behind one service."""
        if endpoint in self.tables:
            return self.tables[endpoint]
        file = FIXTURES / f"{endpoint.replace('/', '_')}.json"
        if not file.exists():
            msg = f"Agri-food API error (HTTP 404) for {endpoint}: Runtime Error"
            raise RuntimeError(msg)
        return cast("list[Any]", json.loads(file.read_text("utf-8")))

    @staticmethod
    def _keep(row: dict[str, Any], query: dict[str, str]) -> bool:
        """Whether a row passes the member-state, year and date filters."""
        states = query.get("memberStateCodes")
        if states and row.get("memberStateCode") not in states.split(","):
            return False
        years = query.get("years")
        if years and "year" in row and str(row["year"]) not in years.split(","):
            return False
        if "beginDate" in query:
            low, high = day(query["beginDate"]), day(query["endDate"])
            return bool(day(row["beginDate"]) >= low and day(row["endDate"]) <= high)
        return True

    def request(self, endpoint: str, params: Any = ()) -> list[Any] | None:
        """Answer one request like the portal would."""
        query = dict(params)
        self.calls.append((endpoint, query))
        rows = [
            r
            for r in self.rows(endpoint)
            if not isinstance(r, dict) or self._keep(r, query)
        ]
        return rows or None
