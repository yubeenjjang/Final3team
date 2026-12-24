import pytest
pytest.importorskip("api.services.healing", reason="A15~A19 API merge required")
from .test_healing_postgres import healing_db, make_simulation, make_incident
from api.services import healing
from agents.healing_service_adapter import prepare_a2_with_internal_service
pytestmark = pytest.mark.db

def test_actual_db_to_agent(make_incident, healing_db):
    iid, _, _ = make_incident()
    result = prepare_a2_with_internal_service(iid, service=healing,
        diagnosis_judge=lambda c: {"cause":"capacity","reason":"observed queue","evidence_refs":[c["metric_id"]]},
        recovery_judge=lambda c: {"decision":"select","action":"bounded_queue_adjust","reason":"allowed capacity adjustment","evidence_refs":c["evidence_refs"]})
    assert result["decision"] == "candidate", result
    assert result["diagnosis"]["impact"]["offered_requests"] == 60
    assert result["diagnosis"]["impact"]["valid_completed_count"] == 54
    assert result["a19_body"]["action"] == "bounded_queue_adjust"
    assert result["a19_body"]["evidence_refs"] == result["diagnosis"]["evidence_refs"]

    from uuid import uuid4
    from api.schemas.healing import RecoveryPlanInput
    actor = healing_db[2]["operator"]
    key = uuid4()
    body = RecoveryPlanInput.model_validate(result["a19_body"])
    first = healing.healing_service.submit_plan(iid, body, idempotency_key=key,
        submitted_by=actor, request_id="req_A2FIRST1")
    second = healing.healing_service.submit_plan(iid, body, idempotency_key=key,
        submitted_by=actor, request_id="req_A2RETRY1")
    assert first["execution"] == "scheduled_by_policy_gate", first
    assert first["attempt_id"] is not None
    assert first["plan_id"] == second["plan_id"]
    assert first["attempt_id"] == second["attempt_id"]
    detail = healing.incident_detail(iid)
    assert len(detail.recovery_plans) == 1
    assert len(detail.recovery_attempts) == 0
    from sqlalchemy import text
    with healing_db[0].connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM recovery_reservations WHERE incident_id=:iid"), {"iid":iid}) == 1


def test_actual_db_blocks_unsafe_plans(make_incident, healing_db):
    import pytest
    from uuid import uuid4
    from sqlalchemy import text
    from api.errors import ApiError
    from api.schemas.healing import RecoveryPlanInput
    actor=healing_db[2]["operator"]
    iid,_,_=make_incident()
    other,_,_=make_incident()
    refs=healing.build_diagnosis_input(iid)["evidence_refs"]
    wrong=healing.build_diagnosis_input(other)["evidence_refs"]
    def submit(body,key):
        return healing.healing_service.submit_plan(iid,RecoveryPlanInput.model_validate(body),
            idempotency_key=key,submitted_by=actor,request_id="req_BLOCKA21")
    base={"decision":"select","action":"bounded_queue_adjust","reasons":["capacity"],"evidence_refs":refs}
    for body in ({**base,"evidence_refs":wrong}, {**base,"evidence_refs":[]},
                 {**base,"action":"singleflight_enable"}):
        with pytest.raises(ApiError): submit(body,uuid4())
    with healing_db[0].connect() as conn:
        for table in ("recovery_plans","recovery_reservations","recovery_attempts"):
            assert conn.scalar(text("SELECT count(*) FROM "+table+" WHERE incident_id=:iid"),{"iid":iid})==0
    key=uuid4()
    accepted=submit(base,key)
    with pytest.raises(ApiError) as caught:
        submit({**base,"reasons":["different body"]},key)
    assert caught.value.code=="IDEMPOTENCY_CONFLICT"
    with healing_db[0].connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM recovery_plans WHERE incident_id=:iid"),{"iid":iid})==1
        assert conn.scalar(text("SELECT count(*) FROM recovery_reservations WHERE incident_id=:iid"),{"iid":iid})==1
        assert conn.scalar(text("SELECT count(*) FROM recovery_attempts WHERE incident_id=:iid"),{"iid":iid})==0


def test_baseline_from_real_db_reaches_diagnosis(make_simulation, healing_db):
    from .test_healing_postgres import metric, detection_window
    from datetime import datetime, timedelta
    sid,start=make_simulation()
    det=detection_window(start)
    iid=healing.record_detection(detection=det,detection_rule="p95 > 3000",simulation_id=sid,
        test_mode=True,detected_at=det.to_at,metrics=[
            metric(start-timedelta(seconds=30),"baseline",p95=1400),
            metric(start-timedelta(seconds=20),"baseline",p95=1400),
            metric(start-timedelta(seconds=10),"baseline",p95=1400),
            metric(start),metric(start+timedelta(seconds=10)),metric(start+timedelta(seconds=20))])
    seen=[]
    def judge(c):
        seen.append(c)
        return {"cause":"uncertain","evidence_refs":[c["metric_id"]]}
    result=prepare_a2_with_internal_service(iid,service=healing,diagnosis_judge=judge,
        recovery_judge=lambda c:None)
    assert len(seen) == 1
    # The model receives numeric facts; evidence metadata belongs to the
    # returned structured diagnosis, not the model input projection.
    assert not ({"complete", "from", "to", "metric_ids"} & set(seen[0]["facts"]["baseline_30s"]))
    assert seen[0]["facts"]["baseline_30s"]["p95_ms"]==1400
    assert seen[0]["facts"]["threshold_exceeded_for_s"]==30
    assert seen[0]["facts"]["configured_concurrency_limit"] is None
    baseline = result["diagnosis"]["facts"]["baseline_30s"]
    snapshot_baseline = healing.build_diagnosis_input(iid)["baseline_30s"]
    assert baseline["complete"] is snapshot_baseline["complete"] is True
    assert baseline["p95_ms"] == 1400
    for key in ("from", "to"):
        assert datetime.fromisoformat(baseline[key]) == datetime.fromisoformat(snapshot_baseline[key])
    assert datetime.fromisoformat(baseline["to"]) - datetime.fromisoformat(baseline["from"]) == timedelta(seconds=30)
    assert baseline["metric_ids"] == snapshot_baseline["metric_ids"]
    assert len(baseline["metric_ids"]) == 3
    assert set(baseline["metric_ids"]).isdisjoint(result["diagnosis"]["evidence_refs"])
    assert result["a19_body"] is None


