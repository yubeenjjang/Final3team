import os
import sys
from collections.abc import Mapping
from contextlib import asynccontextmanager
from ipaddress import ip_address
from pathlib import Path
from unittest.mock import AsyncMock

import dotenv
import pytest
from sqlalchemy import event
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool


def _ignore_dotenv(*args, **kwargs) -> bool:
    return False


# 하위 conftest도 import 중 앱을 불러오므로 시험 수집 전에 격리한다.
_test_environment = pytest.MonkeyPatch()
_test_environment.setattr(dotenv, "load_dotenv", _ignore_dotenv)
for name in (
    "ASSISTANT_PROVIDER", "AUTH_PROVIDER", "BUS_CROWD_PROVIDER", "CROWD_PROVIDER",
    "FACILITIES_PROVIDER", "FESTIVAL_DATA", "NOTICES_PROVIDER", "ROAD_TRAFFIC_PROVIDER",
    "ROUTE_PROVIDER", "TRAFFIC_INCIDENT_PROVIDER", "TRANSIT_PROVIDER",
    "VISIT_FORECAST_PROVIDER", "WEATHER_PROVIDER",
):
    _test_environment.setenv(name, "mock")
for name in ("ROUTE_STORE", "VISIT_FORECAST_STORE"):
    _test_environment.setenv(name, "memory")
for name in (
    "ASSISTANT_CROWD_DEMO_ENABLED", "ASSISTANT_ALLOW_MOCK_DATA", "HEALING_LAB_ENABLED",
    "METRO_ELEVATOR_LIVE", "ROUTE_DEMO_SCENARIOS", "SEOUL_CULTURE_ENABLED", "UTIC_ENABLED",
):
    _test_environment.setenv(name, "false")
for name in (
    "DATA_GO_KR_SERVICE_KEY", "KAKAO_REST_API_KEY", "OPENAI_API_KEY", "REDIS_URL",
    "SEOUL_OPEN_API_KEY", "SEOUL_SUBWAY_API_KEY", "TMAP_APP_KEY", "UTIC_API_KEY",
):
    _test_environment.delenv(name, raising=False)
# 로컬 프록시를 통한 외부 HTTP도 차단한다.
_test_environment.setenv("NO_PROXY", "*")
_test_environment.setenv("no_proxy", "*")


# API는 api.*를, 공통 DB 시험은 backend.*를 사용한다.
_BACKEND_DIR = Path(__file__).resolve().parents[1]
for path in (_BACKEND_DIR.parent, _BACKEND_DIR):
    sys.path.insert(0, str(path))


@pytest.fixture(autouse=True)
def reset_route_rate_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    from api.auth.state import MemoryAuthState
    from api.services import route_rate_limit

    monkeypatch.setattr(route_rate_limit, "state", MemoryAuthState())


@pytest.fixture
def use_user_db(monkeypatch):
    from shared.db import session as sessions

    def bind(url, *, role=None):
        engine = create_async_engine(url, poolclass=NullPool, hide_parameters=True)
        if role is not None:
            event.listen(engine.sync_engine, "begin", lambda db: db.exec_driver_sql(f"SET LOCAL ROLE {role}"))
        monkeypatch.setattr(sessions, "_user_engine", lambda: engine)
        return engine

    return bind


@pytest.fixture
def use_sqlite_user_session(monkeypatch):
    def bind(module, engine):
        checkout = AsyncMock()

        @asynccontextmanager
        async def session(user_id=None):
            assert user_id is None
            with engine.begin() as db:
                yield AsyncMock(connection=checkout, execute=AsyncMock(side_effect=db.execute))

        monkeypatch.setattr(module, "user_db_session", session)
        return checkout

    return bind


def _block_external_connections(config: pytest.Config) -> None:
    db_addresses = set()
    for name in ("TEST_DB_URL", "TEST_DB_APP_URL", "TEST_DB_MIGRATION_URL"):
        if not os.environ.get(name, "").strip():
            continue
        try:
            url = make_url(os.environ[name])
        except (ArgumentError, ValueError):
            continue
        if url.get_backend_name() == "postgresql" and url.host:
            db_addresses.add((url.host, str(url.port or 5432)))

    active = True

    def stop_guard() -> None:
        nonlocal active
        active = False

    def guard(event: str, args: tuple) -> None:
        if not active:
            return
        if event == "socket.getaddrinfo":
            host, port, *_ = args
        elif event in {"socket.connect", "socket.sendto", "socket.sendmsg"} and isinstance(args[1], tuple):
            host, port, *_ = args[1]
        else:
            return
        if isinstance(host, bytes):
            host = os.fsdecode(host)
        if not host or host == "localhost" or (host, str(port)) in db_addresses:
            return
        try:
            if ip_address(host).is_loopback:
                return
        except ValueError:
            pass
        # 공급자의 일반 예외 처리에 흡수되지 않도록 즉시 시험 실패로 처리한다.
        pytest.fail("시험에서 외부 연결을 시도했습니다. 외부 공급자의 응답을 모의 처리하세요.", pytrace=False)

    sys.addaudithook(guard)
    config.add_cleanup(stop_guard)


def pytest_configure(config: pytest.Config) -> None:
    config.add_cleanup(_test_environment.undo)
    _block_external_connections(config)
    config.addinivalue_line("markers", "db: 일회용 PostgreSQL DB를 사용하는 시험")


_MISSING_APP_URL_MESSAGE = (
    "DB 시험(@pytest.mark.db)을 실행하려면 TEST_DB_APP_URL 환경변수가 필요합니다.\n"
    "- 원인: TEST_DB_URL은 설정되어 있지만 TEST_DB_APP_URL이 비어 있습니다.\n"
    "- 이유: 권한 분리 규칙상 noldaga_service 계정은 `SET LOCAL ROLE noldaga_app`을 실행할 수 없어 "
    "noldaga_app 계정으로 직접 로그인해야 합니다.\n"
    "- 설정 예시: TEST_DB_APP_URL=postgresql+psycopg://noldaga_app:<비밀번호>@127.0.0.1:<포트>/noldaga\n"
    "- 근거 문서: backend/Doc/auth/IMP-PLAN.md (16행)"
)


def apply_db_test_guard(items: list[pytest.Item], environ: Mapping[str, str] | None = None) -> None:
    env = os.environ if environ is None else environ
    db_items = [item for item in items if item.get_closest_marker("db")]
    if not db_items:
        return
    if not env.get("TEST_DB_URL", "").strip():
        skip = pytest.mark.skip(reason="일회용 DB의 TEST_DB_URL이 없습니다.")
        for item in db_items:
            item.add_marker(skip)
        return
    if not env.get("TEST_DB_APP_URL", "").strip():
        pytest.exit(_MISSING_APP_URL_MESSAGE, returncode=pytest.ExitCode.USAGE_ERROR)


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    apply_db_test_guard(items)
