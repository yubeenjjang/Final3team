"""일회용 PostgreSQL과 모의 A-2. 외부 공급원이나 모델을 호출하지 않습니다."""

import asyncio
import json
import os
import time
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from threading import Barrier, Event
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError

from agents.a19_plan import build_a19_select_payload
from api.auth import state
from api.auth.tokens import issue_access_token
from api.errors import ApiError
from api.healing import executor
from api.main import app
from api.schemas.healing import CrowdDetectionInput, DetectionInput, RouteMetricInput
from api.services import healing
from shared.db import session as sessions

pytestmark = pytest.mark.db
ADMIN = "/api/v1/admin"
LAB_RUNS = f"{ADMIN}/operations/runs"
R2 = "bounded_queue_adjust"
R1 = "singleflight_enable"


def test_legacy_lab_requires_admin_for_list_detail_and_start(client, healing_db, monkeypatch, tmp_path):
    _, headers, _ = healing_db
    monkeypatch.setattr(executor, "STORE", tmp_path)
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("HEALING_LAB_ENABLED", "true")

    endpoints = (
        ("GET", LAB_RUNS, {}),
        ("GET", f"{LAB_RUNS}/heal_fixture", {}),
        ("POST", LAB_RUNS, {"json": {"scenario": "A1"}}),
    )
    for role, status, code in (
        (None, 401, "UNAUTHORIZED"), ("user", 403, "FORBIDDEN"), ("operator", 403, "FORBIDDEN"),
    ):
        for method, endpoint, args in endpoints:
            response = client.request(method, endpoint, headers=headers(role) if role else {}, **args)
            assert (response.status_code, response.json()["error"]["code"]) == (status, code)
    assert not list(tmp_path.iterdir())

    admin = headers("admin")
    response = client.post(LAB_RUNS, headers=admin, json={"scenario": "A1"})
    assert response.status_code == 202
    run_id = response.json()["id"]
    response = client.get(LAB_RUNS, headers=admin)
    assert response.status_code == 200
    assert [item["id"] for item in response.json()] == [run_id]
    response = client.get(f"{LAB_RUNS}/{run_id}", headers=admin)
    assert response.status_code == 200 and response.json()["id"] == run_id
    for _ in range(30):
        if response.json()["status"] != "running":
            break
        time.sleep(0.05)
        response = client.get(f"{LAB_RUNS}/{run_id}", headers=admin)
    assert response.json()["status"] == "completed"

    for variable, value in (("HEALING_LAB_ENABLED", "false"), ("APP_ENV", "production")):
        with monkeypatch.context() as configuration:
            configuration.setenv(variable, value)
            for method, endpoint, args in endpoints:
                response = client.request(method, endpoint, headers=admin, **args)
                assert (response.status_code, response.json()["error"]["code"]) == (403, "HEALING_LAB_DISABLED")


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


def live_metric(at, **kwargs):
    return metric(at, "live", **kwargs).model_copy(update={"is_mock": False})


@pytest.fixture
def make_simulation(healing_db):
    engine, _, _ = healing_db

    def create(*, start=None):
        sid = f"sim_{uuid4().hex[:20]}"
        if start is None:
            start = datetime.now(timezone.utc).replace(second=0, microsecond=0) - timedelta(minutes=15)
        with engine.begin() as db:
            db.execute(text("""
                INSERT INTO public.load_simulations
                    (simulation_id, idempotency_key, comparison_arm, scenario, concurrency,
                     offered_requests, duration_s, unique_route_keys, cache_state, code_version, started_at)
                VALUES (:sid, :sid, 'A1', 'unique_keys', 20, 60, 600, 54, 'cold', 'test', :started)
            """), dict(sid=sid, started=start - timedelta(minutes=1)))
        return sid, start

    return create


def detection_window(start, *, normal=True):
    return DetectionInput(
        from_at=start, to_at=start + timedelta(seconds=30), sample_count=54, p95_ms=4375,
        threshold_exceeded_for_s=30, sample_status="valid", upstream_status="normal" if normal else "degraded",
    )


