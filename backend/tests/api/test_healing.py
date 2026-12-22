"""DB 없이 A15~A19 HTTP 계약과 Diagnosis 집계의 경계값을 확인합니다."""

import json
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy.exc import DBAPIError, SQLAlchemyError, TimeoutError as DBPoolTimeout

from api.auth.tokens import AccessClaims
from api.deps import CurrentUser, get_current_user
from api.errors import ApiError
from api.main import app
from api.repositories import healing as store
from api.schemas.healing import MetricSummary, MetricsResult, StopCondition
from api.services import healing

ADMIN = "/api/v1/admin"
INCIDENT = f"{ADMIN}/incidents/inc_Test01"
METRICS = f"{ADMIN}/route-metrics"
ALLOWED = f"{INCIDENT}/allowed-actions"
PLANS = f"{INCIDENT}/recovery-plans"
BODY = {
    "decision": "select", "action": "bounded_queue_adjust", "reasons": ["내부 큐 포화"],
    "rejected_actions": [{"action": "singleflight_enable", "reason": "독립 토글 준비 전"}],
    "evidence_refs": ["rqm_101"],
}


@pytest.fixture
def actor():
    user_id = uuid4()

    def override(role):
        async def current():
            return CurrentUser(AccessClaims(user_id, "test", 0), role, True)

        app.dependency_overrides[get_current_user] = current if role else lambda: None
        return user_id

    yield override
    app.dependency_overrides.pop(get_current_user, None)


@pytest.mark.parametrize("method,url", [("GET", INCIDENT), ("GET", METRICS), ("GET", ALLOWED), ("POST", PLANS)])
@pytest.mark.parametrize(("role", "status", "code"), [(None, 401, "UNAUTHORIZED"), ("user", 403, "FORBIDDEN")])
def test_requires_operator_or_admin(client, actor, method, url, role, status, code):
    actor(role)
    args = {"json": BODY, "headers": {"Idempotency-Key": str(uuid4())}} if method == "POST" else {}
    response = client.request(method, url, **args)
    assert (response.status_code, response.json()["error"]["code"]) == (status, code)


@pytest.mark.parametrize("bad_key", [None, "not-a-uuid"])
def test_a19_requires_uuid(client, actor, bad_key):
    actor("operator")
    headers = {} if bad_key is None else {"Idempotency-Key": bad_key}
    response = client.post(PLANS, json=BODY, headers=headers)
    assert (response.status_code, response.json()["error"]["code"]) == (422, "VALIDATION_ERROR")


@pytest.mark.parametrize("patch", [
    {"reasons": [" "]}, {"action": None}, {"decision": "rollback"},
    {"rejected_actions": [{"action": "bounded_queue_adjust", "reason": "기각"}]},
    {"agent_run_id": "ar_Test0001"}, {"stop_condition": {"max_minutes": 0, "rollback_if": "정지"}},
])
def test_a19_rejects_invalid_body(client, actor, patch):
    actor("admin")
    response = client.post(PLANS, json={**BODY, **patch}, headers={"Idempotency-Key": str(uuid4())})
    assert (response.status_code, response.json()["error"]["code"]) == (422, "VALIDATION_ERROR")


@pytest.mark.parametrize(("decision", "status"), [("select", 202), ("defer", 201), ("reject", 201)])
def test_a19_forwards_authorized_subject_and_trace(client, actor, monkeypatch, decision, status):
    user_id = actor("operator")
    key = uuid4()

    def submit(incident_id, payload, **kwargs):
        assert incident_id == "inc_Test01"
        assert payload.decision == decision and payload.stop_condition is None
        assert payload.evidence_refs == ["rqm_101"]
        assert kwargs == {"idempotency_key": key, "submitted_by": user_id, "request_id": "req_first"}
        return dict(
            plan_id="rp_Test01", incident_id=incident_id, decided_by="rule_policy", policy_verdict="allowed",
            execution="scheduled_by_policy_gate" if status == 202 else "not_scheduled",
            attempt_id="ra_Test01" if status == 202 else None,
        )

    monkeypatch.setattr(healing.healing_service, "submit_plan", submit)
    response = client.post(PLANS, json={**BODY, "decision": decision}, headers={
        "Idempotency-Key": str(key), "X-Request-ID": "req_first",
    })
    assert response.status_code == status
    assert response.headers["X-Request-ID"] == "req_first"
    assert response.json()["attempt_id"] == ("ra_Test01" if status == 202 else None)


