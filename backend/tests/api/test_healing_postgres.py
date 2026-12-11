"""일회용 PostgreSQL 035와 모의 A-2. 외부 공급원이나 모델을 호출하지 않습니다."""

import asyncio
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from agents.a19_plan import build_a19_select_payload
from api.auth import state
from api.auth.tokens import issue_access_token
from api.errors import ApiError
from api.main import app
from api.schemas.healing import DetectionInput, RouteMetricInput
from api.services import healing
from shared.db import session as sessions

pytestmark = pytest.mark.db
ADMIN = "/api/v1/admin"
R2 = "bounded_queue_adjust"
R1 = "singleflight_enable"


@pytest.fixture
def healing_db(monkeypatch, use_user_db):
    engine = create_engine(os.environ["TEST_DB_URL"], hide_parameters=True)
    app_url = make_url(os.environ["TEST_DB_APP_URL"]).set(drivername="postgresql+psycopg")
    user_engine = use_user_db(app_url)
    monkeypatch.setattr(sessions, "_service_engine", lambda: engine)
    monkeypatch.setattr(state, "get_auth_state", lambda: state.MemoryAuthState())
    monkeypatch.setenv("AUTH_PROVIDER", "db")
    monkeypatch.setenv("JWT_SECRET", uuid4().hex + uuid4().hex)
    actors = {role: uuid4() for role in ("user", "operator", "admin")}
    with engine.begin() as db:
        for role, uid in actors.items():
            db.execute(text("INSERT INTO public.users(user_id,email,password_hash) VALUES (:uid,:email,'!')"),
                       dict(uid=uid, email=f"{uid}@example.test"))
            db.execute(text("INSERT INTO public.profiles (user_id, role) VALUES (:uid, :role)"),
                       dict(uid=uid, role=role))

    def headers(role="operator", **extra):
        token = issue_access_token(actors[role], "admin", datetime.now(timezone.utc), 300)
        return {"Authorization": f"Bearer {token}", **extra}

    yield engine, headers, actors
    # Append-only operational rows are isolated by simulation ID. The test DB is discarded.
    asyncio.run(user_engine.dispose())
    engine.dispose()


def metric(at, phase="fault", *, p95=4200, queue=12):
    healthy = phase in {"baseline", "after_action"}
    return RouteMetricInput(
        phase=phase, window_at=at, p95_ms=p95, p50_ms=1700, internal_p95_ms=p95 - 400, upstream_p95_ms=400,
        queue_depth_max=queue, inflight_max=20, offered_requests=20, accepted_count=20 if healthy else 19,
        valid_completed_count=19 if healthy else 18, rejections=0 if healthy else 1,
        timeouts=0 if healthy else 1, errors=0, unique_route_keys=18,
        duplicate_ratio=0.1, backend_execution_count=19, shared_request_count=0, cache_hits=0, is_mock=True,
    )


@pytest.fixture
def make_incident(healing_db):
    engine, _, _ = healing_db

    def create(*, empty=False, normal=True):
        sid = f"sim_{uuid4().hex[:20]}"
        start = datetime.now(timezone.utc).replace(second=0, microsecond=0) - timedelta(minutes=15)
        with engine.begin() as db:
            db.execute(text("""
                INSERT INTO public.load_simulations
                    (simulation_id, idempotency_key, comparison_arm, scenario, concurrency,
                     offered_requests, duration_s, unique_route_keys, cache_state, code_version, started_at)
                VALUES (:sid, :sid, 'A1', 'unique_keys', 20, 60, 600, 54, 'cold', 'test', :started)
            """), dict(sid=sid, started=start - timedelta(minutes=1)))
        detection = DetectionInput(
            from_at=start, to_at=start + timedelta(seconds=30), sample_count=54, p95_ms=4375,
            threshold_exceeded_for_s=30, sample_status="valid", upstream_status="normal" if normal else "degraded",
        )
        iid = healing.record_detection(
            detection=detection, detection_rule="p95_ms > 3000 for 30s", simulation_id=sid, test_mode=True,
            detected_at=detection.to_at, metrics=[] if empty else [
                metric(start - timedelta(seconds=10), "baseline", p95=1400),
                metric(start, p95=3800), metric(start + timedelta(seconds=10), p95=4900),
                metric(start + timedelta(seconds=20), p95=4250, queue=13),
            ], metrics_baseline={"p95_ms": 1400, "valid_route_rate": 0.95, "rejections": 0, "timeouts": 0},
            metrics_before={"valid_route_rate": 0.9},
        )
        return iid, sid, start

    return create


