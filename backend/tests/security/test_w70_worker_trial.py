"""운영 관리자 화면의 장애 시험이 권한·격리 조건을 지키는지 (R04 한태경).

- 관리자만, 시험 서버가 연결됐을 때만 시작할 수 있다.
- 시험은 API 안에서 돌지 않고 전용 워커로만 전달된다. 전용 워커는 시험 전용 DB·Redis가 아니면 켜지지 않는다.
- 배포 설정에서 시험 서버는 포트를 열지 않고, 내부 네트워크만 쓰며, 외부 API 키를 받지 않는다.
실제 네트워크·DB는 쓰지 않는다.
"""

import asyncio
from pathlib import Path
from unittest.mock import Mock
from uuid import uuid4

import pytest
import yaml
from fastapi.testclient import TestClient

from api.auth.tokens import AccessClaims
from api.deps import CurrentUser, get_current_user
from api.main import app
from api.routers.admin import operations

worker_trial = pytest.importorskip("api.services.worker_recovery_trial", reason="운영 장애 시험 기능이 없는 판")

TRIAL = "/api/v1/admin/operations/local-recovery-trial"
BODY = {"scenario": "DEMO_F1", "judge_mode": "rules"}
OVERLAY = Path(__file__).resolve().parents[3] / "docker/compose/compose.worker-trial.yaml"


