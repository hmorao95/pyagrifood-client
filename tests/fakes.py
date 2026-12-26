"""
This module provides the fake Agri-food service and HTTP stubs shared by the tests.

:class:`FakeAgrifood` answers the client from the synthetic answers in
``tests/fixtures`` and mimics the API's filters; :class:`FakeSession` and
:class:`FakeResponse` stand in for ``requests`` underneath the client.
"""

from __future__ import annotations  # For postponed evaluation of annotations

import json  # For reading the fixture files
from pathlib import Path  # For the fixtures folder
from typing import Any, cast  # For the JSON values and narrowing them

import pandas as pd  # For parsing API dates

FIXTURES = Path(__file__).parent / "fixtures"


def load(name: str) -> Any:
    """This function reads one fixture file."""
    return json.loads((FIXTURES / f"{name}.json").read_text("utf-8"))


def day(text: str) -> pd.Timestamp:
    """This function parses an API date."""
    return pd.Timestamp(pd.to_datetime(text, format="%d/%m/%Y"))


def fruit_veg_rows() -> list[dict[str, Any]]:
    """This function returns weekly and monthly prices of one series; a week and a month begin on 1 September."""
    row = {**load("fruitAndVegetable_pricesSupplyChain")[0], "memberStateCode": "AT"}
    periods = [
        ("Month", 9, "01/09/2025", "30/09/2025", "€40.00"),
        ("Week", 36, "01/09/2025", "07/09/2025", "€30.00"),
        ("Week", 37, "08/09/2025", "14/09/2025", "€31.00"),
        ("Month", 10, "01/10/2025", "31/10/2025", "€50.00"),
        ("Week", 41, "06/10/2025", "12/10/2025", "€32.00"),
    ]
    return [
        {
            **row,
            "periodType": kind,
            "period": period,
            "beginDate": begin,
            "endDate": end,
            "price": price,
        }
        for kind, period, begin, end, price in periods
    ]


#: The one category of dairy production known to hold commas, and a semicolon.
BUTTER = (
    "Butter, incl. dehydrated butter and ghee, and other fats and oils derived from "
    "milk; dairy spreads"
)
#: Another category of dairy production.
ACIDIFIED = "Acidified milk (yoghurts and other)"


def dairy_rows(category: str, months: int = 12) -> list[dict[str, Any]]:
    """This function returns monthly dairy production of one category from January 2025 on."""
    row = {**load("dairy_production")[1], "category": category}
    return [{**row, "month": month} for month in range(1, months + 1)]


class FakeAgrifood:
    """This class is an in-memory stand-in for the Agri-food services."""

    def __init__(self) -> None:
        """This method starts with no overrides; fixtures are read on demand."""
        self.calls: list[tuple[str, dict[str, str]]] = []
        self.tables: dict[str, list[Any]] = {}

    def last(self, endpoint: str | None = None) -> dict[str, str]:
        """This method returns the parameters of the last request (to one service)."""
        return next(q for e, q in reversed(self.calls) if endpoint in {None, e})

    def rows(self, endpoint: str) -> list[Any]:
        """This method returns the full table behind one service."""
        if endpoint in self.tables:
            return self.tables[endpoint]
        file = FIXTURES / f"{endpoint.replace('/', '_')}.json"
        if not file.exists():
            msg = f"Agri-food API error (HTTP 404) for {endpoint}: Runtime Error"
            raise RuntimeError(msg)
        return cast("list[Any]", json.loads(file.read_text("utf-8")))

    @staticmethod
    def _keep(row: dict[str, Any], query: dict[str, str]) -> bool:
        """This method tells whether a row passes the member-state, year and date filters."""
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
        """This method answers one request like the portal would."""
        query = dict(params)
        self.calls.append((endpoint, query))
        rows = [
            r
            for r in self.rows(endpoint)
            if not isinstance(r, dict) or self._keep(r, query)
        ]
        if endpoint == "dairy/production" and "categories" in query:
            # The service splits at every comma, those inside a name included.
            names = query["categories"].split(",")
            rows = [r for r in rows if r["category"] in names]
        return rows or None