def urls(iid):
    detail = f"{ADMIN}/incidents/{iid}"
    return detail, detail + "/allowed-actions", detail + "/recovery-plans"


def plan_body(refs, **patch):
    return {"decision": "select", "action": R2, "reasons": ["내부 큐 대기 확인"],
            "rejected_actions": [{"action": R1, "reason": "독립 토글 준비 전"}], "evidence_refs": refs, **patch}


def refs_for(iid):
    return healing.incident_detail(iid).detection["evidence_refs"]


def counts(engine, iid):
    with engine.connect() as db:
        return tuple(db.execute(text("""
            SELECT (SELECT count(*) FROM public.recovery_plans WHERE incident_id = :iid),
                   (SELECT count(*) FROM public.recovery_reservations WHERE incident_id = :iid),
                   (SELECT count(*) FROM public.recovery_attempts WHERE incident_id = :iid)
        """), {"iid": iid}).one())


def request_plan(client, headers, url, body, *, role="operator", key=None, trace="req_first"):
    return client.post(url, json=body, headers=headers(
        role, **{"Idempotency-Key": str(key or uuid4()), "X-Request-ID": trace}))


def assert_error(response, status, code):
    assert (response.status_code, response.json()["error"]["code"]) == (status, code)


def test_a2_end_to_end(client, healing_db, make_incident, monkeypatch):
    engine, headers, actors = healing_db
    iid, sid, start = make_incident()
    detail_url, allowed_url, plan_url = urls(iid)
    metrics_url = ADMIN + "/route-metrics"
    auth = headers()
    first = client.get(detail_url, headers=auth).json()
    assert first["status"] == "open" and first["comparison_arm"] == "A1" and first["final_mode"] is None
    assert first["metrics_baseline"]["p95_ms"] == 1400
    assert first["metrics_before"]["p95_ms"] == 4375 and first["diagnosis"] is None
    fault = client.get(metrics_url, params={"incident_id": iid, "simulation_id": sid,
                                            "phase": "fault", "window": "10s"}, headers=auth).json()
    assert [p["p95_ms"] for p in fault["series"]] == [3800, 4900, 4250]
    assert fault["evidence_refs"] == first["detection"]["evidence_refs"]
    inputs = healing.build_diagnosis_input(iid)
    assert inputs["metric_id"] == fault["series"][-1]["metric_id"] != fault["series"][1]["metric_id"]
    assert inputs["evidence_refs"] == [inputs["metric_id"]]
    assert inputs["queue_depth"] == 13 and inputs["upstream_status"] == "normal" and inputs["p95_ms"] == 4375
    assert inputs["sample_count"] == 54 and inputs["internal_p95_ms"] == 3850
    diagnosis_run, recovery_run = (f"ar_{uuid4().hex[:20]}" for _ in range(2))
    with engine.begin() as db:
        for name, run in (("diagnosis", diagnosis_run), ("recovery", recovery_run)):
            db.execute(text("""
                INSERT INTO public.agent_runs(agent_run_id,incident_id,agent_name,status,started_at,ended_at)
                VALUES (:run,:iid,:name,'ok',:at,:at)
            """), dict(run=run, iid=iid, name=name, at=start + timedelta(seconds=32)))
    clock = [start + timedelta(seconds=33)]
    monkeypatch.setattr(healing, "now", lambda: clock[0])
    diag_id = healing.record_diagnosis(
        iid, verified_facts={"queue_depth": 13}, hypotheses=["내부 용량 포화"], unknowns=[],
        evidence_refs=inputs["evidence_refs"], affected_features=["return_route"], agent_run_id=diagnosis_run,
    )
    assert client.get(detail_url, headers=auth).json()["diagnosis"]["diagnostic_id"] == diag_id
    allowed = client.get(allowed_url, headers=auth).json()
    assert [item["action"] for item in allowed["allowed"]] == [R2]
    assert next(item["reason"] for item in allowed["not_allowed"] if item["action"] == R1) == "독립 토글 준비 전"
    assert allowed["limits"] == {"attempts_used": 0, "max_active_actions": 1, "max_attempts_per_incident": 3}
    diagnosis = {"incident_id": iid, "decision": "diagnosed", "cause": "capacity",
                 "evidence_refs": [inputs["metric_id"], diag_id]}
    proposal = {"incident_id": iid, "decision": "select", "action": R2, "policy_version": allowed["policy_version"],
                "evidence_refs": diagnosis["evidence_refs"], "reason": "내부 큐 증가",
                "rejected_actions": [{"action": R1, "reason": "독립 토글 준비 전"}]}
    body = build_a19_select_payload(diagnosis, allowed, proposal)
    key = uuid4()
    submitted = request_plan(client, headers, plan_url, body, key=key)
    assert submitted.status_code == 202
    receipt = submitted.json()
    attempt_id = receipt["attempt_id"]
    reserved = client.get(detail_url, headers=auth).json()
    assert reserved["status"] == "recovering" and reserved["recovery_attempts"] == []
    assert reserved["recovery_plans"][0]["attempt_id"] == attempt_id
    assert reserved["recovery_plans"][0]["reservation_status"] == "reserved"
    assert reserved["recovery_plans"][0]["request_id"] == "req_first"
    assert counts(engine, iid) == (1, 1, 0)
    with engine.connect() as db:
        assert db.scalar(text("SELECT submitted_by FROM public.recovery_plans WHERE plan_id = :pid"),
                         {"pid": receipt["plan_id"]}) == actors["operator"]

    clock[0] += timedelta(seconds=1)
    with pytest.raises(ApiError) as not_claimed:
        healing.record_application(attempt_id, enabled_at=clock[0])
    assert not_claimed.value.code == "ATTEMPT_NOT_CLAIMED"
    assert healing.healing_service.claim_reservation(attempt_id)["status"] == "claimed"
    restarted = healing.HealingService(healing.MockA2Policy())
    assert restarted.claim_reservation(attempt_id) is None
    assert healing.get_reservation(attempt_id)["action_enabled_at"] is None
    assert counts(engine, iid) == (1, 1, 0)
    enabled = start + timedelta(seconds=40)
    clock[0] = enabled
    # The simulated executor confirms the action by ID before recording the applied state.
    simulated_applied = {attempt_id: enabled}
    applied = healing.record_application(attempt_id, enabled_at=simulated_applied[attempt_id])
    assert restarted.claim_reservation(attempt_id) is None
    assert healing.get_reservation(attempt_id)["action_enabled_at"] == enabled
    assert healing.record_application(attempt_id, enabled_at=enabled) == applied
    active = client.get(allowed_url, headers=auth).json()
    assert active["active_actions"][0]["attempt_id"] == attempt_id and active["limits"]["attempts_used"] == 1

    validated = enabled + timedelta(minutes=5)
    clock[0] = validated
    post_action = [
        metric(start + timedelta(seconds=sec), "after_action", p95=1800, queue=3)
        for sec in range(40, 340, 10)
    ]
    healing.record_validation(
        attempt_id, validated_at=validated, result="improved", stop_reason="improved",
        after_metrics={"p95_ms": 1800, "valid_route_rate": 0.95, "duration_s": 300, "rejections": 0, "timeouts": 0},
        metrics=post_action,
    )
    validating = client.get(detail_url, headers=auth).json()
    assert validating["status"] == "validating" and validating["recovery_attempts"][0]["attempt_id"] == attempt_id
    assert validating["recovery_attempts"][0]["validation_result"] == "improved"
    healing.record_rollback(attempt_id, disabled_at=validated, reason="time_limit")
    healing.close_incident(
        iid, attempt_id=attempt_id, closed_at=validated, final_mode="normal_recovered",
        offered_requests=600, verified_route_count=570, ui_data_mode="normal",
    )
    final = client.get(detail_url, headers=auth).json()
    assert final["status"] == "closed" and final["final_mode"] == "normal_recovered"
    assert final["recovery_plans"][0]["attempt_id"] == final["recovery_attempts"][0]["attempt_id"] == attempt_id
    assert final["recovery_plans"][0]["reservation_status"] == "applied"
    assert final["recovery_attempts"][0]["action_disabled_at"] is not None
    assert final["metrics_after"]["p95_ms"] == 1800 and len(final["metrics_after"]["evidence_refs"]) == 30
    assert [event["note"] for event in final["status_history"] if event["ref_id"] == attempt_id] == [
        "reserved", "claimed", "applied", "validated", "disabled", "closed",
    ]
    assert {item["agent_run_id"] for item in final["agent_runs"]} == {diagnosis_run, recovery_run}
    assert_error(client.get(allowed_url, headers=auth), 409, "INCIDENT_CLOSED")
    assert_error(request_plan(client, headers, plan_url, body), 409, "INCIDENT_CLOSED")
    clock[0] = validated + timedelta(days=30)
    replay = request_plan(client, headers, plan_url, body, key=key, trace="req_late")
    assert replay.status_code == 202 and replay.json() == receipt
    assert_error(request_plan(client, headers, plan_url, body, role="admin", key=key), 409, "IDEMPOTENCY_CONFLICT")
    assert counts(engine, iid) == (1, 1, 1)