def _prepare_worker_with_db_records(iid, engine, *, fail_recovery=False):
    from datetime import datetime
    from uuid import uuid4
    from sqlalchemy import text
    from agents.healing_worker_adapter import prepare_healing_job

    def save(record):
        if fail_recovery and record["agent_name"] == "recovery":
            raise RuntimeError("injected record storage failure")
        run_id = "ar_" + uuid4().hex[:20]
        with engine.begin() as db:
            db.execute(text("""
                INSERT INTO public.agent_runs
                    (agent_run_id, incident_id, agent_name, status, started_at, ended_at)
                VALUES (:rid, :iid, :name, :status, :started, :ended)
            """), dict(rid=run_id, iid=record["incident_id"], name=record["agent_name"],
                       status=record["status"], started=datetime.fromisoformat(record["started_at"]),
                       ended=datetime.fromisoformat(record["ended_at"])))
        return {"agent_run_id": run_id, "incident_id": record["incident_id"],
                "agent_name": record["agent_name"], "status": record["status"]}

    return prepare_healing_job(iid, service=healing, persist_run=save,
        diagnosis_judge=lambda c: {"cause": "capacity", "evidence_refs": [c["metric_id"]]},
        recovery_judge=lambda c: {"decision": "select", "action": "bounded_queue_adjust",
                                 "reason": "fixture capacity", "evidence_refs": c["evidence_refs"]})


def test_worker_saved_recovery_id_is_accepted_by_a19(make_incident, healing_db):
    from uuid import uuid4
    from sqlalchemy import text
    from api.schemas.healing import RecoveryPlanInput
    iid, _, _ = make_incident()
    engine, _, actors = healing_db
    result = _prepare_worker_with_db_records(iid, engine)
    candidate = result["submission_candidate"]
    assert candidate is not None, result
    diagnostic_id = healing.record_diagnosis(**result["diagnosis_record"])
    key = uuid4()
    body = RecoveryPlanInput.model_validate(candidate["body"])
    receipts = [healing.healing_service.submit_plan(iid, body, idempotency_key=key,
                submitted_by=actors["operator"], request_id="req_WORKERDB1",
                agent_run_id=candidate["agent_run_id"]) for _ in range(2)]
    assert receipts[0] == receipts[1]
    assert receipts[0]["decided_by"] == "recovery_agent"
    with engine.connect() as db:
        diagnostic = db.execute(text("""SELECT agent_run_id,verified_facts,hypotheses,evidence_refs
            FROM incident_diagnostics WHERE diagnostic_id=:did"""), {"did": diagnostic_id}).one()
        assert diagnostic.agent_run_id == result["diagnosis_record"]["agent_run_id"]
        assert diagnostic.hypotheses[0]["cause"] == "capacity"
        assert "cause" not in diagnostic.verified_facts
        assert diagnostic.evidence_refs == result["diagnosis_record"]["evidence_refs"]
        runs = db.execute(text("SELECT agent_name,status,ended_at FROM agent_runs WHERE incident_id=:iid"),
                          {"iid": iid}).all()
        assert {r.agent_name for r in runs} == {"diagnosis", "recovery"} and len(runs) == 2
        assert all(r.status == "ok" and r.ended_at is not None for r in runs)
        assert db.scalar(text("SELECT agent_run_id FROM recovery_plans WHERE incident_id=:iid"),
                         {"iid": iid}) == candidate["agent_run_id"]
        for table, expected in (("recovery_plans", 1), ("recovery_reservations", 1), ("recovery_attempts", 0)):
            assert db.scalar(text("SELECT count(*) FROM " + table + " WHERE incident_id=:iid"),
                             {"iid": iid}) == expected


def test_worker_failed_record_save_keeps_db_without_plan(make_incident, healing_db):
    from sqlalchemy import text
    iid, _, _ = make_incident()
    engine = healing_db[0]
    result = _prepare_worker_with_db_records(iid, engine, fail_recovery=True)
    assert result["reason"] == "agent_run_save_failed"
    assert result["a19_body"] is result["submission_candidate"] is None
    with engine.connect() as db:
        assert db.execute(text("SELECT agent_name FROM agent_runs WHERE incident_id=:iid"),
                          {"iid": iid}).scalars().all() == ["diagnosis"]
        for table in ("recovery_plans", "recovery_reservations", "recovery_attempts"):
            assert db.scalar(text("SELECT count(*) FROM " + table + " WHERE incident_id=:iid"),
                             {"iid": iid}) == 0
