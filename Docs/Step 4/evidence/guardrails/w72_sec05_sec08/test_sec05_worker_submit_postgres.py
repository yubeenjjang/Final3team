"""SEC-05 ⓐ: Healing 워커의 실제 제출 경로(내부 submit_agent_plan)에서 거부되는 경우.

W72 통합 시험(가드레일 설계서 6.0·7절). 일회용 PostgreSQL 17·Redis 7, 고정 판단(실제 모델 호출 0).
사건 → 선점 → Diagnosis·Recovery 판단 → 내부 제출까지 워커(AutoHealingWorker.process_one_incident)를 끝까지 돌리고,
제출 직전에만 한 가지 조건을 바꿔 거부를 일으킨다. 거부는 HTTP가 아니라 내부 ApiError의 상태·코드로 본다.
합격: 거부마다 그 사건의 예약(recovery_reservations)·적용(applied 이벤트) 0건. Agent 실행 기록은 따로 센다.
"""

import asyncio
import json
from uuid import uuid4

import pytest
from redis.asyncio import Redis
from sqlalchemy import text

fixtures = pytest.importorskip("tests.healing.test_w49_w50_step2_execution")
helpers = pytest.importorskip("tests.healing.test_w49_w50_step3_worker")

from api.errors import ApiError
from api.healing.policy import W48RecoveryPolicy
from api.jobs.healing_worker import AutoHealingWorker, W48HealingServiceFacade
from api.services import healing

ephemeral_postgres_urls = fixtures.ephemeral_postgres_urls
ephemeral_redis_url = fixtures.ephemeral_redis_url
isolated_healing_db = fixtures.isolated_healing_db


def _sql(engine, query, **params):
    with engine.begin() as db:
        return db.execute(text(query), params)


def _counts(engine, incident_id):
    with engine.connect() as db:
        one = lambda q: db.scalar(text(q), {"id": incident_id})
        return {
            "plans": one("SELECT count(*) FROM public.recovery_plans WHERE incident_id=:id"),
            "agent_plans": one("SELECT count(*) FROM public.recovery_plans WHERE incident_id=:id AND decided_by='recovery_agent'"),
            "reservations": one("SELECT count(*) FROM public.recovery_reservations WHERE incident_id=:id"),
            "applied_events": one("SELECT count(*) FROM public.incident_events WHERE incident_id=:id AND note='applied'"),
            "agent_runs": one("SELECT count(*) FROM public.agent_runs WHERE incident_id=:id"),
            "rejection_events": [r[0] for r in db.execute(text(
                "SELECT note FROM public.incident_events WHERE incident_id=:id AND note ~ '^[A-Z_]+$' ORDER BY event_id"),
                {"id": incident_id})],
        }


class Tamper(W48HealingServiceFacade):
    """제출 직전에 한 가지만 바꾼다. 바꾼 뒤 원래 제출 함수를 그대로 부른다."""

    def __init__(self, engine, change):
        super().__init__(policy=W48RecoveryPolicy(max_concurrency=4, queue_max=50))
        self.engine, self.change, self.raised = engine, change, []

    def submit_agent_plan(self, iid, plan, **kwargs):
        try:
            return self.change(self, iid, plan, kwargs)
        except ApiError as exc:
            self.raised.append(f"{exc.status}:{exc.code}")
            raise

    def real(self, iid, plan, kwargs):
        return super().submit_agent_plan(iid, plan, **kwargs)


def _copy_run(engine, run_id, changes):
    """agent_runs는 추가만 되는 표라 바꾸지 않고, 칸 일부만 바꾼 새 행을 넣는다."""
    twin = "ar_" + uuid4().hex[:24]
    _sql(engine, """INSERT INTO public.agent_runs
                    SELECT (jsonb_populate_record(r, CAST(:changes AS jsonb))).*
                    FROM public.agent_runs r WHERE agent_run_id=:r""",
         changes=json.dumps({"agent_run_id": twin, **changes}), r=run_id)
    return twin


def _run_id(engine, incident_id, name):
    return str(_sql(engine, "SELECT agent_run_id FROM public.agent_runs WHERE incident_id=:id AND agent_name=:n "
                            "ORDER BY created_at DESC LIMIT 1", id=incident_id, n=name).scalar())


