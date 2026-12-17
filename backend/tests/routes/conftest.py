"""Keep route tests independent from a developer's local DB settings."""

import pytest


@pytest.fixture(autouse=True)
def route_test_mock_stores(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AUTH_PROVIDER", "mock")
    monkeypatch.setenv("NOTICES_PROVIDER", "mock")
    monkeypatch.setenv("FESTIVAL_DATA", "mock")
    monkeypatch.setenv("TRANSIT_PROVIDER", "mock")
    monkeypatch.setenv("VISIT_FORECAST_PROVIDER", "mock")