@pytest.fixture
def make_incident(make_simulation):
    def create(*, empty=False, normal=True, start=None, failure_domain="internal_route"):
        sid, start = make_simulation(start=start)
        detection = detection_window(start, normal=normal)
        iid = healing.record_detection(
            detection=detection, detection_rule="p95_ms > 3000 for 30s", simulation_id=sid, test_mode=True,
            failure_domain=failure_domain, detected_at=detection.to_at, metrics=[] if empty else [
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


def detect_live(start, refs):
    detection = detection_window(start)
    return healing.record_detection(detection=detection, metric_ids=refs, detected_at=detection.to_at,
                                    detection_rule="p95_ms > 3000 for 30s")


@pytest.mark.parametrize("scenario", [None, "DEMO_F1", "DEMO_B1", "DEMO_B2", "DEMO_C1", "DEMO_C2"])
def test_incident_detail_route_recovery_comparison(client, healing_db, make_simulation, scenario):
    engine, headers, actors = healing_db
    evidence_path = (
        Path(__file__).resolve().parents[3]
        / "Docs/Step 5/evidence/w72/runs/local_71067913/ma04.json"
    )
    evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
    case = evidence.get(scenario)
    seed = case or evidence["DEMO_C1"]
    start = datetime.now(timezone.utc).replace(second=0, microsecond=0) - timedelta(minutes=15)
    window_size = timedelta(seconds=10)
    sid, _ = make_simulation(start=start)
    foreign_sid, _ = make_simulation(start=start)
    windows = []
    for index, point in enumerate(seed["windows"]):
        offered = point["offered_requests"]
        completed = round(offered * point["valid_rate"])
        windows.append(RouteMetricInput(
            window_at=start + index * window_size, phase=point["phase"],
            p95_ms=point["p95_ms"], offered_requests=offered, accepted_count=offered,
            valid_completed_count=completed, rejections=offered - completed, timeouts=0, errors=0,
            unique_route_keys=offered, backend_execution_count=offered, shared_request_count=0,
            cache_hits=0, is_mock=True,
        ))
    fault = [row for row in windows if row.phase == "fault"]
    recovered = [row for row in windows if row.phase == "after_action"]
    detection = CrowdDetectionInput(
        from_at=start, to_at=fault[-1].window_at + window_size,
        p95_ms=seed["incident_metrics_before"]["p95_ms"], sample_count=3, failures={"connect": 3},
    )
    with engine.begin() as db:
        db.execute(text("UPDATE public.load_simulations SET code_version = 'festival-provider-demo' "
                        "WHERE simulation_id = :sid"), dict(sid=sid))
    before = seed["incident_metrics_before"]
    iid = healing.record_detection(
        detection=detection, detection_rule="isolated demo fixture", detected_at=detection.to_at,
        failure_domain="route_upstream" if scenario in {"DEMO_B1", "DEMO_C1"} else "crowd_upstream",
        simulation_id=sid, test_mode=True, metrics=fault,
        metrics_baseline={"festival_demo": scenario} if scenario else None, metrics_before=before,
    )
    foreign_iid = healing.record_detection(
        detection=detection, detection_rule="different incident", detected_at=detection.to_at,
        failure_domain="crowd_upstream", simulation_id=foreign_sid, test_mode=True, metrics=fault,
    )
    plan_id, attempt_id = f"rp_{uuid4().hex[:24]}", f"ra_{uuid4().hex[:24]}"
    validated_at = recovered[-1].window_at + window_size
    with engine.begin() as db:
        refs = [f"rqm_{healing.store.add_metric(db, row, sid, iid)}" for row in recovered]
        foreign = recovered[0].model_copy(update={"p95_ms": 999})
        foreign_ref = f"rqm_{healing.store.add_metric(db, foreign, foreign_sid, foreign_iid)}"
        healing.store.add_plan(db, dict(
            plan_id=plan_id, incident_id=iid, agent_run_id=None, key=plan_id,
            decided_by="rule_policy", decision="select", action="fallback_provider_switch",
            rejected_actions="[]", reasons='["test"]', evidence_refs=refs_for(iid),
            stop_condition="{}", body_hash="a" * 64, submitted_by=actors["operator"],
            request_id=plan_id, policy_version="test",
        ))
        healing.store.add_attempt(db, dict(
            attempt_id=attempt_id, plan_id=plan_id, incident_id=iid, action="fallback_provider_switch",
        ), recovered[0].window_at)
        after = {**seed["incident_metrics_after"], "evidence_refs": [*refs, foreign_ref]}
        healing.store.add_validation(db, attempt_id, "improved", "improved", after, validated_at, None, None)
        healing.store.set_status(db, iid, "closed", validated_at)
        healing.store.set_status(db, foreign_iid, "closed", validated_at)

    response = client.get(urls(iid)[0], headers=headers())
    assert response.status_code == 200, response.text
    detail = response.json()
    assert detail["detection"]["p95_ms"] == detection.p95_ms
    assert detail["metrics_before"] == before
    assert detail["metrics_after"] == after

    comparison = detail["route_recovery_comparison"]
    if case is None:
        assert comparison is None
        return
    assert comparison["window_seconds"] == 10
    assert comparison["after_observation_limited"] is True
    for phase, key in (("fault", "before"), ("after_action", "after")):
        expected = [row for row in windows if row.phase == phase]
        assert len(comparison[key]) == len(expected)
        for actual, original in zip(comparison[key], expected, strict=True):
            assert datetime.fromisoformat(actual["window_at"]) == original.window_at
            assert actual["p95_ms"] == original.p95_ms
            assert actual["valid_route_rate"] == original.valid_completed_count / original.offered_requests
            assert actual["offered_requests"] == original.offered_requests
            assert actual["valid_completed_count"] == original.valid_completed_count
            assert actual["has_latency_samples"] == (original.p95_ms is not None)


def test_record_route_metric_is_retry_safe_and_visible_to_a16(client, healing_db, monkeypatch):
    engine, headers, _ = healing_db
    start = datetime(2025, 1, 10, tzinfo=timezone.utc)
    end = start + timedelta(seconds=10)
    monkeypatch.setattr(healing, "now", lambda: end)
    item = live_metric(start, p95=4381.123456789012).model_copy(update={"duplicate_ratio": 1 / 3})
    ref = healing.record_route_metric(item)
    assert ref.startswith("rqm_") and healing.record_route_metric(item) == ref
    same_at = start.astimezone(timezone(timedelta(hours=9)))
    assert healing.record_route_metric(item.model_copy(update={"window_at": same_at})) == ref
    with pytest.raises(ValueError, match="다른 지표 값"):
        healing.record_route_metric(item.model_copy(update={"upstream_p95_ms": None}))
    with pytest.raises(ValueError, match="다른 지표 값"):
        healing.record_route_metric(item.model_copy(update={"duplicate_ratio": 0.334}))
    with engine.connect() as db:
        stored = db.execute(text("""
            SELECT incident_id, simulation_id, is_mock FROM public.route_query_metrics
            WHERE window_at = :start AND phase = 'live' AND simulation_id IS NULL
        """), {"start": start}).one()
    assert tuple(stored) == (None, None, False)
    response = client.get(ADMIN + "/route-metrics", headers=headers(), params={
        "from": start.isoformat(), "to": end.isoformat(), "window": "10s", "phase": "live",
    })
    assert response.status_code == 200
    series = response.json()["series"]
    assert len(series) == 1 and series[0]["metric_id"] == ref
    assert series[0]["p95_ms"] == item.p95_ms and series[0]["duplicate_ratio"] == 0.3333


def test_record_route_metric_concurrent_retries_store_one_row(healing_db, monkeypatch):
    engine, _, _ = healing_db
    start = datetime(2025, 1, 11, tzinfo=timezone.utc)
    monkeypatch.setattr(healing, "now", lambda: start + timedelta(seconds=10))
    item = live_metric(start)
    gate = Barrier(2)

    def save():
        gate.wait(timeout=5)
        return healing.record_route_metric(item)

    with ThreadPoolExecutor(max_workers=2) as executor:
        first, second = executor.submit(save), executor.submit(save)
        assert first.result(timeout=10) == second.result(timeout=10)
    with engine.connect() as db:
        assert db.scalar(text("""
            SELECT count(*) FROM public.route_query_metrics
            WHERE phase = 'live' AND simulation_id IS NULL AND window_at = :at
        """), {"at": start}) == 1


@pytest.mark.parametrize(("offset", "message"), [
    (0, "완료된"), (10, "완료된"), (-11, "10초 경계"), (-19.999999, "10초 경계"),
], ids=["open-window", "future", "non-boundary", "fractional"])
def test_record_route_metric_rejects_invalid_windows(monkeypatch, offset, message):
    at = datetime(2025, 1, 12, tzinfo=timezone.utc)
    monkeypatch.setattr(healing, "now", lambda: at + timedelta(seconds=9))
    item = live_metric(at).model_copy(update={"window_at": at + timedelta(seconds=offset)})
    with pytest.raises(ValueError, match=message):
        healing.record_route_metric(item)


def test_live_detection_links_existing_rows_and_keeps_evidence_in_range(healing_db):
    engine, _, _ = healing_db
    start = datetime(2025, 1, 13, tzinfo=timezone.utc)
    rows = [live_metric(start + timedelta(seconds=offset)) for offset in (-10, 0, 10, 20)]
    earlier, *refs = [healing.record_route_metric(row) for row in rows]
    iid = detect_live(start, [*reversed(refs), earlier])
    assert refs_for(iid) == refs
    assert healing.record_route_metric(rows[-1]) == refs[-1]
    with engine.connect() as db:
        linked = db.scalars(text("""
            SELECT metric_id FROM public.route_query_metrics WHERE incident_id = :iid ORDER BY window_at
        """), {"iid": iid}).all()
    assert [f"rqm_{mid}" for mid in linked] == [earlier, *refs]
    with pytest.raises(ValueError, match="이미 다른 사건"):
        detect_live(start, refs)
    assert refs_for(iid) == refs


def test_only_one_concurrent_detection_can_claim_saved_rows(healing_db):
    start = datetime(2025, 1, 14, tzinfo=timezone.utc)
    refs = [healing.record_route_metric(live_metric(start + timedelta(seconds=offset))) for offset in (0, 10, 20)]
    gate = Barrier(2)

    def detect(ids):
        gate.wait(timeout=5)
        return detect_live(start, ids)

    incidents = []
    errors = []
    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(detect, ids) for ids in (refs, refs[::-1])]
        for job in futures:
            error = job.exception(timeout=10)
            if error is None:
                incidents.append(job.result())
            else:
                errors.append(error)
    assert len(incidents) == len(errors) == 1
    assert isinstance(errors[0], ValueError) and "이미 다른 사건" in str(errors[0])
    assert refs_for(incidents[0]) == refs


@pytest.mark.parametrize(("phase", "is_mock", "use_simulation", "message"), [
    (None, False, False, "찾을 수 없어요"),
    ("fault", False, False, "시험 ID·분류"),
    ("live", True, False, "시험 ID·분류"),
    ("live", False, True, "시험 ID·분류"),
], ids=["missing", "wrong-phase", "wrong-mock", "wrong-simulation"])
def test_live_detection_rejects_invalid_saved_rows(healing_db, make_simulation, phase, is_mock,
                                                   use_simulation, message):
    engine, _, _ = healing_db
    sid, _ = make_simulation()
    start = datetime(2025, 1, 15, tzinfo=timezone.utc)
    refs = ["rqm_9223372036854775807"]
    if phase is not None:
        # A legacy or manually inserted row may bypass the normal write validation.
        with healing.store.transaction() as db:
            item = metric(start, phase).model_copy(update={"is_mock": is_mock})
            mid = healing.store.add_metric(db, item, sid if use_simulation else None)
        refs = [f"rqm_{mid}"]
    with pytest.raises(ValueError, match=message):
        detect_live(start, refs)
    with engine.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM public.incident_logs WHERE detected_at = :at"),
                         {"at": start + timedelta(seconds=30)}) == 0


def test_purge_unlinked_route_metrics_preserves_linked_and_non_live_rows(healing_db, make_simulation, monkeypatch):
    engine, _, _ = healing_db
    sid, _ = make_simulation()
    start = datetime(2025, 1, 1, tzinfo=timezone.utc)
    refs = [healing.record_route_metric(live_metric(start + timedelta(seconds=offset)))
            for offset in (-10, 0, 30)]
    iid = detect_live(start, refs[1:2])
    simulated = healing.record_route_metric(metric(start, "baseline"), simulation_id=sid, test_mode=True)
    monkeypatch.setattr(healing, "now", lambda: start + timedelta(days=1, seconds=30))
    assert healing.purge_unlinked_route_metrics(timedelta(days=1)) == 1
    assert healing.purge_unlinked_route_metrics(timedelta(days=1)) == 0
    with engine.connect() as db:
        found = db.execute(text("""
            SELECT metric_id, incident_id FROM public.route_query_metrics WHERE metric_id = ANY(:ids)
        """), {"ids": [int(ref[4:]) for ref in [*refs, simulated]]}).all()
    assert {f"rqm_{mid}": incident_id for mid, incident_id in found} == {
        refs[1]: iid, refs[2]: None, simulated: None,
    }


def add_diagnosis_case(db, sid, start, metric_ids, evidence_ids):
    iid = f"inc_{uuid4().hex[:20]}"
    detection = detection_window(start)
    snapshot = {"detection": {**detection.model_dump(mode="json", by_alias=True),
                              "evidence_refs": [f"rqm_{mid}" for mid in evidence_ids]}}
    healing.store.add_incident(db, iid, "internal_route", sid, True, "test", detection.to_at, snapshot)
    healing.store.link_metrics(db, iid, metric_ids)
    return iid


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


def agent_record(incident_id, **patch):
    started = datetime.now(timezone.utc) - timedelta(seconds=10)
    return {
        "incident_id": incident_id, "agent_name": "recovery", "status": "ok",
        "started_at": started.isoformat(), "ended_at": (started + timedelta(seconds=2)).isoformat(),
        **patch,
    }


@pytest.fixture
def make_claim_incident(healing_db, make_incident):
    engine, _, _ = healing_db
    epoch = datetime(2000, 1, 1, tzinfo=timezone.utc)
    incident_ids = []

    def create(*, order=0, domain="route_upstream"):
        iid, _, _ = make_incident(start=epoch + timedelta(minutes=order), failure_domain=domain)
        incident_ids.append(iid)
        return iid

    yield create
    with engine.begin() as db:
        db.execute(text("""
            UPDATE public.incident_logs SET status = 'closed', closed_at = now()
            WHERE incident_id = ANY(:ids) AND status <> 'closed'
        """), {"ids": incident_ids})


def claim_for(worker, *, domain="route_upstream", **kwargs):
    return healing.claim_incident_for_agent(worker, failure_domains=[domain], **kwargs)


def expire_claim(engine, iid):
    with engine.begin() as db:
        db.execute(text("""
            UPDATE public.incident_agent_claims
            SET claimed_at = now() - (lease_expires_at - claimed_at) - interval '1 second',
                hold_until = now() + (hold_until - lease_expires_at) - interval '1 second',
                lease_expires_at = now() - interval '1 second'
            WHERE incident_id = :iid
        """), {"iid": iid})