def test_metrics_filters_empty_missing_ids_and_aggregation(client, healing_db, make_incident):
    _, headers, _ = healing_db
    iid, sid, start = make_incident()
    other, other_sid, _ = make_incident()
    url = ADMIN + "/route-metrics"
    auth = headers("admin")
    assert_error(client.get(urls("inc_Missing")[0], headers=auth), 404, "INCIDENT_NOT_FOUND")
    assert_error(client.get(url, params={"incident_id": "inc_Missing"}, headers=auth), 404, "INCIDENT_NOT_FOUND")
    assert_error(client.get(url, params={"simulation_id": "sim_Missing"}, headers=auth), 404, "SIMULATION_NOT_FOUND")
    assert_error(client.get(url, params={"incident_id": other, "simulation_id": sid}, headers=auth), 422,
                 "VALIDATION_ERROR")
    assert_error(client.get(url, params={"from": (start - timedelta(days=2)).isoformat(),
                                          "to": start.isoformat()}, headers=auth), 422, "VALIDATION_ERROR")
    result = client.get(url, params={"incident_id": iid, "phase": "after_action"}, headers=auth).json()
    assert result["series"] == result["evidence_refs"] == []
    assert all(value is None for value in result["summary"].values())
    for window in ("1m", "5m", "15m"):
        result = client.get(url, params={"simulation_id": other_sid, "phase": "fault", "window": window},
                            headers=auth).json()
        assert result["p95_aggregation"] == "max_of_windows" and len(result["series"]) == 1
        point = result["series"][0]
        assert (point["offered_requests"], point["valid_route_rate"], point["p95_ms"]) == (60, 0.9, 4900)
        assert point["p50_ms"] is point["metric_id"] is point["unique_route_keys"] is point["duplicate_ratio"] is None
        assert result["evidence_refs"] == refs_for(other)
    result = client.get(url, params={"incident_id": iid, "window": "10s", "from": start.isoformat(),
                                    "to": (start + timedelta(seconds=19)).isoformat()}, headers=auth).json()
    assert result["evidence_refs"] == refs_for(iid)[:1]


