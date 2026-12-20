"""
This module makes the Agri-food fixtures synthetic (run from anywhere: ``python make_synthetic.py``).

It reads the JSON files in this folder only for their shape and rewrites
every value field (prices, quantities, areas, yields, weights, trade values
and the error answers' time stamps) with a made-up value from a seeded random
generator, so the output does not depend on the values it finds: running it
again writes the same bytes. Nothing is fetched from the network.

Kept as they are: the keys, the codes, the labels (member states, products,
categories, stages, markets, units), the period fields the tests and the
fake service filter on (dates, weeks, months, years, marketing years), the
counters of the trade answers (``procedure``, ``preference``,
``coefficient``), the error messages, and the edge cases the parsing is
tested on: a missing price (``null``) and a zero (``0.0``, or ``"€,00"`` with
no integer part). A price string keeps its form: the euro sign or none, a
decimal point or comma, and its number of decimals.

Some fields are derived from others so each record adds up: ``kgPerHead``
from ``tonnes`` and ``heads``, ``yield`` from ``grossProduction`` and
``area``, ``unitValue`` from ``euroValue`` and ``kg``, and ``kgEquivalent``
from ``kg`` and ``coefficient``. In ``pigmeat_prices_new_year.json`` both
records (the same week under week 53 and week 1) share one price.
"""

from __future__ import annotations  # For postponed evaluation of annotations

import json  # For reading and writing the fixture files
import random  # For the seeded value generator
import re  # For reading the form of a price string
from pathlib import Path  # For the fixture folder path
from typing import Any  # For the JSON values

HERE = Path(__file__).parent

# Bump to draw a different set of values.
SEED = 20261220

# The range each made-up value is drawn from and its decimals (for numbers;
# a price string keeps its own), by file and field. A file's ``price`` may
# also be keyed by its unit.
RANGES: dict[str, dict[str, tuple[float, float, int]]] = {
    "beef_cuts_prices_month": {"price": (600.0, 900.0, 2)},
    "beef_prices": {"price": (450.0, 750.0, 2)},
    "beef_production": {"tonnes": (2.0, 30.0, 2), "heads": (5.0, 80.0, 2)},
    "cereal_prices": {"price": (90.0, 300.0, 2)},
    "cereal_production": {
        "grossProduction": (5000.0, 12000.0, 2),
        "area": (1000.0, 2500.0, 1),
    },
    "dairy_prices": {"price": (60.0, 700.0, 2)},
    "dairy_production": {"production": (5.0, 50.0, 2)},
    "fertiliser_prices": {"price": (200.0, 700.0, 0)},
    "fruitAndVegetable_pricesSupplyChain": {"price": (80.0, 250.0, 2)},
    "liveAnimal_prices": {
        "price|€/kg": (2.0, 6.0, 2),
        "price|€/head": (150.0, 450.0, 2),
    },
    "oilseeds_crops_prices": {"price": (200.0, 320.0, 2)},
    "oilseeds_prices": {"price": (380.0, 520.0, 2)},
    "oliveOil_prices": {"price": (300.0, 900.0, 2)},
    "pigmeat_prices": {
        "price|100 KG": (150.0, 250.0, 2),
        "price|P": (30.0, 110.0, 2),
    },
    "pigmeat_prices_new_year": {"price": (180.0, 220.0, 2)},
    "poultry_egg_prices": {"price": (200.0, 400.0, 2)},
    "poultry_prices": {"price": (150.0, 600.0, 2)},
    "rawMilk_prices": {"price": (40.0, 70.0, 2)},
    "rice_prices": {"price": (400.0, 1000.0, 2)},
    "sheepAndGoat_prices": {"price": (600.0, 900.0, 2)},
    "sugar_prices": {"price": (450.0, 650.0, 2), "weight": (1000.0, 900000.0, 2)},
    "taxud_weeklyData_export": {
        "euroValue": (20.0, 200.0, 2),
        "kg": (1.0, 20.0, 1),
    },
    "wine_prices": {"price": (30.0, 80.0, 2)},
}

# A price string: an optional euro sign, the integer part (empty in "€,00"),
# a decimal point or comma and the decimals.
_PRICE = re.compile(r"(?P<sign>€?)(?P<whole>\d*)(?P<sep>[.,])(?P<decimals>\d+)")