def diagnosis_args(iid, **extra):
    return dict(incident_id=iid, verified_facts={"queue": 13}, hypotheses=[], unknowns=[],
                evidence_refs=refs_for(iid), **extra)


def agent_plan_args(iid, run_id, **extra):
    return dict(incident_id=iid, plan=plan_body(refs_for(iid)), agent_run_id=run_id,
                submitted_by=uuid4(), idempotency_key=uuid4(), request_id="req_claim", **extra)


def assert_claim_error(call, code="INCIDENT_CLAIM_LOST"):
    with pytest.raises(ApiError) as error:
        call()
    assert (error.value.status, error.value.code) == (409, code)


def test_incident_claim_eight_workers_take_three_distinct_incidents(make_claim_incident):
    incident_ids = {make_claim_incident(order=order) for order in range(3)}
    ready = Barrier(8, timeout=10)

    def claim(worker):
        ready.wait()
        return claim_for(f"worker-{worker}")

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(claim, range(8)))
    owned = [receipt for receipt in results if receipt]
    assert len(owned) == 3
    assert {receipt["incident_id"] for receipt in owned} == incident_ids
    assert len({receipt["claim_token"] for receipt in owned}) == 3
    for receipt in owned:
        assert receipt["fencing_seq"] == 1 and receipt["reclaimed"] is False
        assert receipt["lease_expires_at"] - receipt["claimed_at"] == timedelta(seconds=300)
        assert receipt["hold_until"] - receipt["claimed_at"] == timedelta(minutes=10)
        detail = healing.incident_detail(receipt["incident_id"])
        assert detail.status == "open"
        assert [event["note"] for event in detail.status_history] == ["detected"]


def test_incident_claim_filters_and_uses_oldest_detection(healing_db, make_claim_incident):
    engine, _, _ = healing_db
    closed = make_claim_incident(order=0)
    planned = make_claim_incident(order=1)
    reserved = make_claim_incident(order=2, domain="internal_route")
    claimed = make_claim_incident(order=3, domain="internal_route")
    next_eligible = make_claim_incident(order=4, domain="internal_route")
    newer = make_claim_incident(order=5)
    older = make_claim_incident(order=4)
    with engine.begin() as db:
        healing.store.set_status(db, closed, "closed", healing.now())
    plan = healing.RecoveryPlanInput
    for iid, decision in ((planned, "defer"), (reserved, "select"), (claimed, "select")):
        body = (plan_body(refs_for(iid)) if decision == "select" else
                {"decision": "defer", "reasons": ["관측 대기"], "evidence_refs": refs_for(iid)})
        receipt = healing.healing_service.submit_plan(iid, plan.model_validate(body), idempotency_key=uuid4(),
                                                      submitted_by=uuid4(), request_id="req_claim_filter")
        if iid == claimed:
            assert healing.healing_service.claim_reservation(receipt["attempt_id"])["status"] == "claimed"
        # Exercise cross-table exclusions independently of the incident status filter.
        with engine.begin() as db:
            healing.store.set_status(db, iid, "diagnosing", healing.now())
    assert healing.claim_incident_for_agent("empty", failure_domains=[]) is None
    assert claim_for("wrong", domain="crowd_upstream") is None
    assert claim_for("first")["incident_id"] == older
    assert claim_for("second")["incident_id"] == newer
    assert claim_for("idle") is None
    assert claim_for("next", domain="internal_route")["incident_id"] == next_eligible


def test_incident_claim_expiry_reclaims_incomplete_agent_runs(healing_db, make_claim_incident):
    engine, _, _ = healing_db
    iid = make_claim_incident()
    first = claim_for("A", lease=timedelta(seconds=30))
    token = first["claim_token"]
    run = healing.record_agent_run(agent_record(iid), claim_token=token)
    healing.record_diagnosis(**diagnosis_args(iid), claim_token=token)
    assert claim_for("B") is None
    expire_claim(engine, iid)
    assert_claim_error(lambda: healing.record_agent_run(agent_record(iid), claim_token=token))
    second = claim_for("B", max_hold=timedelta(hours=1))
    assert (second["incident_id"], second["worker_id"], second["fencing_seq"], second["reclaimed"]) == (iid, "B", 2, True)
    assert second["claim_token"] != token
    assert second["hold_until"] - second["claimed_at"] == timedelta(hours=1)
    new_run = healing.record_agent_run(agent_record(iid), claim_token=second["claim_token"])
    assert new_run["agent_run_id"] != run["agent_run_id"]
    assert healing.incident_detail(iid).status == "diagnosing"


def test_incident_claim_renewal_checks_owner_and_expiry(healing_db, make_claim_incident):
    engine, _, _ = healing_db
    iid = make_claim_incident()
    claim = claim_for("A", lease=timedelta(seconds=30))
    token = claim["claim_token"]
    assert_claim_error(lambda: healing.renew_incident_claim(iid, "wrong"))
    renewed = healing.renew_incident_claim(iid, token)
    assert renewed["lease_expires_at"] > claim["lease_expires_at"]
    assert {key: renewed[key] for key in renewed if key != "lease_expires_at"} == {
        key: value for key, value in claim.items() if key not in {"lease_expires_at", "reclaimed"}
    }
    expire_claim(engine, iid)
    assert_claim_error(lambda: healing.renew_incident_claim(iid, token))
    next_claim = claim_for("B")
    assert next_claim["incident_id"] == iid
    assert_claim_error(lambda: healing.renew_incident_claim(iid, token))


def test_incident_claim_repeated_renewal_stops_at_hold_until(make_claim_incident):
    iid = make_claim_incident()
    claim = claim_for("A", lease=timedelta(seconds=30), max_hold=timedelta(minutes=1))
    token = claim["claim_token"]
    capped = healing.renew_incident_claim(iid, token, lease=timedelta(hours=1))
    assert claim["lease_expires_at"] < capped["lease_expires_at"] == claim["hold_until"]
    assert capped["hold_until"] == claim["claimed_at"] + timedelta(minutes=1)
    for _ in range(3):
        assert healing.renew_incident_claim(iid, token, lease=timedelta(hours=1)) == capped


def test_incident_claim_a19_operator_can_submit_after_hold_limit_expires(client, healing_db, make_claim_incident):
    engine, headers, _ = healing_db
    iid = make_claim_incident(domain="internal_route")
    claim = claim_for("worker", domain="internal_route")
    capped = healing.renew_incident_claim(iid, claim["claim_token"], lease=timedelta(hours=1))
    assert capped["lease_expires_at"] == claim["hold_until"]

    body, key = plan_body(refs_for(iid)), uuid4()
    url = urls(iid)[2]
    assert_error(request_plan(client, headers, url, body, key=key), 409, "INCIDENT_CLAIMED")
    assert counts(engine, iid) == (0, 0, 0)
    expire_claim(engine, iid)
    response = request_plan(client, headers, url, body, key=key)
    assert response.status_code == 202
    assert response.json()["decided_by"] == "rule_policy"
    assert counts(engine, iid) == (1, 1, 0)


@pytest.mark.parametrize("lease,max_hold", [
    (timedelta(seconds=30), timedelta(seconds=29)),
    (timedelta(seconds=30), timedelta(hours=1, microseconds=1)),
    (timedelta(minutes=5), timedelta(minutes=4)),
    (timedelta(seconds=30), 600),
])
def test_incident_claim_rejects_invalid_max_hold(lease, max_hold):
    with pytest.raises(ApiError) as error:
        healing.claim_incident_for_agent("worker", lease=lease, max_hold=max_hold)
    assert (error.value.status, error.value.code) == (422, "VALIDATION_ERROR")


def test_incident_claim_release_is_idempotent_until_reclaimed(healing_db, make_claim_incident):
    engine, _, _ = healing_db
    iid = make_claim_incident()
    token = claim_for("A")["claim_token"]
    assert_claim_error(lambda: healing.release_incident_claim(iid, "wrong", reason="wrong"))
    assert healing.release_incident_claim(iid, token, reason="done", retry_after=timedelta(0)) is None
    healing.release_incident_claim(iid, token, reason="retry")
    with engine.connect() as db:
        assert db.execute(text("""
            SELECT released_at = updated_at, release_reason
            FROM public.incident_agent_claims WHERE incident_id = :iid
        """), {"iid": iid}).one() == (True, "done")
    assert_claim_error(lambda: healing.record_agent_run(agent_record(iid), claim_token=token))
    next_claim = claim_for("B")
    assert (next_claim["incident_id"], next_claim["fencing_seq"], next_claim["reclaimed"]) == (iid, 2, True)
    assert_claim_error(lambda: healing.release_incident_claim(iid, token, reason="late"))
    with engine.connect() as db:
        saved = db.execute(text("""
            SELECT * FROM public.incident_agent_claims WHERE incident_id = :iid
        """), {"iid": iid}).mappings().one()
        assert {key: saved[key] for key in next_claim if key != "reclaimed"} == {
            key: value for key, value in next_claim.items() if key != "reclaimed"
        }
        assert saved["released_at"] is None and saved["release_reason"] is None


def test_incident_claim_defer_waits_by_default_but_zero_allows_immediate_retry(healing_db, make_claim_incident):
    engine, _, _ = healing_db
    deferred = make_claim_incident()
    token = claim_for("worker")["claim_token"]
    healing.release_incident_claim(deferred, token, reason="deferred")
    healing.release_incident_claim(deferred, token, reason="retry", retry_after=timedelta(0))
    assert claim_for("worker") is None
    with engine.connect() as db:
        assert db.execute(text("""
            SELECT release_reason, retry_not_before - released_at
            FROM public.incident_agent_claims WHERE incident_id = :iid
        """), {"iid": deferred}).one() == ("deferred", timedelta(minutes=5))

    immediate = make_claim_incident(order=1)
    first = claim_for("worker")
    assert first["incident_id"] == immediate
    healing.release_incident_claim(immediate, first["claim_token"], reason="deferred", retry_after=timedelta(0))
    second = claim_for("worker")
    assert (second["incident_id"], second["fencing_seq"]) == (immediate, 2)