def test_http_auth_and_reservation_rls(client, healing_db, make_incident):
    engine, headers, actors = healing_db
    iid, _, _ = make_incident()
    detail, allowed, plans = urls(iid)
    params = {"Idempotency-Key": str(uuid4())}
    body = plan_body(refs_for(iid))
    for url in (detail, allowed, ADMIN + "/route-metrics"):
        assert_error(client.get(url), 401, "UNAUTHORIZED")
        assert_error(client.get(url, headers=headers("user")), 403, "FORBIDDEN")
    assert_error(client.post(plans, json=body, headers=params), 401, "UNAUTHORIZED")
    assert_error(client.post(plans, json=body, headers=headers("user", **params)), 403, "FORBIDDEN")
    assert counts(engine, iid) == (0, 0, 0)
    response = request_plan(client, headers, plans, body, role="admin")
    assert response.status_code == 202
    app_engine = create_engine(os.environ["TEST_DB_APP_URL"], hide_parameters=True)
    try:
        for role, visibility in (("user", 0), ("operator", 1), ("admin", 1)):
            with app_engine.begin() as db:
                db.execute(text("SELECT set_config('app.user_id', :uid, true)"), {"uid": str(actors[role])})
                assert db.scalar(text("SELECT count(*) FROM public.recovery_reservations WHERE incident_id = :iid"),
                                 {"iid": iid}) == visibility
                assert not db.scalar(text("SELECT has_table_privilege('public.recovery_reservations', 'INSERT')"))
    finally:
        app_engine.dispose()


