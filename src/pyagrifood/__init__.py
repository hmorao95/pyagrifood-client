"""
Public package interface for :mod:`pyagrifood`.

This package wraps the API of the European Commission's Agri-food Data Portal
(DG AGRI), which publishes EU market data: weekly and monthly prices by
product, member state and market stage for cereals, oilseeds, meat, eggs,
dairy, fruit and vegetables, olive oil, wine, sugar, rice and fertilisers,
production volumes and weekly extra-EU trade. The implementation lives in the
modules :mod:`pyagrifood.client` (the client), :mod:`pyagrifood.cli` (the
command line), :mod:`pyagrifood.exceptions`, :mod:`pyagrifood.models`,
:mod:`pyagrifood.datasets`, :mod:`pyagrifood.query`, :mod:`pyagrifood.frames`
and :mod:`pyagrifood.incremental`; the names most callers need are
re-exported here, so ``from pyagrifood import AgrifoodClient`` is enough.

Exports:
    AgrifoodClient: The client for prices, production, trade and code lists.
    Dataset: Immutable description of one price or production series.
    Measure: One value column of a dataset and its unit.
    CodeList: A service listing the values a filter accepts.
    DATASETS: The price and production series by key.
    MEMBER_STATES: Member-state codes as the API spells them.
    BASE_URL: Root of the Agri-food API.
    RATE_LIMIT: The request limit every client keeps to (one per second).
    RateLimitError: Raised when a client is asked to go faster.
    main: Entry point for the ``python-fire`` command-line interface.
"""

from __future__ import annotations

from pyagrifood.cli import main
from pyagrifood.client import BASE_URL, RATE_LIMIT, AgrifoodClient
from pyagrifood.datasets import DATASETS, MEMBER_STATES
from pyagrifood.exceptions import RateLimitError
from pyagrifood.models import CodeList, Dataset, Measure

#: The package version (kept equal to pyproject.toml and CITATION.cff).
__version__ = "0.2.0"

__all__ = [
    "BASE_URL",
    "DATASETS",
    "MEMBER_STATES",
    "RATE_LIMIT",
    "AgrifoodClient",
    "CodeList",
    "Dataset",
    "Measure",
    "RateLimitError",
    "main",
]