def test_incident_claim_reclaims_after_retry_time_and_clears_it(healing_db, make_claim_incident):
    engine, _, _ = healing_db
    iid = make_claim_incident()
    first = claim_for("A")
    healing.release_incident_claim(iid, first["claim_token"], reason="deferred", retry_after=timedelta(hours=1))
    assert claim_for("B") is None
    with engine.begin() as db:
        db.execute(text("""
            UPDATE public.incident_agent_claims SET retry_not_before = now() - interval '1 second'
            WHERE incident_id = :iid
        """), {"iid": iid})
    second = claim_for("B")
    assert (second["incident_id"], second["fencing_seq"], second["reclaimed"]) == (iid, 2, True)
    with engine.connect() as db:
        assert db.scalar(text("""
            SELECT retry_not_before IS NULL FROM public.incident_agent_claims WHERE incident_id = :iid
        """), {"iid": iid})


def test_incident_claim_default_attempt_limit_counts_released_claims(make_claim_incident):
    iid = make_claim_incident()
    for attempt in range(1, 4):
        claim = claim_for(f"worker-{attempt}")
        assert (claim["incident_id"], claim["fencing_seq"]) == (iid, attempt)
        healing.release_incident_claim(iid, claim["claim_token"], reason="deferred", retry_after=timedelta(0))
    assert claim_for("worker-4") is None


def test_incident_claim_attempt_limit_counts_expired_claims(healing_db, make_claim_incident):
    engine, _, _ = healing_db
    iid = make_claim_incident()
    first = claim_for("A", max_attempts=2)
    expire_claim(engine, iid)
    second = claim_for("B", max_attempts=2)
    assert (first["fencing_seq"], second["fencing_seq"], second["reclaimed"]) == (1, 2, True)
    expire_claim(engine, iid)
    assert claim_for("C", max_attempts=2) is None


def test_incident_claim_a19_operator_can_submit_after_last_claim_is_released(client, healing_db, make_claim_incident):
    engine, headers, _ = healing_db
    iid = make_claim_incident(domain="internal_route")
    claim = claim_for("worker", domain="internal_route", max_attempts=1)
    assert (claim["incident_id"], claim["fencing_seq"]) == (iid, 1)
    body, key = plan_body(refs_for(iid)), uuid4()
    url = urls(iid)[2]
    assert_error(request_plan(client, headers, url, body, key=key), 409, "INCIDENT_CLAIMED")
    assert counts(engine, iid) == (0, 0, 0)

    healing.release_incident_claim(iid, claim["claim_token"], reason="deferred")
    response = request_plan(client, headers, url, body, key=key)
    assert response.status_code == 202
    assert response.json()["decided_by"] == "rule_policy"
    assert counts(engine, iid) == (1, 1, 0)


@pytest.mark.parametrize("retry_after", [timedelta(microseconds=-1), timedelta(hours=1, microseconds=1), 0])
def test_incident_claim_rejects_invalid_retry_after(retry_after):
    with pytest.raises(ApiError) as error:
        healing.release_incident_claim("inc_unused", "ict_unused", reason="deferred", retry_after=retry_after)
    assert (error.value.status, error.value.code) == (422, "VALIDATION_ERROR")


@pytest.mark.parametrize("max_attempts", [0, 11, True, 3.5])
def test_incident_claim_rejects_invalid_max_attempts(max_attempts):
    with pytest.raises(ApiError) as error:
        healing.claim_incident_for_agent("worker", max_attempts=max_attempts)
    assert (error.value.status, error.value.code) == (422, "VALIDATION_ERROR")


def test_incident_claim_fences_stale_worker_and_preserves_valid_replays(healing_db, make_claim_incident):
    engine, _, _ = healing_db
    iid = make_claim_incident(domain="internal_route")
    old = claim_for("A", domain="internal_route")["claim_token"]
    expire_claim(engine, iid)
    token = claim_for("B", domain="internal_route")["claim_token"]
    run_record = agent_record(iid, agent_name="diagnosis")
    diagnosis = diagnosis_args(iid, agent_run_id="ar_notstored")
    plan = agent_plan_args(iid, "ar_notstored")
    assert_claim_error(lambda: healing.record_agent_run(run_record, claim_token=old))
    assert_claim_error(lambda: healing.record_diagnosis(**diagnosis, claim_token=old))
    assert_claim_error(lambda: healing.submit_agent_plan(**plan, claim_token=old))
    detail = healing.incident_detail(iid)
    assert detail.agent_runs == [] and detail.diagnosis is None
    assert [event["note"] for event in detail.status_history] == ["detected"]
    assert counts(engine, iid) == (0, 0, 0)

    run = healing.record_agent_run(run_record, claim_token=token)
    assert healing.record_agent_run(run_record, claim_token=token) == run
    diagnosis["agent_run_id"] = run["agent_run_id"]
    diagnostic_id = healing.record_diagnosis(**diagnosis, claim_token=token)
    assert healing.record_diagnosis(**diagnosis, claim_token=token) == diagnostic_id
    plan["agent_run_id"] = healing.record_agent_run(agent_record(iid), claim_token=token)["agent_run_id"]
    receipt = healing.submit_agent_plan(**plan, claim_token=token)
    assert healing.submit_agent_plan(**plan, claim_token=token) == receipt
    assert_claim_error(lambda: healing.record_agent_run(run_record, claim_token=old))
    assert_claim_error(lambda: healing.record_diagnosis(**diagnosis, claim_token=old))
    assert_claim_error(lambda: healing.submit_agent_plan(**plan, claim_token=old))
    assert counts(engine, iid) == (1, 1, 0)


def test_incident_claim_fences_tokenless_writes_only_while_active(healing_db, make_claim_incident):
    engine, _, _ = healing_db
    iid = make_claim_incident(domain="internal_route")
    recovery_run = healing.record_agent_run(agent_record(iid))["agent_run_id"]
    plan = agent_plan_args(iid, recovery_run)
    run_record = agent_record(iid, agent_name="diagnosis")
    claim = claim_for("worker", domain="internal_route")
    assert claim["incident_id"] == iid
    assert_claim_error(lambda: healing.record_agent_run(run_record), "INCIDENT_CLAIMED")
    assert_claim_error(lambda: healing.record_diagnosis(**diagnosis_args(iid)), "INCIDENT_CLAIMED")
    assert_claim_error(lambda: healing.submit_agent_plan(**plan), "INCIDENT_CLAIMED")
    expire_claim(engine, iid)
    run = healing.record_agent_run(run_record)
    assert healing.record_diagnosis(**diagnosis_args(iid, agent_run_id=run["agent_run_id"]))
    assert healing.submit_agent_plan(**plan)["attempt_id"]


def test_incident_claim_serializes_late_a19_while_new_worker_submits(healing_db, make_claim_incident, monkeypatch):
    engine, _, _ = healing_db
    iid = make_claim_incident(domain="internal_route")
    old = claim_for("A", domain="internal_route")["claim_token"]
    old_run = healing.record_agent_run(agent_record(iid), claim_token=old)["agent_run_id"]
    expire_claim(engine, iid)
    token = claim_for("B", domain="internal_route")["claim_token"]
    run = healing.record_agent_run(agent_record(iid), claim_token=token)["agent_run_id"]
    old_plan = agent_plan_args(iid, old_run, claim_token=old)
    new_plan = agent_plan_args(iid, run, claim_token=token)
    writing, late_arrived = Event(), Event()
    insert, read_incident = healing.store.add_plan, healing.store.incident

    def pause_before_insert(db, params):
        writing.set()
        assert late_arrived.wait(timeout=5)
        insert(db, params)

    def signal_before_incident_lock(db, incident_id, *, lock=False):
        if writing.is_set():
            late_arrived.set()
        return read_incident(db, incident_id, lock=lock)

    monkeypatch.setattr(healing.store, "add_plan", pause_before_insert)
    monkeypatch.setattr(healing.store, "incident", signal_before_incident_lock)
    with ThreadPoolExecutor(max_workers=2) as pool:
        winner = pool.submit(healing.submit_agent_plan, **new_plan)
        assert writing.wait(timeout=5)
        late = pool.submit(healing.submit_agent_plan, **old_plan)
        assert winner.result(timeout=5)["attempt_id"]
        assert_claim_error(lambda: late.result(timeout=5))
    assert counts(engine, iid) == (1, 1, 0)
    assert not any(event["note"] == "INCIDENT_CLAIM_LOST" for event in healing.incident_detail(iid).status_history)


def test_list_pending_reservations_orders_and_filters_execution_records(make_claim_incident, monkeypatch):
    first, second, failed = [make_claim_incident(domain="internal_route") for _ in range(3)]
    attempt_ids = []
    epoch = datetime(2000, 1, 2, tzinfo=timezone.utc)
    for index, iid in enumerate((first, second, failed)):
        at = epoch + timedelta(seconds=index)
        monkeypatch.setattr(healing, "now", lambda: at)
        body = healing.RecoveryPlanInput.model_validate(plan_body(refs_for(iid)))
        receipt = healing.healing_service.submit_plan(iid, body, submitted_by=uuid4(), idempotency_key=uuid4(),
                                                      request_id="req_pending")
        attempt_ids.append(receipt["attempt_id"])
    reserved, claimed, failed = attempt_ids
    assert healing.healing_service.claim_reservation(claimed) is not None
    assert healing.healing_service.claim_reservation(failed) is not None
    healing.record_application_failure(failed, failed_at=epoch + timedelta(minutes=1))
    pending = healing.list_pending_reservations()
    assert pending[:2] == [healing.get_reservation(reserved), healing.get_reservation(claimed)]
    assert failed not in {row["attempt_id"] for row in pending}
    assert healing.list_pending_reservations(statuses=["claimed"], limit=1) == [pending[1]]
    assert healing.list_pending_reservations(statuses=["reserved"], limit=1) == [pending[0]]
    assert healing.list_pending_reservations(statuses=[], limit=1) == []


