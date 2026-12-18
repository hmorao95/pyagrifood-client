"""This module tests :mod:`pyagrifood.datasets`: the dataset registry and its lookup."""

from __future__ import annotations  # For postponed evaluation of annotations

import pytest  # For the expected errors

from pyagrifood import DATASETS, datasets  # For the registry and its lookup


def test_dataset_lookup() -> None:
    """This function checks that keys ignore case and hyphens; production keys may drop their suffix."""
    assert datasets._dataset("Cereals").key == "cereals"
    assert datasets._dataset("raw-milk", "prices").key == "raw_milk"
    assert datasets._dataset("cereals", "production").key == "cereals_production"
    assert datasets._dataset("dairy_production", "production").key == "dairy_production"
    assert datasets._dataset("beef_production").kind == "production"
    with pytest.raises(ValueError, match="Unknown prices 'cereals_production'"):
        datasets._dataset("cereals_production", "prices")
    with pytest.raises(ValueError, match="Unknown production 'wine'"):
        datasets._dataset("wine", "production")
    with pytest.raises(ValueError, match="Unknown dataset 'nosuch'"):
        datasets._dataset("nosuch")


def test_registry_is_consistent() -> None:
    """This function checks that every code list belongs to a filter; filters and measures are unique."""
    for spec in DATASETS.values():
        assert set(spec.code_lists) <= set(spec.params), spec.key
        assert len(set(spec.params.values())) == len(spec.filters), spec.key
        assert spec.kind in {"prices", "production"}
        assert spec.period in {"dates", "years", "none"}
        assert ("measure" in spec.dims) == (spec.kind == "production")
        assert len({m.column for m in spec.measures}) == len(spec.measures)
    assert DATASETS["eggs"].params["weeks"] == "weekNumbers"
    assert DATASETS["oilseeds_production"].params["crop_type"] == "type"
