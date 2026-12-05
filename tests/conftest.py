"""Shared pytest fixtures."""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def sleeps(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """
    Record wrapkit's sleeps instead of sleeping, with a fresh throttle budget.

    Every client shares one throttle budget per process (one request per
    second), so without this the suite would wait a second per request and
    one test's last request would delay the next test's first.

    Args:
        monkeypatch (pytest.MonkeyPatch): Patches ``time.sleep`` and the
            shared throttle state in ``wrapkit.http``.

    Returns:
        list[float]: The seconds each sleep asked for, in order.
    """
    recorded: list[float] = []
    monkeypatch.setattr("wrapkit.http.time.sleep", recorded.append)
    monkeypatch.setattr("wrapkit.http._SHARED", {})
    return recorded