def test_incident_claim_rls_allows_only_operator_and_admin_reads(healing_db, make_claim_incident):
    _, _, actors = healing_db
    iid = make_claim_incident()
    claim_for("worker")
    app_engine = create_engine(os.environ["TEST_DB_APP_URL"], hide_parameters=True)
    try:
        for role, visibility in (("user", 0), ("operator", 1), ("admin", 1)):
            with app_engine.begin() as db:
                db.execute(text("SELECT set_config('app.user_id', :uid, true)"), {"uid": str(actors[role])})
                assert db.scalar(text("SELECT count(*) FROM public.incident_agent_claims WHERE incident_id = :iid"),
                                 {"iid": iid}) == visibility
                with pytest.raises(DBAPIError) as error:
                    db.execute(text("UPDATE public.incident_agent_claims SET worker_id = 'blocked'"))
                assert error.value.orig.sqlstate == "42501"
                db.rollback()
    finally:
        app_engine.dispose()


def test_incident_claim_migration_down_refuses_existing_rows(make_claim_incident):
    owner_url = os.environ.get("TEST_DB_MIGRATION_URL")
    if not owner_url:
        pytest.skip("마이그레이션 시험에는 TEST_DB_MIGRATION_URL이 필요합니다.")
    iid = make_claim_incident()
    claim_for("worker")
    owner = create_engine(owner_url, hide_parameters=True)
    down = Path(__file__).resolve().parents[3] / "Docs" / "Step 2" / "db" / "036_incident_agent_claims_down.sql"
    try:
        with pytest.raises(DBAPIError, match="보존해야 하는 사건 선점 기록"):
            with owner.begin() as db:
                db.exec_driver_sql(down.read_text(encoding="utf-8"))
        with owner.connect() as db:
            assert db.scalar(text("SELECT worker_id FROM public.incident_agent_claims WHERE incident_id = :iid"),
                             {"iid": iid}) == "worker"
    finally:
        owner.dispose()


def test_agent_run_receipt_is_committed_and_only_metadata_is_saved(healing_db, make_incident):
    engine, _, _ = healing_db
    iid, _, _ = make_incident()
    record = agent_record(
        iid, model="fixture-model", prompt_version="v1", tokens_in=12, tokens_out=4, cost_usd=Decimal("0.001"),
        outcome={"decision": "select", "cause": "capacity"}, raw_response="model text",
        question="question text", destination="destination text", exception_message="error text",
        input_ref="input text", output_ref="output text", tool_calls=[{"raw": "tool text"}], run_id="run_Test01",
    )
    receipt = healing.record_agent_run(record)
    run_id = receipt["agent_run_id"]
    assert re.fullmatch(r"ar_[0-9A-Za-z]{6,26}", run_id)
    assert receipt == {"incident_id": iid, "agent_name": "recovery", "status": "ok", "agent_run_id": run_id}
    with engine.connect() as db:
        row = db.execute(text("SELECT * FROM public.agent_runs WHERE incident_id = :iid"),
                         {"iid": iid}).mappings().one()
    assert row["agent_run_id"] == run_id
    assert row["started_at"] == datetime.fromisoformat(record["started_at"])
    assert row["ended_at"] == datetime.fromisoformat(record["ended_at"])
    assert all(row[key] == record[key] for key in ("model", "prompt_version", "tokens_in", "tokens_out", "cost_usd"))
    assert row["input_ref"] is row["output_ref"] is row["run_id"] is None
    assert row["tool_calls"] == []
    assert not set(row) & {"outcome", "raw_response", "question", "destination", "exception_message"}


def test_agent_run_explicit_id_replay_checks_identity(healing_db, make_incident):
    engine, _, _ = healing_db
    iid, _, _ = make_incident()
    other, _, _ = make_incident()
    record = agent_record(iid)
    run_id = f"ar_{uuid4().hex[:20]}"
    first = healing.record_agent_run(record, agent_run_id=run_id)
    assert first["agent_run_id"] == run_id
    assert healing.record_agent_run({**record, "model": "late-metadata"}, agent_run_id=run_id) == first
    for patch in (
        {"incident_id": other}, {"agent_name": "diagnosis"}, {"status": "failed"},
        {"started_at": (datetime.fromisoformat(record["started_at"]) - timedelta(seconds=1)).isoformat()},
        {"ended_at": record["started_at"]},
    ):
        with pytest.raises(ApiError) as error:
            healing.record_agent_run({**record, **patch}, agent_run_id=run_id)
        assert (error.value.status, error.value.code) == (409, "AGENT_RUN_CONFLICT")
    with engine.connect() as db:
        row = db.execute(text("""
            SELECT model, prompt_version, tokens_in, tokens_out, cost_usd
            FROM public.agent_runs WHERE incident_id = :iid
        """), {"iid": iid}).one()
    assert tuple(row) == (None, None, None, None, None)


@pytest.mark.parametrize("patch", [
    {"agent_name": "festival"}, {"status": "pending"}, {"started_at": "2026-01-01T00:00:00"},
    {"ended_at": None}, {"ended_at": "no-date"}, {"ended_at": "2026-01-01T00:00:00"},
    {"ended_at": "2000-01-01T00:00:00Z"}, {"ended_at": "2999-01-01T00:00:00Z"},
])
def test_agent_run_invalid_record(patch, make_incident):
    iid, _, _ = make_incident()
    with pytest.raises(ApiError) as error:
        healing.record_agent_run(agent_record(iid, **patch))
    assert (error.value.status, error.value.code) == (422, "VALIDATION_ERROR")
    assert healing.incident_detail(iid).agent_runs == []


def test_agent_run_unknown_incident_and_invalid_id(healing_db, make_incident):
    with pytest.raises(ApiError) as error:
        healing.record_agent_run(agent_record("inc_Missing"))
    assert (error.value.status, error.value.code) == (404, "INCIDENT_NOT_FOUND")
    iid, _, _ = make_incident()
    with pytest.raises(ApiError) as error:
        healing.record_agent_run(agent_record(iid), agent_run_id="ar_bad")
    assert (error.value.status, error.value.code) == (422, "VALIDATION_ERROR")


def test_agent_run_implicit_replay_is_serialized(make_incident):
    iid, _, _ = make_incident()
    record = agent_record(iid)
    offset = timezone(timedelta(hours=9))
    same = {**record, **{key: datetime.fromisoformat(record[key]).astimezone(offset).isoformat()
                         for key in ("started_at", "ended_at")}}
    gate = Barrier(2, timeout=5)

    def persist(item):
        gate.wait()
        return healing.record_agent_run(item)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.map(persist, (record, same))
    assert first == second
    assert healing.record_agent_run(record) == first
    for patch in ({"status": "failed"}, {"ended_at": record["started_at"]}):
        with pytest.raises(ApiError) as error:
            healing.record_agent_run({**record, **patch})
        assert (error.value.status, error.value.code) == (409, "AGENT_RUN_CONFLICT")
    assert len(healing.incident_detail(iid).agent_runs) == 1
    next_run = healing.record_agent_run({**record, "started_at": record["ended_at"]})
    assert next_run["agent_run_id"] != first["agent_run_id"]
    assert len(healing.incident_detail(iid).agent_runs) == 2


def test_agent_diagnosis_replay_is_serialized_and_compares_all_fields(healing_db, make_incident):
    engine, _, _ = healing_db
    iid, _, _ = make_incident()
    run_id = healing.record_agent_run(agent_record(iid, agent_name="diagnosis"))["agent_run_id"]
    diagnosis = dict(verified_facts={"depth": 13, "normal": True}, hypotheses=["capacity"], unknowns=[],
                     affected_features=["route"], evidence_refs=refs_for(iid))
    gate = Barrier(2, timeout=5)

    def persist():
        gate.wait()
        return healing.record_diagnosis(iid, agent_run_id=run_id, **diagnosis)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = [future.result() for future in (pool.submit(persist), pool.submit(persist))]
    assert first == second and re.fullmatch(r"diag_[0-9A-Za-z]{6,26}", first)
    reordered = {**diagnosis, "verified_facts": {"normal": True, "depth": 13}}
    assert healing.record_diagnosis(iid, agent_run_id=run_id, **reordered) == first
    for patch in (
        {"verified_facts": {"depth": 13, "normal": 1}}, {"hypotheses": []}, {"unknowns": ["noise"]},
        {"affected_features": []}, {"evidence_refs": diagnosis["evidence_refs"][:1]},
    ):
        with pytest.raises(ApiError) as error:
            healing.record_diagnosis(iid, agent_run_id=run_id, **{**diagnosis, **patch})
        assert (error.value.status, error.value.code) == (409, "DIAGNOSIS_CONFLICT")
    with engine.connect() as db:
        assert db.scalars(text("SELECT diagnostic_id FROM public.incident_diagnostics WHERE incident_id = :iid"),
                          {"iid": iid}).all() == [first]
    history = healing.incident_detail(iid).status_history
    assert [event["ref_id"] for event in history if event["note"] == "diagnosis_recorded"] == [first]


@pytest.mark.parametrize("case", ["missing", "empty", "malformed", "foreign", "diagnosis", "failed", "unfinished",
                                  "missing_service_identity"])
