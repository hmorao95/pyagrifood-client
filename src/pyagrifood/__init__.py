"""
This module defines the public package interface of :mod:`pyagrifood`.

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

from __future__ import annotations  # For postponed evaluation of annotations

from pyagrifood.cli import main  # For re-exporting the CLI entry point
from pyagrifood.client import (
    BASE_URL,  # For re-exporting the API root
    RATE_LIMIT,  # For re-exporting the request limit
    AgrifoodClient,  # For re-exporting the client
)
from pyagrifood.datasets import (
    DATASETS,  # For re-exporting the dataset registry
    MEMBER_STATES,  # For re-exporting the member-state codes
)
from pyagrifood.exceptions import RateLimitError  # For re-exporting the rate error
from pyagrifood.models import (
    CodeList,  # For re-exporting the code-list record
    Dataset,  # For re-exporting the dataset record
    Measure,  # For re-exporting the measure record
)

#: The package version (kept equal to pyproject.toml and CITATION.cff).
__version__ = "0.3.0"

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