def _draw(rng: random.Random, low: float, high: float, decimals: int) -> float:
    """
    This function draws one made-up number.

    Args:
        rng (random.Random): The file's seeded generator.
        low (float): The smallest value.
        high (float): The largest value.
        decimals (int): The decimals to round to.

    Returns:
        float: The value, rounded.
    """
    return round(rng.uniform(low, high), decimals)


def _is_zero(value: Any) -> bool:
    """This function tells whether a value is a zero kept as an edge case."""
    if isinstance(value, str):
        match = _PRICE.fullmatch(value)
        return match is not None and not (match["whole"] + match["decimals"]).strip("0")
    return isinstance(value, float | int) and not isinstance(value, bool) and value == 0


def _value(rng: random.Random, old: Any, spec: tuple[float, float, int]) -> Any:
    """
    This function returns a made-up value in the form of the old one.

    Args:
        rng (random.Random): The file's seeded generator.
        old (Any): The value in the file: a price string or a number.
        spec (tuple[float, float, int]): The range and decimals to draw from.

    Returns:
        Any: A string in the old string's form, or a float.

    Raises:
        ValueError: If the old string is not a price.
    """
    low, high, decimals = spec
    if not isinstance(old, str):
        return float(_draw(rng, low, high, decimals))
    match = _PRICE.fullmatch(old)
    if match is None:
        msg = f"not a price: {old!r}"
        raise ValueError(msg)
    places = len(match["decimals"])
    text = f"{_draw(rng, low, high, places):.{places}f}"
    return match["sign"] + text.replace(".", match["sep"])


def _record(rng: random.Random, row: dict[str, Any], ranges: dict[str, Any]) -> None:
    """
    This function rewrites the value fields of one record in place.

    Args:
        rng (random.Random): The file's seeded generator.
        row (dict[str, Any]): The record.
        ranges (dict[str, Any]): The file's ranges, from :data:`RANGES`.
    """
    for key in list(row):
        spec = ranges.get(f"{key}|{row.get('unit')}") or ranges.get(key)
        if spec is None or row[key] is None or _is_zero(row[key]):
            continue
        row[key] = _value(rng, row[key], spec)
    if "kgPerHead" in row:
        row["kgPerHead"] = round(row["tonnes"] * 1000 / row["heads"], 2)
    if "yield" in row:
        row["yield"] = round(row["grossProduction"] / row["area"], 2)
    if "unitValue" in row:
        row["unitValue"] = round(row["euroValue"] / row["kg"], 2)
        row["kgEquivalent"] = round(row["kg"] * row["coefficient"], 1)


def _error(rng: random.Random, answer: dict[str, Any]) -> None:
    """This function gives an error answer a made-up time stamp."""
    if "timestamp" in answer:
        day, hour = rng.randint(1, 28), rng.randint(0, 23)
        minute, second = rng.randint(0, 59), rng.randint(0, 59)
        answer["timestamp"] = f"{day:02d}/11/2026 {hour:02d}:{minute:02d}:{second:02d}"


def build(name: str, data: Any) -> Any:
    """
    This function returns one fixture with its values made up.

    Args:
        name (str): The file name without ``.json``.
        data (Any): The file's JSON.

    Returns:
        Any: The same JSON with made-up values (lists of labels unchanged).
    """
    # Made-up test values, not cryptography; a str seed is stable across runs.
    rng = random.Random(f"{SEED}:{name}")  # ruff: ignore[suspicious-non-cryptographic-random-usage] - reproducible fake data
    if isinstance(data, dict):
        _error(rng, data)
        return data
    ranges = RANGES.get(name, {})
    for row in data:
        if isinstance(row, dict):
            _record(rng, row, ranges)
    if name == "pigmeat_prices_new_year":
        for row in data[1:]:
            row["price"] = data[0]["price"]
    return data


def main() -> None:
    """This function rewrites every JSON fixture in this folder."""
    for path in sorted(HERE.glob("*.json")):
        data = build(path.stem, json.loads(path.read_text("utf-8")))
        text = json.dumps(data, indent=1, ensure_ascii=False) + "\n"
        path.write_text(text, "utf-8", newline="\n")


if __name__ == "__main__":
    main()