def test_a19_agent_submission_requires_completed_recovery_and_service_identity(case, healing_db, make_incident):
    engine, _, _ = healing_db
    iid, _, _ = make_incident()
    submitted_by = uuid4()
    if case in ("missing", "empty", "malformed"):
        run_id = {"missing": None, "empty": "", "malformed": "bad"}[case]
    elif case == "unfinished":
        run_id = f"ar_{uuid4().hex[:20]}"
        with engine.begin() as db:
            db.execute(text("""
                INSERT INTO public.agent_runs (agent_run_id, incident_id, agent_name, status, started_at)
                VALUES (:rid, :iid, 'recovery', 'ok', now())
            """), dict(rid=run_id, iid=iid))
    else:
        run_incident = make_incident()[0] if case == "foreign" else iid
        record = agent_record(run_incident, agent_name="diagnosis" if case == "diagnosis" else "recovery",
                              status="failed" if case == "failed" else "ok")
        run_id = healing.record_agent_run(record)["agent_run_id"]
        if case == "missing_service_identity":
            submitted_by = None
    with pytest.raises(ApiError) as error:
        healing.submit_agent_plan(iid, plan_body(refs_for(iid)), agent_run_id=run_id, submitted_by=submitted_by,
                                  idempotency_key=uuid4(), request_id="req_agent_invalid")
    assert (error.value.status, error.value.code) == (422, "VALIDATION_ERROR")
    assert counts(engine, iid) == (0, 0, 0)


def test_a19_agent_submission_reserves_and_replays_one_plan(healing_db, make_incident):
    engine, _, _ = healing_db
    iid, _, _ = make_incident()
    run_id = healing.record_agent_run(agent_record(iid))["agent_run_id"]
    another_run = healing.record_agent_run(agent_record(iid), agent_run_id=f"ar_{uuid4().hex[:20]}")["agent_run_id"]
    submitted_by, key = uuid4(), uuid4()
    body = plan_body(refs_for(iid))
    args = dict(agent_run_id=run_id, submitted_by=submitted_by, idempotency_key=key, request_id="req_agent")
    receipt = healing.submit_agent_plan(iid, body, **args)
    assert receipt["decided_by"] == "recovery_agent"
    assert receipt["execution"] == "scheduled_by_policy_gate"
    assert healing.get_reservation(receipt["attempt_id"])["status"] == "reserved"
    replay = {**args, "request_id": "req_agent_retry"}
    assert healing.submit_agent_plan(iid, healing.RecoveryPlanInput.model_validate(body), **replay) == receipt
    with pytest.raises(ApiError) as reused_run:
        healing.submit_agent_plan(iid, body, **{**args, "idempotency_key": uuid4()})
    assert (reused_run.value.status, reused_run.value.code) == (409, "AGENT_RUN_ALREADY_SUBMITTED")
    with pytest.raises(ApiError) as reused_key:
        healing.submit_agent_plan(iid, body, **{**args, "agent_run_id": another_run})
    assert (reused_key.value.status, reused_key.value.code) == (409, "IDEMPOTENCY_CONFLICT")
    assert counts(engine, iid) == (1, 1, 0)
    with engine.connect() as db:
        assert db.execute(text("""
            SELECT agent_run_id, submitted_by, request_id FROM public.recovery_plans WHERE incident_id = :iid
        """), {"iid": iid}).one() == (run_id, submitted_by, "req_agent")
    assert [event["actor"] for event in healing.incident_detail(iid).status_history
            if event["note"] == "reserved"] == ["recovery_agent"]


def test_a19_agent_run_cannot_submit_two_plans_concurrently(healing_db, make_incident):
    engine, _, _ = healing_db
    iid, _, _ = make_incident()
    run_id = healing.record_agent_run(agent_record(iid))["agent_run_id"]
    body = {"decision": "defer", "reasons": ["다음 관측 대기"], "evidence_refs": refs_for(iid)}
    submitted_by = uuid4()
    gate = Barrier(2, timeout=5)

    def submit(key):
        gate.wait()
        try:
            return healing.submit_agent_plan(iid, body, agent_run_id=run_id, submitted_by=submitted_by,
                                             idempotency_key=key, request_id="req_agent_concurrent")["decided_by"]
        except ApiError as error:
            assert error.status == 409
            return error.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = set(pool.map(submit, (uuid4(), uuid4())))
    assert results == {"recovery_agent", "AGENT_RUN_ALREADY_SUBMITTED"}
    assert counts(engine, iid) == (1, 0, 0)


def test_a19_operator_http_preserves_optional_run_and_separate_key(client, healing_db, make_incident):
    engine, headers, actors = healing_db
    iid, _, _ = make_incident()
    body = plan_body(refs_for(iid))
    key = uuid4()
    url = urls(iid)[2]
    response = request_plan(client, headers, url, body, key=key)
    assert response.status_code == 202 and response.json()["decided_by"] == "rule_policy"
    assert request_plan(client, headers, url, body, key=key).json() == response.json()
    with engine.connect() as db:
        assert db.execute(text("""
            SELECT agent_run_id, submitted_by FROM public.recovery_plans WHERE incident_id = :iid
        """), {"iid": iid}).one() == (None, actors["operator"])
    run_id = healing.record_agent_run(agent_record(iid))["agent_run_id"]
    with pytest.raises(ApiError) as collision:
        healing.submit_agent_plan(iid, body, agent_run_id=run_id, submitted_by=actors["operator"],
                                  idempotency_key=key, request_id="req_agent_reused_operator_key")
    assert (collision.value.status, collision.value.code) == (409, "IDEMPOTENCY_CONFLICT")
    assert counts(engine, iid) == (1, 1, 0)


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
    assert "impact_30s" not in first and "impact_30s" not in first["detection"]
    assert "impact_30s" not in fault and "impact_30s" not in fault["series"][-1]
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
    assert next(item["reason"] for item in allowed["not_allowed"] if item["action"] == R1) == "기본 _flights 외 독립 복구 토글 미제공"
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


@pytest.mark.parametrize("id_param", ["incident_id", "simulation_id"])
def test_metrics_caps_long_default_period(client, healing_db, make_incident, monkeypatch, id_param):
    _, headers, _ = healing_db
    iid, sid, start = make_incident()
    end = start + timedelta(hours=30)
    monkeypatch.setattr(healing, "now", lambda: end)
    url = ADMIN + "/route-metrics"
    params = {id_param: iid if id_param == "incident_id" else sid}
    cutoff = end - timedelta(hours=24)
    with healing.store.transaction() as db:
        recent = healing.store.add_metric(db, metric(cutoff), sid, iid)

    response = client.get(url, params=params, headers=headers())
    assert response.status_code == 200
    result = response.json()
    assert datetime.fromisoformat(result["from"]) == cutoff
    assert datetime.fromisoformat(result["to"]) == end
    assert result["evidence_refs"] == [f"rqm_{recent}"]

    for bounds in ({"from": start.isoformat()}, {"to": end.isoformat()},
                   {"from": start.isoformat(), "to": end.isoformat()}):
        assert_error(client.get(url, params={**params, **bounds}, headers=headers()), 422, "VALIDATION_ERROR")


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
        refs, stop_condition={"max_minutes": 7, "rollback_if": "거절 증가"},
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


@pytest.mark.parametrize("phase", ["baseline", "after_action"])
def test_a16_returns_comparison_metric_refs_but_a19_rejects_them(client, healing_db, make_incident, phase):
    engine, headers, _ = healing_db
    iid, sid, start = make_incident()
    with healing.store.transaction() as db:
        metric_id = healing.store.add_metric(db, metric(start + timedelta(seconds=20), phase), sid, iid)
    ref = f"rqm_{metric_id}"
    metrics = client.get(ADMIN + "/route-metrics", params={"incident_id": iid, "phase": phase}, headers=headers())
    assert metrics.status_code == 200
    assert ref in metrics.json()["evidence_refs"]
    diagnosis = healing.build_diagnosis_input(iid)
    assert diagnosis["metric_id"] == refs_for(iid)[-1] and diagnosis["phase"] == "fault"
    assert_error(request_plan(client, headers, urls(iid)[2], plan_body([diagnosis["metric_id"], ref])),
                 400, "EVIDENCE_REQUIRED")
    assert counts(engine, iid) == (0, 0, 0)


def test_diagnosis_impact_aggregates_three_windows(healing_db, make_incident):
    engine, _, _ = healing_db
    iid, _, start = make_incident()
    with engine.begin() as db:
        db.execute(text("""
            UPDATE public.route_query_metrics
            SET offered_requests = 40, accepted_count = 36, valid_completed_count = 30,
                rejections = 4, timeouts = 5, errors = 1, unique_route_keys = 4, duplicate_ratio = 0.9
            WHERE incident_id = :iid AND window_at = :start
        """), dict(iid=iid, start=start))
    refs = refs_for(iid)
    inputs = healing.build_diagnosis_input(iid)
    detection = inputs["detection"]
    assert inputs["metric_id"] == refs[-1] and inputs["evidence_refs"] == [refs[-1]]
    assert (inputs["offered_requests"], inputs["valid_completed_count"], inputs["rejections"],
            inputs["timeouts"], inputs["duplicate_ratio"]) == (20, 18, 1, 1, 0.1)
    assert inputs["impact_30s"] == {
        "from": detection["from"], "to": detection["to"], "complete": True, "metric_ids": refs,
        "offered_requests": 80, "accepted_count": 74, "valid_completed_count": 66,
        "rejections": 6, "timeouts": 7, "errors": 1,
        "valid_completed_rate": 0.825, "error_rate": 0.175,
        "duplicate_ratio_lower_bound": 0.5,
        "duplicate_ratio_rule": "1 - sum(unique_route_keys)/sum(offered_requests)",
    }