def test_rejections_and_decisions_without_execution(client, healing_db, make_incident):
    engine, headers, _ = healing_db
    iid, _, _ = make_incident()
    other, _, _ = make_incident()
    _, _, url = urls(iid)
    refs = refs_for(iid)
    with engine.connect() as db:
        baseline_id = db.scalar(text("SELECT metric_id FROM public.route_query_metrics WHERE incident_id = :iid "
                                     "AND phase = 'baseline'"), {"iid": iid})
    for invalid in ([], ["rqm_9223372036854775808"], ["rqm_00001"], [f"rqm_{baseline_id}"], refs_for(other),
                    [refs[0], "diag_Missing"], ["diag_abc\x00def"]):
        assert_error(request_plan(client, headers, url, plan_body(invalid)), 400, "EVIDENCE_REQUIRED")
    assert_error(request_plan(client, headers, url, plan_body(refs, action=R1, rejected_actions=[])),
                 403, "ACTION_NOT_ALLOWED")
    assert_error(request_plan(client, headers, url, plan_body(
        refs, stop_condition={"max_minutes": 6, "rollback_if": "거절 증가"},
    )), 409, "POLICY_LIMIT_EXCEEDED")
    assert counts(engine, iid) == (0, 0, 0)
    for decision in ("defer", "reject"):
        response = request_plan(client, headers, url, plan_body(refs, decision=decision, action=None))
        assert response.status_code == 201 and response.json()["attempt_id"] is None
    assert counts(engine, iid) == (2, 0, 0)
    assert any(item["note"] == "ACTION_NOT_ALLOWED" for item in healing.incident_detail(iid).status_history)
    no_rows, _, _ = make_incident(empty=True)
    assert healing.build_diagnosis_input(no_rows) is None
    assert_error(request_plan(client, headers, urls("inc_Missing")[2], plan_body(refs)), 404, "INCIDENT_NOT_FOUND")


