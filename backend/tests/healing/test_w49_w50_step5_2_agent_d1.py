"""STEP 5-2 [D1] 300초 정상 복귀/360초 최대 활성/420초 안전 TTL + [D2] 실제 모델 경로 모의 HTTP + 장애 주입 시험."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import io
import json
from typing import Any
from uuid import uuid4

import pytest
from redis.asyncio import Redis

from api.errors import ApiError
from api.healing.policy import DEFAULT_MAX_MINUTES, W48RecoveryPolicy
from api.healing.r2_runtime import get_active_r2_toggle
from api.jobs.healing_worker import (
    AutoHealingWorker,
    W48HealingServiceFacade,
    resolve_worker_judges,
)
from api.services import healing
from tests.healing.test_w49_w50_step2_execution import (
    _window_metric,
    ephemeral_postgres_urls,
    ephemeral_redis_url,
    isolated_healing_db,
)
from tests.healing.test_w49_w50_step3_worker import _create_live_overload_incident
from tests.healing.test_w49_w50_step4_continuous import _incident_counts


class _MockHTTPResponse:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._buf = io.BytesIO(json.dumps(payload, ensure_ascii=False).encode("utf-8"))

    def read(self) -> bytes:
        return self._buf.read()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def _openai_structured_response(obj: dict[str, Any]) -> _MockHTTPResponse:
    return _MockHTTPResponse(
        {
            "status": "completed",
            "output": [
                {
                    "type": "message",
                    "content": [{"type": "output_text", "text": json.dumps(obj, ensure_ascii=False)}],
                }
            ],
        }
    )


def test_step5_2_d2_prod_blocks_mock_and_llm_requires_api_key():
    """[D2] 운영(APP_ENV=prod)에서 mock 기동 차단 및 llm 모드 API 키 누락 차단(Fail-closed)."""
    with pytest.raises(RuntimeError, match="mock"):
        resolve_worker_judges(app_env="prod", judge_mode="mock")
    with pytest.raises(RuntimeError, match="OPENAI_API_KEY"):
        resolve_worker_judges(app_env="prod", judge_mode="llm", api_key="", model="test-model")
    with pytest.raises(ValueError):
        resolve_worker_judges(app_env="local", judge_mode="invalid")


def test_step5_2_d1_and_d2_mock_http_llm_path_and_360s_alignment_normal_recovery(
    isolated_healing_db,
    ephemeral_redis_url: str,
):
    """[D1+D2] 모의 HTTP로 `generate_diagnosis`/`generate_recovery` 연결 → 360초/420초 TTL → 창 중간 시작 300초 정상 복귀."""
    assert DEFAULT_MAX_MINUTES == 6
    engine, _ = isolated_healing_db
    incident_id, _ = _create_live_overload_incident(minutes_ago=180)
    http_calls: list[str] = []

    def mock_urlopen(req, timeout=8):
        body = json.loads(req.data.decode("utf-8"))
        schema_name = body["text"]["format"]["name"]
        http_calls.append(schema_name)
        user_ctx = json.loads(body["input"][1]["content"])
        if schema_name == "route_incident_diagnosis":
            return _openai_structured_response(
                {
                    "cause": "capacity",
                    "reason": "내부 귀갓길 처리 지연",
                    "evidence_refs": [user_ctx["metric_id"]],
                }
            )
        return _openai_structured_response(
            {
                "decision": "select",
                "action": "bounded_queue_adjust",
                "reason": "W48 R2 허용 조건 충족",
                "stop_condition": "max_minutes=6 또는 악화 시 즉시 원복",
                "evidence_refs": user_ctx["evidence_refs"],
            }
        )

    diag_judge, rec_judge = resolve_worker_judges(
        app_env="prod",
        judge_mode="llm",
        api_key="sk-test-mock-only",
        model="gpt-5-mini",
        urlopen=mock_urlopen,
    )
    active_key = f"policy:route:active:step52:{uuid4().hex[:8]}"
    prefix = f"r2:step52:{uuid4().hex[:8]}:"

    async def _run():
        async with Redis.from_url(ephemeral_redis_url, decode_responses=True) as redis:
            # 창 중간(:25.796)에 조치 활성화 시뮬레이션
            mid_window = datetime.now(timezone.utc).replace(second=25, microsecond=796649)
            clock_now = [mid_window]
            worker = AutoHealingWorker(
                worker_id="step52-llm-worker",
                redis=redis,
                diagnosis_judge=diag_judge,
                recovery_judge=rec_judge,
                service=W48HealingServiceFacade(policy=W48RecoveryPolicy()),
                active_key=active_key,
                key_prefix=prefix,
                clock=lambda: clock_now[0],
            )
            inc = await worker.process_one_incident()
            assert inc.status == "submitted" and inc.incident_id == incident_id
            assert http_calls == ["route_incident_diagnosis", "route_incident_recovery"]

            execs = await worker.process_pending_reservations()
            applied = [e for e in execs if e.status == "applied"]
            assert len(applied) == 1
            ttl = await redis.ttl(active_key)
            assert 410 <= ttl <= 420  # max_minutes(360s) + 60s safety TTL

            # 첫 정렬 창(:30)부터 30개 정상 창(300초) 완료 시각 = enabled_at + 304.2s (< 360s 만료!)
            enabled_at = applied[0].enabled_at
            assert enabled_at is not None
            window_start = enabled_at.replace(second=(enabled_at.second // 10) * 10, microsecond=0) + timedelta(seconds=10)
            healthy = [
                _window_metric(
                    window_start + timedelta(seconds=10 * i),
                    phase="after_action",
                    is_mock=False,
                    p95_ms=850.0,
                    offered=20,
                    valid=19,
                    rejections=0,
                    timeouts=0,
                )
                for i in range(30)
            ]
            eval_at = window_start + timedelta(seconds=300)
            clock_now[0] = eval_at
            vals = await worker.validate_active_attempts(
                after_action_metrics=healthy,
                evaluated_at=eval_at,
                auto_close=True,
            )
            assert len(vals) == 1
            assert vals[0].status == "improved"
            assert vals[0].final_mode == "normal_recovered"
            assert await get_active_r2_toggle(redis, now=eval_at, active_key=active_key) is None

    asyncio.run(_run())


def test_step5_2_d2_uncertain_or_malformed_llm_submits_zero_and_db_lookup_failure_fails_closed(
    isolated_healing_db,
    ephemeral_redis_url: str,
):
    """[D2] 모델 `uncertain`/형식 오류 시 제출 0건(B1 미실행), DB 조회 실패 시 Fail-closed(`failed_released`)."""
    engine, _ = isolated_healing_db

    # 1) 모델 uncertain 반환 → 자동 제출 0건
    iid_uncertain, _ = _create_live_overload_incident(minutes_ago=170)

    def uncertain_urlopen(req, timeout=8):
        body = json.loads(req.data.decode("utf-8"))
        user_ctx = json.loads(body["input"][1]["content"])
        return _openai_structured_response(
            {
                "cause": "uncertain",
                "reason": "근거 부족",
                "evidence_refs": [user_ctx["metric_id"]],
            }
        )

    d_unc, r_unc = resolve_worker_judges(
        app_env="prod",
        judge_mode="llm",
        api_key="sk-test-mock-only",
        model="gpt-5-mini",
        urlopen=uncertain_urlopen,
    )

    # 2) DB 조회 실패(_find_db_existing_plan 503) → 모델 호출 0회, 제출 0건
    iid_dbfail, _ = _create_live_overload_incident(minutes_ago=160)

    async def _run():
        async with Redis.from_url(ephemeral_redis_url, decode_responses=True) as redis:
            w_unc = AutoHealingWorker(
                worker_id="step52-uncertain",
                redis=redis,
                diagnosis_judge=d_unc,
                recovery_judge=r_unc,
            )
            r_u = await w_unc.process_one_incident()
            assert r_u.status == "no_candidate" and r_u.incident_id == iid_uncertain
            cnt_u = _incident_counts(engine, iid_uncertain)
            assert cnt_u["recovery_plans"] == 0 and cnt_u["recovery_reservations"] == 0

            model_called = [False]

            def never_called(ctx):
                model_called[0] = True
                return {}

            w_fail = AutoHealingWorker(
                worker_id="step52-dbfail",
                redis=redis,
                diagnosis_judge=never_called,
                recovery_judge=never_called,
            )

            def broken_lookup(iid: str):
                raise ApiError(503, "HEALING_STORE_UNAVAILABLE", "injected DB lookup outage")

            w_fail._find_db_existing_plan = broken_lookup  # type: ignore[method-assign]
            r_f = await w_fail.process_one_incident()
            assert r_f.status == "failed_released" and r_f.incident_id == iid_dbfail
            assert model_called[0] is False
            cnt_f = _incident_counts(engine, iid_dbfail)
            assert cnt_f["recovery_plans"] == 0 and cnt_f["recovery_reservations"] == 0

    asyncio.run(_run())
