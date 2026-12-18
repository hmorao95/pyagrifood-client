"""
This module runs the command-line interface as ``python -m pyagrifood``.

The ``pyagrifood-client`` console script runs the same :func:`pyagrifood.cli.cli`.
"""

from pyagrifood.cli import cli  # For the console-script entry point it runs

if __name__ == "__main__":
    cli()