def test_diagnosis_baseline_aggregates_preceding_live_windows(healing_db, make_simulation):
    sid, _ = make_simulation()
    start = datetime(2025, 1, 16, tzinfo=timezone.utc)
    refs = []
    for offset, p95, queue, inflight, upstream in [
        (-30, 700, 1, 4, 120), (-20, 600, 3, 5, 180), (-10, 500, 2, 6, None),
    ]:
        item = live_metric(start + timedelta(seconds=offset), p95=p95, queue=queue).model_copy(update={
            "inflight_max": inflight, "upstream_p95_ms": upstream,
        })
        refs.append(healing.record_route_metric(item))
    healing.record_route_metric(live_metric(start - timedelta(seconds=40), p95=9000))
    healing.record_route_metric(live_metric(start - timedelta(seconds=20), p95=9000), simulation_id=sid)
    impact_refs = [healing.record_route_metric(live_metric(start + timedelta(seconds=offset)))
                   for offset in (0, 10, 20)]
    iid = detect_live(start, [*impact_refs, refs[-1]])

    inputs = healing.build_diagnosis_input(iid)
    assert inputs["baseline_30s"] == {
        "from": (start - timedelta(seconds=30)).isoformat(), "to": inputs["detection"]["from"],
        "metric_ids": refs, "complete": True,
        "offered_requests": 60, "accepted_count": 57, "valid_completed_count": 54,
        "rejections": 3, "timeouts": 3, "errors": 0, "valid_completed_rate": 0.9, "error_rate": 0.1,
        "p95_ms": 700, "internal_p95_ms": 300, "upstream_p95_ms": 180, "queue_depth_max": 3, "inflight_max": 6,
    }
    assert inputs["impact_30s"]["metric_ids"] == impact_refs and inputs["impact_30s"]["complete"] is True
    assert inputs["evidence_refs"] == impact_refs[-1:]
    assert inputs["detection_rule"] == healing.incident_detail(iid).detection_rule == "p95_ms > 3000 for 30s"
    assert inputs["threshold_exceeded_for_s"] == inputs["detection"]["threshold_exceeded_for_s"] == 30
    assert inputs["inflight_max"] == 20 and inputs["configured_concurrency_limit"] is None
    assert inputs["configured_concurrency_limit_reason"]


@pytest.mark.parametrize("has_window", [True, False], ids=["partial", "empty"])
def test_diagnosis_baseline_reports_only_observed_values(healing_db, has_window):
    start = datetime(2025, 1, 17 if has_window else 18, tzinfo=timezone.utc)
    foreign = healing.record_route_metric(live_metric(start - timedelta(seconds=30)))
    detect_live(start - timedelta(seconds=40), [foreign])
    refs = []
    if has_window:
        item = live_metric(start - timedelta(seconds=20)).model_copy(update={
            "offered_requests": 0, "accepted_count": 0, "valid_completed_count": 0, "rejections": 0,
            "timeouts": 0, "errors": 0, "unique_route_keys": 0, "p95_ms": None, "internal_p95_ms": None,
            "upstream_p95_ms": None, "queue_depth_max": None, "inflight_max": 0,
        })
        refs.append(healing.record_route_metric(item))
    iid = detect_live(start, [healing.record_route_metric(live_metric(start + timedelta(seconds=20)))])

    baseline = healing.build_diagnosis_input(iid)["baseline_30s"]
    assert datetime.fromisoformat(baseline["from"]) == start - timedelta(seconds=30)
    assert datetime.fromisoformat(baseline["to"]) == start
    assert baseline["complete"] is False and baseline["metric_ids"] == refs
    for key in ("offered_requests", "accepted_count", "valid_completed_count", "rejections", "timeouts", "errors",
                "inflight_max"):
        assert baseline[key] == (0 if has_window else None)
    for key in ("valid_completed_rate", "error_rate", "p95_ms", "internal_p95_ms", "upstream_p95_ms", "queue_depth_max"):
        assert baseline[key] is None


def test_diagnosis_baseline_reads_only_baseline_phase_for_simulation(make_simulation):
    sid, start = make_simulation()
    past = start - timedelta(seconds=30)
    refs = [healing.record_route_metric(metric(past + timedelta(seconds=offset), "baseline", p95=1500),
                                        simulation_id=sid, test_mode=True) for offset in (0, 10, 20)]
    healing.record_route_metric(metric(past, "fault", p95=9000), simulation_id=sid, test_mode=True)
    impact_ref = healing.record_route_metric(metric(start + timedelta(seconds=20)), simulation_id=sid, test_mode=True)
    iid = healing.record_detection(detection=detection_window(start), metric_ids=[refs[0], impact_ref],
                                   detection_rule="simulated", simulation_id=sid, test_mode=True)

    assert refs_for(iid) == [impact_ref]
    baseline = healing.build_diagnosis_input(iid)["baseline_30s"]
    assert baseline["metric_ids"] == refs and baseline["complete"] is True
    assert baseline["p95_ms"] == 1500 and baseline["offered_requests"] == 60


def test_diagnosis_impact_filters_phase_evidence_incident_and_window(make_simulation, make_incident):
    sid, start = make_simulation()
    other, other_sid, _ = make_incident(empty=True)
    last_window = start + timedelta(seconds=20)
    with healing.store.transaction() as db:
        last = healing.store.add_metric(db, metric(last_window), sid)
        first = healing.store.add_metric(db, metric(start), sid)
        middle = healing.store.add_metric(db, metric(start + timedelta(seconds=10)), sid)
        baseline = healing.store.add_metric(db, metric(last_window, "baseline"), sid)
        after = healing.store.add_metric(db, metric(last_window, "after_action"), sid)
        foreign = healing.store.add_metric(db, metric(last_window), other_sid, other)
        outside = healing.store.add_metric(db, metric(start + timedelta(seconds=30)), sid)
        unreferenced = healing.store.add_metric(db, metric(last_window, "live"), sid)
        iid = add_diagnosis_case(
            db, sid, start, [first, middle, last, baseline, after, outside, unreferenced],
            [baseline, after, foreign, outside, last, middle, first],
        )

    refs = [f"rqm_{mid}" for mid in (first, middle, last)]
    inputs = healing.build_diagnosis_input(iid)
    assert inputs["metric_id"] == refs[-1] and inputs["evidence_refs"] == [refs[-1]]
    impact = inputs["impact_30s"]
    assert impact["complete"] is True and impact["metric_ids"] == refs
    assert impact["offered_requests"] == 60


def test_diagnosis_impact_reports_partial_totals_for_missing_window(make_simulation):
    sid, start = make_simulation()
    with healing.store.transaction() as db:
        ids = [healing.store.add_metric(db, metric(start + timedelta(seconds=offset)), sid) for offset in (0, 20)]
        iid = add_diagnosis_case(db, sid, start, ids, ids)

    impact = healing.build_diagnosis_input(iid)["impact_30s"]
    assert impact["complete"] is False and impact["metric_ids"] == [f"rqm_{mid}" for mid in ids]
    assert (impact["offered_requests"], impact["accepted_count"], impact["valid_completed_count"],
            impact["rejections"], impact["timeouts"], impact["errors"]) == (40, 38, 36, 2, 2, 0)
    assert impact["valid_completed_rate"] == 0.9 and impact["error_rate"] == 0.1
    assert impact["duplicate_ratio_lower_bound"] == pytest.approx(0.1)


def test_diagnosis_impact_counts_both_rows_in_a_duplicate_window(make_simulation):
    sid, start = make_simulation()
    with healing.store.transaction() as db:
        ids = [healing.store.add_metric(db, metric(start + timedelta(seconds=offset)), sid) for offset in (0, 20)]
        duplicate = healing.store.add_metric(db, metric(start + timedelta(seconds=20), "live"), sid)
        iid = add_diagnosis_case(db, sid, start, [*ids, duplicate], [duplicate, *ids])
    duplicate_ref = f"rqm_{duplicate}"

    inputs = healing.build_diagnosis_input(iid)
    assert inputs["metric_id"] == duplicate_ref and inputs["evidence_refs"] == [duplicate_ref]
    impact = inputs["impact_30s"]
    assert impact["complete"] is False and impact["metric_ids"] == [f"rqm_{mid}" for mid in (*ids, duplicate)]
    assert impact["offered_requests"] == 60


def test_diagnosis_impact_zero_offered_has_no_ratios(healing_db, make_incident):
    engine, _, _ = healing_db
    iid, _, _ = make_incident()
    with engine.begin() as db:
        db.execute(text("""
            UPDATE public.route_query_metrics
            SET offered_requests = 0, accepted_count = 0, valid_completed_count = 0, rejections = 0,
                timeouts = 0, errors = 0, unique_route_keys = 0, duplicate_ratio = NULL
            WHERE incident_id = :iid AND phase = 'fault'
        """), dict(iid=iid))

    impact = healing.build_diagnosis_input(iid)["impact_30s"]
    assert impact["complete"] is True and impact["offered_requests"] == 0
    assert impact["valid_completed_rate"] is impact["error_rate"] is impact["duplicate_ratio_lower_bound"] is None


@pytest.mark.parametrize("unique_keys", [100, -100])
def test_diagnosis_impact_out_of_range_lower_bound_is_null(healing_db, make_incident, unique_keys):
    engine, _, _ = healing_db
    iid, _, start = make_incident()
    with engine.begin() as db:
        db.execute(text("""
            UPDATE public.route_query_metrics SET unique_route_keys = :unique_keys
            WHERE incident_id = :iid AND window_at = :start
        """), dict(iid=iid, start=start, unique_keys=unique_keys))

    impact = healing.build_diagnosis_input(iid)["impact_30s"]
    assert impact["complete"] is True and impact["valid_completed_rate"] == 0.9
    assert impact["duplicate_ratio_lower_bound"] is None


