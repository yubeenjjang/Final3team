import asyncio
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import httpx2
import pytest
from sqlalchemy.exc import OperationalError

from api.auth.tokens import AccessClaims
from api.deps import CurrentUser, get_current_user
from api.main import app
from api.providers import festival_source, traffic_incidents
from api.services import api_integration_status as status

PATH = "/api/v1/admin/operations/api-status"


def test_kakao_places_reports_daily_quota_without_spending_it(monkeypatch, tmp_path):
    monkeypatch.setenv("FACILITIES_PROVIDER", "real")
    monkeypatch.setenv("KAKAO_REST_API_KEY", "test-key")
    monkeypatch.setenv("ROUTE_QUOTA_FILE", str(tmp_path / "quota.json"))
    monkeypatch.setenv("ROUTE_KAKAO_LOCAL_DAILY_LIMIT", "1")
    quota = status.QuotaGuard()

    def integration():
        configured = next(item for item in status._configured_integrations() if item.id == "kakao_places")
        return status._apply_config_metadata(configured)

    assert integration().call_availability == "callable"
    assert quota.try_acquire("kakao_local")
    item = integration()
    assert item.call_availability == "quota_exhausted"
    assert item.error_code == "QUOTA_EXHAUSTED"
    assert quota.status()["kakao_local"]["used"] == 1


@pytest.fixture
def actor():
    def override(role):
        app.dependency_overrides[get_current_user] = lambda: (
            CurrentUser(AccessClaims(uuid4(), "test", 0), role, True) if role else None
        )

    yield override
    app.dependency_overrides.pop(get_current_user, None)


@pytest.mark.parametrize(("role", "http_status"), [(None, 401), ("user", 403), ("operator", 403)])
def test_requires_admin(client, actor, monkeypatch, role, http_status):
    actor(role)
    database = Mock()
    monkeypatch.setattr(status, "service_db_session", database)
    assert client.get(PATH).status_code == http_status
    database.assert_not_called()


def test_admin_sees_modes_and_collection_history(client, actor, monkeypatch):
    actor("admin")
    monkeypatch.setenv("ROUTE_PROVIDER", "real")
    monkeypatch.setenv("TMAP_APP_KEY", "fixture-key")
    monkeypatch.setenv("KAKAO_REST_API_KEY", "")
    monkeypatch.setenv("WEATHER_PROVIDER", "mock")
    monkeypatch.setenv("ASSISTANT_PROVIDER", "db")
    checked_at = datetime(2026, 12, 16, 1, 2, tzinfo=timezone.utc)
    db = Mock()
    db.execute.return_value.all.return_value = [("tourapi", checked_at, "failed", checked_at)]

    @contextmanager
    def session():
        yield db

    monkeypatch.setattr(status, "service_db_session", session)
    response = client.get(PATH)
    assert response.status_code == 200
    assert "fixture-key" not in response.text
    rows = {row["id"]: row for row in response.json()}
    assert rows["tmap"]["mode"] == "live"
    assert rows["tmap"]["observation"] == "unknown"
    assert rows["kakao_mobility"]["mode"] == "not_configured"
    assert rows["kma"]["mode"] == "mock"
    assert rows["openai"]["mode"] == "worker"
    assert rows["tourapi"]["observation"] == "failed"
    assert datetime.fromisoformat(rows["tourapi"]["last_collection_success_at"]) == checked_at
    assert rows["seoul_culture"]["observation"] == "unknown"
    assert rows["seoul_culture"]["last_collection_success_at"] is None


def test_admin_can_read_modes_when_collection_history_is_unavailable(client, actor, monkeypatch):
    actor("admin")
    monkeypatch.setenv("ROUTE_PROVIDER", "mock")

    @contextmanager
    def session():
        raise OperationalError(None, None, RuntimeError("fixture database error"))
        yield

    monkeypatch.setattr(status, "service_db_session", session)
    response = client.get(PATH)
    assert response.status_code == 200
    assert "fixture database error" not in response.text
    rows = {row["id"]: row for row in response.json()}
    assert rows["tmap"]["mode"] == "mock"
    assert rows["tourapi"]["observation"] == rows["seoul_culture"]["observation"] == "unavailable"


@pytest.mark.parametrize(("route", "bus", "key", "tmap_mode", "bus_mode"), [
    ("kakao_car", "real", "fixture-key", "unused", "unused"),
    ("kakao_car", "mock", "fixture-key", "unused", "unused"),
    ("mock", "real", "fixture-key", "mock", "unused"),
    ("mock", "mock", "", "mock", "mock"),
    ("real", "real", "fixture-key", "live", "live"),
    ("real", "real", "", "live", "not_configured"),
])
def test_route_configuration_controls_provider_usage(monkeypatch, route, bus, key, tmap_mode, bus_mode):
    monkeypatch.setenv("ROUTE_PROVIDER", route)
    monkeypatch.setenv("BUS_CROWD_PROVIDER", bus)
    monkeypatch.setenv("TMAP_APP_KEY", "fixture-key")
    monkeypatch.setenv("DATA_GO_KR_SERVICE_KEY", key)

    modes = {row.id: row.mode for row in status._configured_integrations()}
    assert modes["tmap"] == tmap_mode
    assert modes["bus_crowd"] == bus_mode