@pytest.fixture
def prod(monkeypatch):
    # 실험 모드를 실수로 켠 운영 서버. 아래 두 가지는 불리기만 해도 실패한다.
    for name, value in {"APP_ENV": "prod", "HEALING_LAB_ENABLED": "true", "ROUTE_PROVIDER": "mock",
                        "DB_HOST": "db"}.items():
        monkeypatch.setenv(name, value)
    for name in ("HEALING_WORKER_TRIAL_URL", "HEALING_WORKER_TRIAL_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    http = Mock(side_effect=AssertionError("시험 서버에 연결함"))
    local = Mock(side_effect=AssertionError("API 안에서 시험을 시작함"))
    monkeypatch.setattr(worker_trial.httpx2, "AsyncClient", http)
    monkeypatch.setattr(operations, "LocalRecoveryTrial", local)
    with TestClient(app, raise_server_exceptions=False) as client:
        yield client, http, local
    app.dependency_overrides.pop(get_current_user, None)


def as_role(role):
    user = CurrentUser(AccessClaims(uuid4(), "test", 0), role, True) if role else None
    app.dependency_overrides[get_current_user] = lambda: user


def connect(monkeypatch):
    monkeypatch.setenv("HEALING_WORKER_TRIAL_URL", "http://worker-trial-control:8000/trial")  # 이 내부 주소만 받는다
    monkeypatch.setenv("HEALING_WORKER_TRIAL_TOKEN", "test-token")


@pytest.mark.parametrize(("role", "status"), [(None, 401), ("user", 403)])
def test_only_admin_can_use_trial_even_when_connected(prod, monkeypatch, role, status):
    client, http, local = prod
    connect(monkeypatch)
    as_role(role)
    responses = [client.get(TRIAL), client.get(f"{TRIAL}/history"),
                 client.post(TRIAL, json=BODY), client.post(f"{TRIAL}/{uuid4()}/stop")]

    assert [response.status_code for response in responses] == [status] * 4
    assert not http.called and not local.called


def test_admin_cannot_start_without_trial_server(prod):
    client, http, local = prod
    as_role("admin")

    assert client.get(TRIAL).json()["available"] is False
    history = client.get(f"{TRIAL}/history")
    assert (history.status_code, history.json()["error"]["code"]) == (403, "HEALING_LAB_DISABLED")
    for url in (TRIAL, f"{TRIAL}/{uuid4()}/stop"):
        response = client.post(url, json=BODY)
        assert (response.status_code, response.json()["error"]["code"]) == (503, "HEALING_WORKER_TRIAL_UNAVAILABLE")
    assert not http.called and not local.called


def test_connected_start_goes_to_worker_not_to_api_process(prod, monkeypatch):
    client, _http, local = prod
    connect(monkeypatch)
    sent = []

    async def request(method, suffix="", body=None):
        sent.append((method, suffix, body))
        trial = {"trial_id": str(uuid4()), "status": "running"} if method == "POST" else None
        return {"available": True, "supported_scenarios": ["DEMO_F1"], "trial": trial}

    monkeypatch.setattr(worker_trial, "_request", request)
    as_role("admin")

    assert client.post(TRIAL, json=BODY).status_code == 202
    assert [method for method, _suffix, _body in sent] == ["GET", "POST"]
    assert sent[1][2]["scenario"] == "DEMO_F1" and sent[1][2]["actor_user_id"]
    assert not local.called
    assert client.post(TRIAL, json={**BODY, "judge_mode": "model"}).status_code == 422  # AI 판단 모드는 받지 않음
    assert len(sent) == 2


def test_admin_history_reads_only_the_isolated_controller(prod, monkeypatch):
    client, _http, local = prod
    connect(monkeypatch)
    as_role("admin")
    trial_id = str(uuid4())
    items = [
        {"trial_id": trial_id, "status": "completed", "flow": "full",
         "started_at": "2026-12-28T00:00:00Z", "verified": True},
        {"trial_id": str(uuid4()), "status": "stopped", "flow": "sudden",
         "started_at": "2026-12-28T00:01:00Z", "verified": False},
    ]

    async def request(method, suffix):
        assert (method, suffix) == ("GET", "/history")
        return {"available": True, "items": items}

    monkeypatch.setattr(worker_trial, "_request", request)
    response = client.get(f"{TRIAL}/history")
    assert response.status_code == 200
    assert [(item["trial_id"], item["status"], item["verified"]) for item in response.json()["items"]] == [
        (item["trial_id"], item["status"], item["verified"]) for item in items
    ]
    assert not local.called


@pytest.mark.parametrize("token", [None, "right"])
def test_trial_controller_rejects_missing_or_wrong_token(monkeypatch, token):
    from api import worker_trial_control

    if token:
        monkeypatch.setenv("HEALING_WORKER_TRIAL_TOKEN", token)
    else:
        monkeypatch.delenv("HEALING_WORKER_TRIAL_TOKEN", raising=False)
    client = TestClient(worker_trial_control.app, raise_server_exceptions=False)
    for headers in ({}, {"Authorization": "Bearer "}, {"Authorization": "Bearer wrong"}):
        assert client.get("/trial", headers=headers).status_code == 401
        assert client.get("/trial/history", headers=headers).status_code == 401
        assert client.post("/trial", json={}, headers=headers).status_code == 401
        assert client.post(f"/trial/{uuid4()}/stop", json={}, headers=headers).status_code == 401


SAFE = {"APP_ENV": "local", "HEALING_LAB_ENABLED": "true", "ROUTE_PROVIDER": "mock", "FESTIVAL_DATA": "mock",
        "ASSISTANT_PROVIDER": "mock", "DB_HOST": "db", "DB_NAME": "noldaga_worker_trial",
        "REDIS_URL": "redis://worker-trial-redis:6379/0"}


@pytest.mark.parametrize(("name", "value"), [
    ("DB_NAME", "noldaga"), ("REDIS_URL", "redis://redis:6379/0"), ("ROUTE_PROVIDER", "real"),
    ("ASSISTANT_PROVIDER", "openai"), ("APP_ENV", "prod"),
])
def test_worker_refuses_service_database_and_real_providers(monkeypatch, name, value):
    from api.jobs import worker_trial_main

    check = Mock()
    monkeypatch.setattr(worker_trial_main, "check_database", check)
    for key, safe in SAFE.items():
        monkeypatch.setenv(key, safe)
    monkeypatch.setenv(name, value)
    with pytest.raises(RuntimeError, match="Dedicated trial settings"):
        asyncio.run(worker_trial_main.main())
    assert not check.called


def test_deployment_keeps_trial_services_isolated():
    config = yaml.safe_load(OVERLAY.read_text(encoding="utf-8"))
    trial = {name: service for name, service in config["services"].items() if name != "api"}
    internal = {name for name, network in config["networks"].items() if network.get("internal") is True}

    assert "worker-trial" in trial and "worker-trial-db" in trial
    for name, service in trial.items():
        assert not service.get("ports"), name
        assert set(service["networks"]) <= internal, name
        assert "env_file" not in service, name
        assert not [key for key in service.get("environment", {}) if key.endswith(("_API_KEY", "_APP_KEY"))], name
    # API는 시험 DB 네트워크에 들어가지 않는다
    assert "worker-trial-data" not in config["services"]["api"]["networks"]


def test_trial_history_records_all_scenarios_and_keeps_legacy_f1_key():
    from datetime import timedelta
    from uuid import uuid4

    from api import worker_trial_control as control

    trial_id = uuid4()
    record = control.TrialRecord(
        trial_id=trial_id,
        request=control.StartTrial(
            scenario="DEMO_A1", duration_s=30, judge_mode="rules", actor_user_id=uuid4(),
        ),
        expires_at=control.now() + timedelta(seconds=30),
        result={
            "status": "completed", "released_at": control.now(), "latency_verified": False,
            "incident_id": "inc-a21", "incident_detail": {"status_history": [], "final_mode": "normal_recovered"},
        },
    )

    item = control.trial_history_item(record)

    assert item is not None
    assert item.scenario == "DEMO_A1"
    assert item.incident_id == "inc-a21"
    assert item.incident_detail == {"status_history": [], "final_mode": "normal_recovered"}
    assert item.verified is True

    for final_mode in ("normal_recovered", "degraded", "alternate_source", "valid_cache"):
        record.result["incident_detail"]["final_mode"] = final_mode
        assert control.trial_history_item(record).verified is True

    record.result["status"] = "stopped"
    assert control.trial_history_item(record).verified is False
    record.result["status"] = "completed"
    record.result["incident_detail"]["final_mode"] = "unresolved"
    assert control.trial_history_item(record).verified is False

    record.request.scenario = "DEMO_F1"
    record.result["latency_verified"] = True
    assert control.trial_history_item(record).verified is True

    old_item = control.WorkerTrialHistoryItem(
        trial_id=uuid4(), status="completed", flow="full", started_at=control.now(), verified=True,
    )
    assert old_item.scenario == "DEMO_F1"