def test_a19_rejects_real_diagnosis_from_another_incident(client, healing_db, make_incident):
    engine, headers, _ = healing_db
    iid, _, _ = make_incident()
    other, _, _ = make_incident()
    diagnostic_id = healing.record_diagnosis(
        other, verified_facts={"queue_depth": 13}, hypotheses=[], unknowns=[], evidence_refs=refs_for(other),
    )
    assert healing.incident_detail(other).diagnosis["diagnostic_id"] == diagnostic_id

    body = plan_body([*refs_for(iid), diagnostic_id])
    assert_error(request_plan(client, headers, urls(iid)[2], body), 400, "EVIDENCE_REQUIRED")
    assert counts(engine, iid) == (0, 0, 0)


def test_a19_rejection_audit_identifies_submitter(client, healing_db, make_incident):
    engine, headers, actors = healing_db
    iid, _, _ = make_incident()
    agent_id = f"ar_{uuid4().hex[:20]}"
    with engine.begin() as db:
        db.execute(text("""
            INSERT INTO public.agent_runs(agent_run_id,incident_id,agent_name,status,started_at,ended_at)
            VALUES (:run,:iid,'recovery','ok',now(),now())
        """), dict(run=agent_id, iid=iid))
    body = plan_body(refs_for(iid), action=R1, rejected_actions=[])
    assert_error(request_plan(client, headers, urls(iid)[2], body, trace="req_operator"), 403, "ACTION_NOT_ALLOWED")
    with pytest.raises(ApiError) as error:
        healing.healing_service.submit_plan(
            iid, healing.RecoveryPlanInput.model_validate(body), idempotency_key=uuid4(),
            submitted_by=actors["operator"], request_id="req_agent", agent_run_id=agent_id,
        )
    assert (error.value.status, error.value.code) == (403, "ACTION_NOT_ALLOWED")
    history = healing.incident_detail(iid).status_history
    assert [(event["ref_id"], event["actor"]) for event in history if event["note"] == "ACTION_NOT_ALLOWED"] == [
        ("req_operator", "operator"), ("req_agent", "recovery_agent"),
    ]
    assert counts(engine, iid) == (0, 0, 0)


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


def test_concurrent_claims_assign_reservation_to_one_executor(client, healing_db, make_incident):
    engine, headers, _ = healing_db
    iid, _, _ = make_incident()
    response = request_plan(client, headers, urls(iid)[2], plan_body(refs_for(iid)))
    assert response.status_code == 202
    attempt_id = response.json()["attempt_id"]
    gate = Barrier(2)

    def claim():
        executor = healing.HealingService(healing.W48RecoveryPolicy())
        gate.wait(timeout=10)
        return executor.claim_reservation(attempt_id)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(claim) for _ in range(2)]
        results = [future.result(timeout=10) for future in futures]

    assert results.count(None) == 1
    winner = next(result for result in results if result is not None)
    assert winner["attempt_id"] == attempt_id and winner["status"] == "claimed"
    assert healing.get_reservation(attempt_id)["status"] == "claimed"
    events = healing.incident_detail(iid).status_history
    assert [event["note"] for event in events if event["ref_id"] == attempt_id] == ["reserved", "claimed"]
    assert counts(engine, iid) == (1, 1, 0)


class NewPolicy(healing.W48RecoveryPolicy):
    def evaluate(self, *args, **kwargs):
        return super().evaluate(*args, **kwargs).model_copy(update={"policy_version": "w48-v2"})


def test_attempt_budget_and_policy_recheck(client, healing_db, make_incident):
    engine, headers, _ = healing_db
    iid, _, _ = make_incident()
    _, allowed_url, url = urls(iid)
    body = plan_body(refs_for(iid))
    reservation = request_plan(client, headers, url, body)
    assert reservation.status_code == 202
    cancelled = reservation.json()["attempt_id"]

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


@pytest.mark.parametrize(("status", "note"), [("cancelled", "POLICY_CHANGED"), ("failed", "application_failed")])
def test_can_close_after_unapplied_retry(client, healing_db, make_incident, status, note):
    engine, headers, _ = healing_db
    iid, _, _ = make_incident()
    url = urls(iid)[2]
    body = plan_body(refs_for(iid))
    response = request_plan(client, headers, url, body)
    assert response.status_code == 202
    first_id = response.json()["attempt_id"]
    enabled = healing.healing_service.claim_reservation(first_id)["claimed_at"]
    healing.record_application(first_id, enabled_at=enabled)
    healing.record_rollback(first_id, disabled_at=enabled, reason="재검증 후 효과 없음")
    healing.record_validation(first_id, validated_at=enabled, result="no_effect", stop_reason="no_effect",
                              after_metrics={"p95_ms": 4375})
    assert healing.incident_detail(iid).status == "validating"

    response = request_plan(client, headers, url, body)
    assert response.status_code == 202
    second_id = response.json()["attempt_id"]
    assert healing.incident_detail(iid).status == "recovering"
    if status == "cancelled":
        assert healing.HealingService(NewPolicy()).claim_reservation(second_id) is None
    else:
        claim = healing.healing_service.claim_reservation(second_id)
        healing.record_application_failure(second_id, failed_at=claim["claimed_at"])

    reservation = healing.get_reservation(second_id)
    assert reservation["status"] == status
    detail = healing.incident_detail(iid)
    assert detail.status == "validating"
    event = detail.status_history[-1]
    assert (event["from"], event["to"], event["note"], event["ref_id"]) == ("recovering", "validating", note, second_id)
    healing.close_incident(iid, attempt_id=first_id, closed_at=reservation["completed_at"], final_mode="unresolved",
                           offered_requests=60, verified_route_count=54, ui_data_mode="degraded")
    detail = healing.incident_detail(iid)
    assert detail.status == "closed" and detail.final_mode == "unresolved"
    assert detail.status_history[-1]["ref_id"] == first_id
    assert counts(engine, iid) == (2, 2, 1)


def test_invalid_application_time_is_not_a_store_error(client, healing_db, make_incident):
    engine, headers, _ = healing_db
    iid, _, _ = make_incident()
    response = request_plan(client, headers, urls(iid)[2], plan_body(refs_for(iid)))
    assert response.status_code == 202
    attempt_id = response.json()["attempt_id"]
    claim = healing.healing_service.claim_reservation(attempt_id)
    with pytest.raises(ValueError, match="예약 선점 전"):
        healing.record_application(attempt_id, enabled_at=claim["claimed_at"] - timedelta(seconds=1))
    assert healing.get_reservation(attempt_id)["status"] == "claimed"
    assert counts(engine, iid) == (1, 1, 0)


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


def test_admin_incident_list_filters_runtime_and_paginates(client, healing_db):
    engine, headers, _ = healing_db
    ids = [f"inc_{uuid4().hex[:20]}" for _ in range(3)]
    detected_at = datetime.now(timezone.utc) - timedelta(minutes=5)
    with engine.begin() as db:
        for incident_id, status, test_mode in zip(ids, ("open", "closed", "open"), (False, False, True), strict=True):
            db.execute(text("""
                INSERT INTO public.incident_logs
                    (incident_id, failure_domain, detection_rule, detected_at, injected_test,
                     status, closed_at, before_metrics)
                VALUES (:id, 'internal_route', 'fixture', :at, :test_mode, :status,
                        CASE WHEN :status = 'closed' THEN :at ELSE NULL END, '{}')
            """), {"id": incident_id, "at": detected_at, "test_mode": test_mode, "status": status})

    params = {"from": (detected_at - timedelta(seconds=1)).isoformat(),
              "to": (detected_at + timedelta(seconds=1)).isoformat(), "test_mode": "false"}
    route = f"{ADMIN}/incidents"
    assert client.get(route).status_code == 401
    assert client.get(route, headers=headers("user")).status_code == 403
    response = client.get(route, headers=headers(), params={**params, "active_only": "true"})
    assert response.status_code == 200
    assert response.headers["cache-control"] == "private, no-store"
    assert "x-mock" not in response.headers
    assert [item["incident_id"] for item in response.json()["items"]] == [ids[0]]
    response = client.get(route, headers=headers(), params={**params, "page": 2, "page_size": 1})
    assert response.status_code == 200
    assert response.json()["total"] == 2 and len(response.json()["items"]) == 1
    assert client.get(route, headers=headers(), params={"from": "2000-01-01T00:00:00Z"}).status_code == 422


def test_admin_management_queries_use_admin_role_and_limited_fields(client, healing_db, monkeypatch, tmp_path):
    engine, headers, actors = healing_db
    nickname = f"qa{uuid4().hex[:8]}"
    with engine.begin() as db:
        db.execute(text("UPDATE public.profiles SET display_name = :name WHERE user_id = :id"),
                   {"id": actors["user"], "name": nickname})
    for env_name in ("ROUTE_QUOTA_FILE", "CROWD_QUOTA_FILE", "FESTIVAL_INFO_QUOTA_FILE"):
        monkeypatch.setenv(env_name, str(tmp_path / env_name))

    route = f"{ADMIN}/members"
    assert client.get(route).status_code == 401
    assert client.get(route, headers=headers("operator")).status_code == 403
    response = client.get(route, headers=headers("admin"), params={"q": nickname, "status": "active"})
    assert response.status_code == 200
    assert response.headers["cache-control"] == "private, no-store"
    assert "x-mock" not in response.headers
    member, = response.json()["items"]
    assert member["user_id"] == str(actors["user"])
    assert member["display_name"] == nickname
    assert not {"email", "password_hash"} & member.keys()

    for path in ("companions", "audit-logs", "providers"):
        response = client.get(f"{ADMIN}/{path}", headers=headers("admin"))
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "private, no-store"
