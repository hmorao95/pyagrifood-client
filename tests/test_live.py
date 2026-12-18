"""This module holds a live smoke test against the real Agri-food API (opt in with ``-m live``)."""

from __future__ import annotations  # For postponed evaluation of annotations

import pandas as pd  # For the expected dates
import pytest  # For the live marker

from pyagrifood import AgrifoodClient  # For the client under test


@pytest.mark.live
def test_live_prices() -> None:
    """This function checks that French wheat prices and the cereal products come from the real API."""
    client = AgrifoodClient()
    assert "BLTPAN" in set(client.codes("cereals", "product_codes")["product_code"])
    wheat = client.cereal_prices(
        "2025-09-01", "2025-09-14", "FR", product_codes="BLTPAN", tidy=True
    )
    assert set(wheat["date"]) == {
        pd.Timestamp("2025-09-01"),
        pd.Timestamp("2025-09-08"),
    }
    assert wheat["value"].between(100, 500).all()
    pigs = client.pigmeat_prices(
        "2024-12-30", "2025-01-05", "ES", pig_classes="R", tidy=True
    )
    assert len(pigs) == 1
