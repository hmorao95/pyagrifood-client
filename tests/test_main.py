"""This module tests ``python -m pyagrifood`` and the console-script entry point."""

from __future__ import annotations  # For postponed evaluation of annotations

import importlib  # For importing the __main__ module
from typing import TYPE_CHECKING  # For imports needed only by the type checker

from pyagrifood import cli  # For the CLI module

if TYPE_CHECKING:
    import pytest  # For the MonkeyPatch type hint


def test_module_entry_point_runs_the_console_script() -> None:
    """This function checks that ``python -m pyagrifood`` runs the same ``cli()`` as the console script."""
    entry = importlib.import_module("pyagrifood.__main__")
    assert entry.cli is cli.cli


def test_cli_runs_main(monkeypatch: pytest.MonkeyPatch) -> None:
    """This function checks that ``cli()`` runs ``main()``."""
    calls: list[str] = []
    monkeypatch.setattr(cli, "main", lambda: calls.append("main"))
    cli.cli()
    assert calls == ["main"]
