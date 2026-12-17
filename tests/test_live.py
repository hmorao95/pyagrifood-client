"""Live smoke test against the real Agri-food API (opt in with ``-m live``)."""

from __future__ import annotations

import pandas as pd
import pytest

from pyagrifood import AgrifoodClient


@pytest.mark.live
def test_live_prices() -> None:
    """French wheat prices and the cereal products from the real API."""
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
