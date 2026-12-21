"""운영(APP_ENV=prod)에서는 시연 스위치가 켜져 있어도 무시되는지 (가드레일 설계서 부록 B.2-3).

실제 경로 API(TMAP·카카오)는 부르지 않고, 요청을 어느 쪽(실제/시연)으로 보낼지 정하는 함수만 본다.
현장 시연 축제(ONSITE_DEMO_FESTIVAL_IDS)의 prod 무시는 tests/api/test_onsite_glow.py·test_onsite_bingo.py가 확인한다.
"""
import pytest
from starlette.requests import Request

from api.routers.routes.routes import uses_real_route_request


def _request(with_header: bool) -> Request:
    headers = [(b"x-mock-scenario", b"timeout")] if with_header else []
    return Request({"type": "http", "method": "POST", "path": "/api/v1/routes/return", "headers": headers})


@pytest.fixture
def demo_on(monkeypatch):
    monkeypatch.setenv("ROUTE_PROVIDER", "real")
    monkeypatch.setenv("ROUTE_DEMO_SCENARIOS", "true")


def test_mock_scenario_header_is_ignored_in_prod(demo_on, monkeypatch):
    monkeypatch.setenv("APP_ENV", "prod")
    assert uses_real_route_request(_request(with_header=True)) is True


def test_mock_scenario_header_works_only_outside_prod(demo_on, monkeypatch):
    monkeypatch.setenv("APP_ENV", "local")
    assert uses_real_route_request(_request(with_header=True)) is False
    assert uses_real_route_request(_request(with_header=False)) is True