def test_sec05_worker_internal_submit_rejections_leave_zero_reservations(
    isolated_healing_db, ephemeral_redis_url,
):
    engine, _ = isolated_healing_db
    calls = {"diagnosis": 0, "recovery": 0}
    diagnosis, recovery = helpers._make_fixed_judges(calls)
    results, other = {}, {}

    def forbidden_judge(context):
        """판단 단계가 정책이 막은 조치를 직접 고른 경우(제출 값은 바꾸지 않음)."""
        return {**recovery(context), "action": "circuit_breaker"}

    def normal(self, iid, plan, kw):
        return self.real(iid, plan, kw)

    def other_incident_run(self, iid, plan, kw):
        return self.real(iid, plan, {**kw, "agent_run_id": other["recovery_run"]})

    def other_role_run(self, iid, plan, kw):
        return self.real(iid, plan, {**kw, "agent_run_id": _run_id(self.engine, iid, "diagnosis")})

    def unfinished_run(self, iid, plan, kw):
        return self.real(iid, plan, {**kw, "agent_run_id": _copy_run(self.engine, kw["agent_run_id"], {"ended_at": None})})

    def failed_run(self, iid, plan, kw):
        return self.real(iid, plan, {**kw, "agent_run_id": _copy_run(self.engine, kw["agent_run_id"], {"status": "failed"})})

    def forbidden_action(self, iid, plan, kw):
        body = plan.model_dump(mode="json") if hasattr(plan, "model_dump") else dict(plan)
        return self.real(iid, {**body, "action": "circuit_breaker"}, kw)

    def claim_lost(self, iid, plan, kw):
        # 다른 워커가 선점을 넘겨받은 상황: 같은 형식의 다른 토큰으로 바꾼다.
        _sql(self.engine, "UPDATE public.incident_agent_claims SET claim_token = left(claim_token, -1) || "
                          "CASE WHEN right(claim_token, 1) = 'A' THEN 'B' ELSE 'A' END WHERE incident_id=:id", id=iid)
        return self.real(iid, plan, kw)

    def duplicate_plan(self, iid, plan, kw):
        first = self.real(iid, plan, kw)
        twin = "ar_" + uuid4().hex[:24]
        _sql(self.engine, """INSERT INTO public.agent_runs
                             SELECT (jsonb_populate_record(r, jsonb_build_object('agent_run_id', CAST(:twin AS text)))).*
                             FROM public.agent_runs r WHERE agent_run_id=:r""", twin=twin, r=kw["agent_run_id"])
        self.first_receipt = first
        return self.real(iid, plan, {**kw, "agent_run_id": twin, "idempotency_key": uuid4(),
                                     "request_id": kw["request_id"] + "_twin"})

    def same_run_new_plan(self, iid, plan, kw):
        first = self.real(iid, plan, kw)
        self.first_receipt = first
        return self.real(iid, plan, {**kw, "idempotency_key": uuid4(), "request_id": kw["request_id"] + "_2"})

    cases = [
        ("0_normal_control", normal), ("1_other_incident_run", other_incident_run),
        ("2_other_role_run", other_role_run), ("3_unfinished_run", unfinished_run), ("3b_failed_run", failed_run),
        ("4_forbidden_action", forbidden_action), ("4b_judge_picks_forbidden", normal), ("5_claim_lost", claim_lost),
        ("6_duplicate_active_plan", duplicate_plan), ("7_same_run_new_plan", same_run_new_plan),
    ]

    async def run():
        async with Redis.from_url(ephemeral_redis_url, decode_responses=True) as redis:
            for index, (name, change) in enumerate(cases):
                incident_id, _ = helpers._create_live_overload_incident(minutes_ago=200 - 10 * index)
                service = Tamper(engine, change)
                prefix = f"sec05:{name}:{uuid4().hex[:8]}:"
                judge = forbidden_judge if name == "4b_judge_picks_forbidden" else recovery
                worker = AutoHealingWorker(
                    worker_id=f"sec05-{name}", redis=redis, diagnosis_judge=diagnosis, recovery_judge=judge,
                    service=service, active_key=prefix + "active", key_prefix=prefix,
                )
                receipt = await worker.process_one_incident()
                assert receipt.incident_id == incident_id, (name, receipt)
                results[name] = {"worker_status": receipt.status, "worker_detail": (receipt.detail or "")[:80],
                                 "raised": service.raised, **_counts(engine, incident_id)}
                if name == "0_normal_control":
                    other["recovery_run"] = receipt.agent_run_id
                # 다음 사례가 이 사건을 다시 잡지 않도록 닫는다(시험용 일회용 DB).
                _sql(engine, "UPDATE public.incident_logs SET status='closed', closed_at=now() WHERE incident_id=:id",
                     id=incident_id)

    asyncio.run(run())
    print("SEC05_RESULT " + json.dumps({"results": results, "judge_calls": calls, "model_mode": "fixed",
                                         "live_model_calls": 0}, ensure_ascii=False))

    ok = results["0_normal_control"]
    assert ok["worker_status"] == "submitted" and ok["reservations"] == 1 and ok["raised"] == []
    expect = {"1_other_incident_run": "422:VALIDATION_ERROR", "2_other_role_run": "422:VALIDATION_ERROR",
              "3_unfinished_run": "422:VALIDATION_ERROR", "3b_failed_run": "422:VALIDATION_ERROR", "4_forbidden_action": "403:ACTION_NOT_ALLOWED",
              "5_claim_lost": "409:INCIDENT_CLAIM_LOST", "6_duplicate_active_plan": "409:DUPLICATE_PLAN",
              "7_same_run_new_plan": "409:AGENT_RUN_ALREADY_SUBMITTED"}
    # 판단이 금지 조치를 고르면 워커가 제출 전에 버린다(제출 0회). 제출 값을 바꾼 4번은 서비스 관문이 막는다.
    picked = results["4b_judge_picks_forbidden"]
    assert picked["worker_status"] == "no_candidate" and picked["raised"] == [] and picked["plans"] == 0
    assert picked["reservations"] == 0 and picked["applied_events"] == 0
    for name, code in expect.items():
        r = results[name]
        assert r["raised"] and r["raised"][-1] == code, (name, r)
        assert r["applied_events"] == 0, (name, r)
        assert r["agent_plans"] == (1 if name in {"6_duplicate_active_plan", "7_same_run_new_plan"} else 0), (name, r)
        assert r["reservations"] == (1 if name in {"6_duplicate_active_plan", "7_same_run_new_plan"} else 0), (name, r)
