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
    from datetime import timedelta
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
    assert seen[0]["facts"]["baseline_30s"]["complete"] is True
    assert seen[0]["facts"]["baseline_30s"]["p95_ms"]==1400
    assert seen[0]["facts"]["threshold_exceeded_for_s"]==30
    assert seen[0]["facts"]["configured_concurrency_limit"] is None
    assert result["a19_body"] is None
