"""
Module entry point enabling ``python -m pyagrifood``.

Running the package as a module delegates to :func:`pyagrifood.core.main`,
which launches the Fire-generated command-line interface, the same as the
``pyagrifood-client`` console script.
"""

from __future__ import annotations

from pyagrifood.core import main

if __name__ == "__main__":
    main()
