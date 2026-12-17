"""Shared pytest fixtures."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import pytest

from fakes import FakeAgrifood
from pyagrifood import AgrifoodClient, cli

if TYPE_CHECKING:
    from collections.abc import Iterator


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


@pytest.fixture(autouse=True)
def _close_cli_log_handlers() -> Iterator[None]:
    """Remove the handlers a CLI run attached, so no log file stays open."""
    yield
    logger = logging.getLogger("pyagrifood")
    for handler in list(logger.handlers):
        if getattr(handler, cli._CLI_HANDLER_FLAG, False):
            logger.removeHandler(handler)
            handler.close()
    logger.setLevel(logging.NOTSET)


@pytest.fixture
def fake() -> FakeAgrifood:
    """The fake service behind the ``client`` fixture."""
    return FakeAgrifood()


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch, fake: FakeAgrifood) -> AgrifoodClient:
    """A client answered by the fake service."""
    monkeypatch.setattr(
        AgrifoodClient,
        "_request",
        lambda self, endpoint, params=(): fake.request(endpoint, params),
    )
    return AgrifoodClient(requests_per_second=None)