@pytest.mark.parametrize("same_key", (True, False))
def test_concurrent_submissions(healing_db, make_incident, same_key):
    engine, headers, _ = healing_db
    iid, _, _ = make_incident()
    body = plan_body(refs_for(iid))
    _, _, url = urls(iid)
    first_key = uuid4()
    keys = (first_key, first_key if same_key else uuid4())
    gate = Barrier(2)

    def submit(index):
        gate.wait(timeout=10)
        with TestClient(app) as client:
            return request_plan(client, headers, url, body, key=keys[index], trace=f"req_{index}")

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = list(pool.map(submit, range(2)))
    if same_key:
        assert first.status_code == second.status_code == 202
        assert first.json() == second.json()
        with TestClient(app) as client:
            assert_error(request_plan(client, headers, url, {**body, "reasons": ["다른 근거"]}, key=first_key),
                         409, "IDEMPOTENCY_CONFLICT")
    else:
        assert sorted((first.status_code, second.status_code)) == [202, 409]
        assert_error(next(response for response in (first, second) if response.status_code == 409),
                     409, "DUPLICATE_PLAN")
    assert counts(engine, iid) == (1, 1, 0)


def test_attempt_budget_and_policy_recheck(client, healing_db, make_incident, monkeypatch):
    engine, headers, _ = healing_db
    iid, _, _ = make_incident()
    _, allowed_url, url = urls(iid)
    body = plan_body(refs_for(iid))
    reservation = request_plan(client, headers, url, body)
    assert reservation.status_code == 202
    cancelled = reservation.json()["attempt_id"]

    class NewPolicy(healing.MockA2Policy):
        def evaluate(self, *args, **kwargs):
            return super().evaluate(*args, **kwargs).model_copy(update={"policy_version": "w48-v2"})

    assert healing.HealingService(NewPolicy()).claim_reservation(cancelled) is None
    assert healing.get_reservation(cancelled)["status"] == "cancelled"
    for _ in range(3):
        reserved = request_plan(client, headers, url, body)
        assert reserved.status_code == 202
        attempt_id = reserved.json()["attempt_id"]
        claim = healing.healing_service.claim_reservation(attempt_id)
        healing.record_application_failure(attempt_id, failed_at=claim["claimed_at"])
    assert client.get(allowed_url, headers=headers()).json()["limits"]["attempts_used"] == 3
    assert_error(request_plan(client, headers, url, body), 409, "POLICY_LIMIT_EXCEEDED")
    assert counts(engine, iid) == (4, 4, 0)


def test_rollback_handoff_and_trusted_agent_source(healing_db, make_incident):
    engine, _, actors = healing_db
    iid, _, _ = make_incident()
    agent_id = f"ar_{uuid4().hex[:20]}"
    with engine.begin() as db:
        db.execute(text("""
            INSERT INTO public.agent_runs(agent_run_id,incident_id,agent_name,status,started_at,ended_at)
            VALUES (:run,:iid,'recovery','ok',now(),now())
        """), dict(run=agent_id, iid=iid))
    receipt = healing.healing_service.submit_plan(
        iid, healing.RecoveryPlanInput.model_validate(plan_body(refs_for(iid))),
        idempotency_key=uuid4(), submitted_by=actors["operator"], request_id="req_agent", agent_run_id=agent_id,
    )
    aid = receipt["attempt_id"]
    claim = healing.healing_service.claim_reservation(aid)
    assert receipt["decided_by"] == "recovery_agent"
    enabled = claim["claimed_at"]
    healing.record_application(aid, enabled_at=enabled)
    validated = enabled + timedelta(seconds=30)
    with pytest.raises(ApiError, match="원복") as exc:
        healing.record_validation(aid, validated_at=validated, result="worse", stop_reason="worse",
                                  after_metrics={"p95_ms": 5200})
    assert exc.value.code == "ROLLBACK_NOT_RECORDED"
    healing.record_rollback(aid, disabled_at=validated, reason="거절 증가")
    healing.record_validation(aid, validated_at=validated, result="worse", stop_reason="worse",
                              after_metrics={"p95_ms": 5200})
    healing.close_incident(iid, attempt_id=aid, closed_at=validated, final_mode="unresolved",
                           offered_requests=60, verified_route_count=43, ui_data_mode="degraded")
    detail = healing.incident_detail(iid)
    assert detail.final_mode == "unresolved" and detail.responder_type == "agent"
    assert detail.recovery_attempts[0]["rollback_reason"] == "거절 증가"
