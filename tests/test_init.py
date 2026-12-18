"""This module tests the package interface: versions."""

from __future__ import annotations  # For postponed evaluation of annotations

from pathlib import Path  # For the repository root


def test_version_matches_citation() -> None:
    """This function checks that the version in pyproject.toml and CITATION.cff agree."""
    root = Path(__file__).resolve().parents[1]
    pyproject = (root / "pyproject.toml").read_text("utf-8")
    citation = (root / "CITATION.cff").read_text("utf-8")
    version = pyproject.split('version = "', 1)[1].split('"', 1)[0]
    assert f'version: "{version}"' in citation