@pytest.mark.parametrize("observation", ["success", "partial", "failed", "unknown"])
def test_admin_reads_last_live_provider_result(client, actor, monkeypatch, observation):
    actor("admin")
    monkeypatch.setenv("ROAD_TRAFFIC_PROVIDER", "real")
    monkeypatch.setenv("SEOUL_OPEN_API_KEY", "fixture-key")
    checked_at = datetime(2026, 12, 17, 1, 2, tzinfo=timezone.utc)
    db = Mock()
    db.execute.return_value.all.return_value = []

    @contextmanager
    def session():
        yield db

    monkeypatch.setattr(status, "service_db_session", session)
    monkeypatch.setattr(status.api_call_status, "read_results", lambda: (
        {} if observation == "unknown" else {"seoul_road": (observation, checked_at)}
    ))
    response = client.get(PATH)
    assert response.status_code == 200
    road = next(item for item in response.json() if item["id"] == "seoul_road")
    assert road["observation"] == observation
    if observation == "unknown":
        assert road["last_checked_at"] is None
    else:
        assert datetime.fromisoformat(road["last_checked_at"]) == checked_at


def test_admin_reads_utic_and_worker_results_only_for_enabled_integrations(client, actor, monkeypatch):
    actor("admin")
    monkeypatch.setenv("UTIC_ENABLED", "true")
    monkeypatch.setenv("UTIC_API_KEY", "fixture-key")
    monkeypatch.setenv("TRAFFIC_INCIDENT_PROVIDER", "mock")
    monkeypatch.setenv("ASSISTANT_PROVIDER", "db")
    monkeypatch.setenv("ROUTE_PROVIDER", "mock")
    checked_at = datetime(2026, 12, 17, 1, 2, tzinfo=timezone.utc)
    db = Mock()
    db.execute.return_value.all.return_value = []

    @contextmanager
    def session():
        yield db

    monkeypatch.setattr(status, "service_db_session", session)
    monkeypatch.setattr(status.api_call_status, "read_results", lambda: {
        "utic": ("failed", checked_at),
        "openai": ("success", checked_at),
        "tmap": ("success", checked_at),
    })
    response = client.get(PATH)
    assert response.status_code == 200
    rows = {row["id"]: row for row in response.json()}
    assert set(rows) == {*status.api_call_status.TRACKED, "tourapi", "seoul_culture"}
    assert rows["utic"]["observation"] == "failed"
    assert rows["seoul_incident"]["mode"] == "mock"
    assert datetime.fromisoformat(rows["utic"]["last_checked_at"]) == checked_at
    assert rows["openai"]["mode"] == "worker"
    assert rows["openai"]["observation"] == "success"
    assert rows["tmap"]["mode"] == "mock"
    assert rows["tmap"]["observation"] == "unknown"
    assert rows["tmap"]["last_checked_at"] is None


def test_utic_refresh_records_success_and_failure_with_cache_freshness(monkeypatch):
    monkeypatch.setenv("UTIC_REFRESH_S", "0.001")
    now = datetime(2026, 12, 17, tzinfo=timezone.utc)
    client = Mock()
    client.now.side_effect = [now, now + timedelta(seconds=60), now + timedelta(seconds=180)]
    client.request = AsyncMock(side_effect=[
        [], festival_source.FestivalSourceError(), festival_source.FestivalSourceError(), asyncio.CancelledError(),
    ])
    store = traffic_incidents.MemoryUticSnapshotStore()
    record = AsyncMock()
    monkeypatch.setattr(traffic_incidents, "record_result", record)

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(traffic_incidents.refresh_utic(client, store))

    assert [call.args for call in record.await_args_list] == [
        ("utic", "success"), ("utic", "partial"), ("utic", "failed"),
    ]
    assert record.await_args_list[0].kwargs["checked_at"] == now
    assert asyncio.run(store.read()).observed_at == now


@pytest.mark.parametrize(("source", "integration"), [
    ("seoul_bus_station", "seoul_bus"),
    ("seoul_bus_arrival", "seoul_bus"),
    ("seoul_subway", "seoul_subway"),
    ("tago_stop", "tago"),
    ("tago_bus", "tago"),
    ("kma", "kma"),
    ("visit_forecast", "visit_forecast"),
    ("region_demand", "visit_forecast"),
])
def test_festival_source_records_parsed_provider_outcomes(monkeypatch, source, integration):
    monkeypatch.setenv("DATA_GO_KR_SERVICE_KEY", "fixture-key")
    quota = Mock()
    quota.try_acquire.return_value = True
    record = AsyncMock()
    monkeypatch.setattr(festival_source, "record_result", record)

    def upstream(_):
        return httpx2.Response(200, json={"items": []})

    client = festival_source.FestivalSource(transport=httpx2.MockTransport(upstream))
    monkeypatch.setattr(client, "_quota", quota)

    async def load() -> list:
        return await client.request(source, "https://fixture.example", lambda body: body["items"])

    async def check():
        # A valid empty result is a successful request. A cache hit does not record another.
        assert await client.cached(source, "fixture", 60, load) == []
        assert await client.cached(source, "fixture", 60, load) == []
        record.assert_awaited_once_with(integration, "success")
        with pytest.raises(festival_source.FestivalSourceError):
            await client.request(source, "https://fixture.example", lambda body: body["missing"], retry=False)

    asyncio.run(check())
    assert [call.args for call in record.await_args_list] == [(integration, "success"), (integration, "failed")]