def test_metrics_query_aliases_and_empty_json(client, actor, monkeypatch):
    actor("admin")
    end = datetime(2026, 12, 11, tzinfo=timezone.utc)
    start = end - timedelta(minutes=1)

    def list_metrics(query):
        assert (query.from_at, query.to_at, query.incident_id, query.window) == (start, end, "inc_Test01", "1m")
        return MetricsResult(
            window=query.window, from_at=query.from_at, to_at=query.to_at, series=[], evidence_refs=[],
            filter={"incident_id": query.incident_id, "simulation_id": None, "phase": None},
            summary=MetricSummary(), p95_aggregation="max_of_windows",
        )

    monkeypatch.setattr(healing, "route_metrics", list_metrics)
    response = client.get(METRICS, params={"from": start.isoformat(), "to": end.isoformat(),
                                          "incident_id": "inc_Test01", "window": "1m"})
    assert response.status_code == 200
    result = response.json()
    assert datetime.fromisoformat(result["from"]) == start and datetime.fromisoformat(result["to"]) == end
    assert result["series"] == result["evidence_refs"] == []
    assert all(value is None for value in result["summary"].values())


@pytest.mark.parametrize("params", [{"window": "30s"}, {"incident_id": "wrong"}, {"simulation_id": "wrong"},
                                    {"phase": "other"}, {"from": "2026-12-11T09:00:00"}])
def test_metrics_rejects_invalid_query(client, actor, params):
    actor("admin")
    response = client.get(METRICS, params=params)
    assert (response.status_code, response.json()["error"]["code"]) == (422, "VALIDATION_ERROR")


def test_diagnosis_impact_with_missing_key_count_is_json_serializable():
    start = datetime(2026, 12, 11, tzinfo=timezone.utc)
    end = start + timedelta(seconds=30)
    counts = dict(offered_requests=Decimal(20), accepted_count=Decimal(19), valid_completed_count=Decimal(18),
                  rejections=Decimal(1), timeouts=Decimal(1), errors=Decimal(0))
    rows = [dict(metric_id=1, window_at=start, unique_route_keys=Decimal(5), **counts),
            dict(metric_id=2, window_at=start + timedelta(seconds=10), unique_route_keys=None, **counts)]
    impact = healing._diagnosis_impact(rows, {"from": start.isoformat(), "to": end.isoformat()}, start, end)

    assert impact["duplicate_ratio_lower_bound"] is None
    assert impact["valid_completed_rate"] == 0.9 and impact["error_rate"] == 0.1
    assert all(type(impact[name]) is int for name in counts)
    assert json.loads(json.dumps(impact)) == impact


@pytest.mark.parametrize("error_type", [ValueError, SQLAlchemyError])
def test_transaction_reports_session_start_failure(monkeypatch, error_type):
    @contextmanager
    def unavailable_session():
        raise error_type("test session unavailable")
        yield

    monkeypatch.setattr(store, "service_db_session", unavailable_session)
    with pytest.raises(ApiError) as error, store.transaction():
        pytest.fail("세션 생성에 실패하면 서비스 코드를 실행할 수 없습니다.")
    assert (error.value.status, error.value.code, error.value.retryable) == (503, "HEALING_STORE_UNAVAILABLE", True)


def test_transaction_preserves_pydantic_validation_error(monkeypatch):
    @contextmanager
    def session():
        yield object()

    monkeypatch.setattr(store, "service_db_session", session)
    with pytest.raises(ValidationError), store.transaction():
        StopCondition(max_minutes=0, rollback_if="중단")


def test_transaction_preserves_pool_timeout_handler(monkeypatch):
    @contextmanager
    def session():
        yield object()

    monkeypatch.setattr(store, "service_db_session", session)
    with pytest.raises(DBPoolTimeout), store.transaction():
        raise DBPoolTimeout("test pool exhausted")


@pytest.mark.parametrize(("sqlstate", "status", "code", "retryable"), [
    ("42703", 500, "HEALING_STORE_QUERY_INVALID", False),
    ("23502", 500, "HEALING_STORE_QUERY_INVALID", False),
    ("08006", 503, "HEALING_STORE_UNAVAILABLE", True),
])
def test_transaction_distinguishes_permanent_sql_from_connection_failure(
    monkeypatch, sqlstate, status, code, retryable,
):
    @contextmanager
    def session():
        yield object()

    class DatabaseFailure(Exception):
        pass

    monkeypatch.setattr(store, "service_db_session", session)
    with pytest.raises(ApiError) as caught, store.transaction():
        failure = DatabaseFailure("sensitive statement should stay private")
        failure.sqlstate = sqlstate
        raise DBAPIError("private SQL", {}, failure)
    assert (caught.value.status, caught.value.code, caught.value.retryable) == (
        status, code, retryable,
    )
    assert "sensitive" not in str(caught.value)
