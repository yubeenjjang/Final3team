"""One bounded auto-recovery trial using an in-process route supplier."""

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from threading import Event, Lock
from time import perf_counter
from typing import Literal
from uuid import UUID, uuid4

from sqlalchemy import text

from agents.a19_plan import build_a19_select_payload
from agents.healing_contract import propose_from_a18
from agents.roles.diagnosis import diagnose_route_overload
from agents.healing_input import normalize_diagnosis_snapshot
from api.healing.metrics import detect, percentile
from api.repositories import healing as store
from api.schemas.healing import RouteMetricInput
from api.services import healing

_THRESHOLD_MS = 3000
_WINDOW = timedelta(seconds=10)
_OFFERED = 24
_CAPACITY = 4
_FAULT_WINDOWS = 6
_VALIDATION_WINDOWS = 3
_ACTIONS = {"duplicate_work": "singleflight_enable", "capacity": "bounded_queue_adjust"}


class TrialInterrupted(Exception):
    pass
_LOG = logging.getLogger(__name__)


@dataclass
class LocalRecoveryTrial:
    scenario: Literal["A1", "A2"] = "A2"
    duration_s: int = 120
    trial_id: UUID = field(default_factory=uuid4)
    _lock: Lock = field(default_factory=Lock, repr=False)
    _stop: Event = field(default_factory=Event, repr=False)
    _expires_at: datetime | None = None
    _release: str | None = None
    _released_at: datetime | None = None
    _series: list[dict] = field(default_factory=list)
    _incident_id: str | None = None
    _status: str = "running"
    _observed_windows: int = 0

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "trial_id": self.trial_id,
                "incident_id": self._incident_id,
                "status": self._status,
                "scenario": self.scenario,
                "expires_at": self._expires_at,
                "released_at": self._released_at,
                "release_reason": self._release,
                "series": list(self._series),
                "threshold_ms": _THRESHOLD_MS,
                "validation_windows": _VALIDATION_WINDOWS,
                "observed_windows": self._observed_windows,
                "required_windows": _FAULT_WINDOWS,
            }

    def stop(self) -> bool:
        with self._lock:
            if self._status != "running" or self._release:
                return False
            self._stop.set()
            return True

    @property
    def duplicate(self) -> bool:
        return self.scenario == "A1"

    def _finish_injection(self, reason: str) -> None:
        with self._lock:
            if self._release:
                return
            self._release = reason
            self._released_at = healing.now()
            at = self._released_at
            incident_id = self._incident_id
        if incident_id:
            healing.record_local_injection_release(incident_id, at=at, reason=reason)

    def _check_active(self) -> None:
        if self._stop.is_set():
            self._finish_injection("manual")
            raise TrialInterrupted
        if self._expires_at and healing.now() >= self._expires_at:
            self._finish_injection("automatic")
            raise TrialInterrupted

    def _wait_until(self, at: datetime) -> None:
        deadline = min(at, self._expires_at) if self._expires_at else at
        self._stop.wait(max(0, (deadline - healing.now()).total_seconds()))
        self._check_active()

    def _observe(self, row: RouteMetricInput) -> None:
        with self._lock:
            self._series.append({
                "at": row.window_at, "phase": row.phase, "p95_ms": row.p95_ms,
                "valid_rate": row.valid_completed_count / row.offered_requests,
                "provider_calls": row.backend_execution_count, "peak": row.inflight_max,
            })
            if row.phase == "fault":
                self._observed_windows += 1

    def execute(self, actor: UUID) -> None:
        try:
            self._run(actor)
        except TrialInterrupted:
            with self._lock:
                self._status = "stopped" if self._release == "manual" else "expired"
        except Exception as error:
            self._finish_injection("failed")
            _LOG.warning("Local recovery trial failed: %s", type(error).__name__)
            with self._lock:
                self._status = "failed"
        else:
            self._finish_injection("completed")
            with self._lock:
                self._status = "completed"

    def _run(self, actor: UUID) -> None:
        start = _next_window(healing.now())
        simulation_id = "sim_" + self.trial_id.hex[:24]
        with self._lock:
            self._expires_at = start + timedelta(seconds=self.duration_s)
        baseline_samples = _sample(recovered=True, duplicate=self.duplicate)
        with store.transaction() as db:
            db.execute(text("""
                INSERT INTO public.load_simulations
                    (simulation_id, idempotency_key, comparison_arm, scenario, concurrency,
                     offered_requests, duration_s, unique_route_keys, cache_state, code_version, started_at)
                VALUES (:id, :id, 'A1', :scenario, :concurrency,
                        :offered, :duration, :unique, 'cold', 'local-live-trial', :started)
            """), {
                "id": simulation_id, "concurrency": _OFFERED, "offered": _OFFERED * _FAULT_WINDOWS,
                "duration": int(_WINDOW.total_seconds()) * _FAULT_WINDOWS, "started": start,
                "scenario": "duplicate_keys" if self.duplicate else "unique_keys",
                "unique": 1 if self.duplicate else _OFFERED,
            })

        windows: list[dict] = []
        fault: list[RouteMetricInput] = []
        detector_state: dict = {}
        incident = None
        for index in range(_FAULT_WINDOWS):
            at = start + index * _WINDOW
            self._wait_until(at)
            samples = _sample(recovered=False, duplicate=self.duplicate)
            fault.append(_metric(at, "fault", samples, duplicate=self.duplicate))
            windows.append({"samples": samples.completed})
            end = at + _WINDOW
            self._wait_until(end)
            self._observe(fault[-1])
            if len(windows) < 3:
                continue
            detector_state, incident = detect(windows[-3:], int(end.timestamp()), _THRESHOLD_MS, detector_state)
            if incident is not None:
                break
        if incident is None:
            raise RuntimeError("Local overload was not detected")

        # Use a matched, healthy control sample for the isolated trial baseline.
        baseline = [
            _metric(incident.from_at - offset * _WINDOW, "baseline", baseline_samples, duplicate=self.duplicate)
            for offset in (3, 2, 1)
        ]
        before_rate = sum(row.valid_completed_count for row in fault[-3:]) / (3 * _OFFERED)
        incident_id = healing.record_detection(
            detection=incident.model_copy(update={"upstream_status": "normal"}),
            detection_rule="로컬 시험 · p95 3,000 ms 초과 30초 지속",
            metrics=[*baseline, *fault], simulation_id=simulation_id, test_mode=True,
            metrics_baseline={"p95_ms": baseline[0].p95_ms, "valid_route_rate": 1.0},
            metrics_before={"valid_route_rate": before_rate},
        )
        with self._lock:
            self._incident_id = incident_id

        facts = healing.build_diagnosis_input(incident_id)
        if facts is None:
            raise RuntimeError("Missing diagnostic evidence")
        diagnosis = diagnose_route_overload(normalize_diagnosis_snapshot(facts), _diagnosis_judge)
        if diagnosis.get("cause") not in _ACTIONS:
            raise RuntimeError("Diagnosis did not validate")
        self._check_active()
        diagnosis_run = _record_agent(incident_id, "diagnosis")
        diagnostic_id = healing.record_diagnosis(
            incident_id, verified_facts=diagnosis["facts"], hypotheses=[diagnosis["reason"]],
            unknowns=[], evidence_refs=diagnosis["evidence_refs"], affected_features=["return_route"],
            agent_run_id=diagnosis_run,
        )
        diagnosis["evidence_refs"] = [*diagnosis["evidence_refs"], diagnostic_id]
        policy = healing.healing_service.allowed_actions(incident_id).model_dump(mode="json")
        proposal = propose_from_a18(diagnosis, policy, _recovery_judge, independent_singleflight_toggle=True)
        if proposal.get("decision") != "select":
            raise RuntimeError("Policy did not allow local recovery")
        self._check_active()
        recovery_run = _record_agent(incident_id, "recovery")
        fresh_policy = healing.healing_service.allowed_actions(incident_id).model_dump(mode="json")
        body = build_a19_select_payload(diagnosis, fresh_policy, proposal, independent_singleflight_toggle=True)
        reservation = healing.submit_agent_plan(
            incident_id, body, agent_run_id=recovery_run, submitted_by=actor,
            idempotency_key=self.trial_id, request_id=f"req_local_{self.trial_id.hex}",
        )
        attempt_id = reservation["attempt_id"]
        if not attempt_id or healing.healing_service.claim_reservation(attempt_id) is None:
            raise RuntimeError("Recovery reservation unavailable")
        enabled = healing.now()
        healing.record_application(attempt_id, enabled_at=enabled)
        try:
            self._validate(incident_id, attempt_id, enabled, incident.p95_ms, before_rate, proposal["action"])
        except TrialInterrupted:
            at = healing.now()
            healing.record_rollback(attempt_id, disabled_at=at, reason="장애 주입 해제로 복구 조치를 원복했습니다.")
            healing.record_validation(attempt_id, validated_at=at, result="no_effect",
                                      stop_reason="time_limit", after_metrics={})
            healing.close_incident(incident_id, attempt_id=attempt_id, closed_at=at, final_mode="unresolved",
                                   offered_requests=0, verified_route_count=0, ui_data_mode="unavailable")
            raise
        except Exception:
            healing.record_rollback(attempt_id, disabled_at=healing.now(), reason="시험 오류로 모의 조치를 해제했습니다.")
            raise

    def _validate(self, incident_id: str, attempt_id: str, enabled: datetime,
                  before_p95: float | None, before_rate: float, action: str) -> None:
        start = _next_window(enabled)
        after: list[RouteMetricInput] = []
        for index in range(_VALIDATION_WINDOWS):
            at = start + index * _WINDOW
            self._wait_until(at)
            sample = _sample(recovered=True, duplicate=action == "singleflight_enable")
            after.append(_metric(at, "after_action", sample, duplicate=self.duplicate))
            self._wait_until(at + _WINDOW)
            self._observe(after[-1])
        at = healing.now()
        offered = sum(row.offered_requests for row in after)
        verified = sum(row.valid_completed_count for row in after)
        p95 = max((row.p95_ms for row in after if row.p95_ms is not None), default=None)
        improved = (
            before_p95 is not None and p95 is not None and p95 < before_p95
            and p95 <= _THRESHOLD_MS and verified == offered and verified / offered >= before_rate
            and (all(row.backend_execution_count == 1 for row in after) if self.duplicate
                 else all(row.inflight_max <= _CAPACITY for row in after))
        )
        if not improved:
            healing.record_rollback(attempt_id, disabled_at=at, reason="로컬 재검증 기준 미달")
        result = "improved" if improved else "no_effect"
        healing.record_validation(
            attempt_id, validated_at=at, result=result, stop_reason=result,
            after_metrics={"p95_ms": p95, "valid_route_rate": verified / offered,
                           "duration_s": int(_VALIDATION_WINDOWS * _WINDOW.total_seconds())},
            metrics=after,
        )
        if improved:
            healing.record_rollback(attempt_id, disabled_at=at, reason="로컬 시험 종료로 모의 조치를 해제했습니다.")
        healing.close_incident(
            incident_id, attempt_id=attempt_id, closed_at=at,
            final_mode="normal_recovered" if improved else "unresolved",
            offered_requests=offered, verified_route_count=verified,
            ui_data_mode="normal" if improved else "unavailable",
        )


def _record_agent(incident_id: str, name: str) -> str:
    at = healing.now().isoformat()
    return healing.record_agent_run({
        "incident_id": incident_id, "agent_name": name, "status": "ok",
        "started_at": at, "ended_at": at, "model": "local-mock-judge",
    })["agent_run_id"]


def _diagnosis_judge(context: dict) -> dict:
    facts = context["facts"]
    duplicate = (facts.get("duplicate_ratio") or 0) >= .5
    capacity = facts.get("upstream_status") == "normal" and (facts.get("internal_p95_ms") or 0) > _THRESHOLD_MS
    return {
        "cause": "duplicate_work" if duplicate else "capacity" if capacity else "uncertain",
        "reason": "동일 경로 요청 비율이 높습니다." if duplicate else "공급원 응답은 정상이고 내부 처리 지연이 늘었습니다.",
        "evidence_refs": [context["metric_id"]],
    }


def _recovery_judge(context: dict) -> dict:
    action = _ACTIONS.get(context["cause"])
    selected = action in context["allowed"]
    reason = {
        "singleflight_enable": "같은 키를 조회하는 요청을 공급원 호출 한 건으로 합칩니다.",
        "bounded_queue_adjust": "모의 공급원 동시 처리를 4건으로 제한합니다.",
    }
    return {
        "decision": "select" if selected else "defer", "action": action if selected else None,
        "reason": reason[action] if selected else "허용된 조치가 없습니다.",
        "evidence_refs": context["evidence_refs"],
    }


def _next_window(at: datetime) -> datetime:
    return datetime.fromtimestamp((int(at.timestamp()) // 10 + 1) * 10, timezone.utc)


@dataclass(frozen=True)
class Samples:
    completed: list[float]
    peak: int
    calls: int


async def _sample_requests(recovered: bool, duplicate: bool) -> Samples:
    # Latency is reported on the same scaled clock as the injected local supplier.
    scale = 10
    active = peak = calls = 0
    slots = asyncio.Semaphore(_CAPACITY)
    shared = None

    async def provider(index: int) -> bool:
        nonlocal active, peak, calls
        calls += 1
        active += 1
        peak = max(peak, active)
        overloaded = active > _CAPACITY
        try:
            await asyncio.sleep((4.2 if overloaded else 0.35) / scale)
            return not overloaded or index < _OFFERED - 2
        finally:
            active -= 1

    async def request(index: int) -> float | None:
        nonlocal shared
        began = perf_counter()
        if recovered and duplicate:
            if shared is None:
                shared = asyncio.create_task(provider(index))
            valid = await asyncio.shield(shared)
        elif recovered:
            async with slots:
                valid = await provider(index)
        else:
            valid = await provider(index)
        return round((perf_counter() - began) * 1000 * scale, 1) if valid else None

    timings = await asyncio.gather(*(request(index) for index in range(_OFFERED)))
    return Samples([value for value in timings if value is not None], peak, calls)


def _sample(*, recovered: bool, duplicate: bool) -> Samples:
    return asyncio.run(_sample_requests(recovered, duplicate))


def _metric(at: datetime, phase, samples: Samples, *, duplicate: bool) -> RouteMetricInput:
    p95 = percentile(samples.completed, .95)
    return RouteMetricInput(
        phase=phase, window_at=at, offered_requests=_OFFERED, accepted_count=_OFFERED,
        valid_completed_count=len(samples.completed), rejections=0, timeouts=_OFFERED-len(samples.completed),
        errors=0, unique_route_keys=1 if duplicate else _OFFERED, backend_execution_count=samples.calls,
        shared_request_count=_OFFERED-samples.calls, cache_hits=0, duplicate_ratio=1-1/_OFFERED if duplicate else 0,
        queue_depth_max=max(0, samples.calls - samples.peak) if phase != "fault" else 0,
        inflight_max=samples.peak, p50_ms=percentile(samples.completed, .5), p95_ms=p95,
        internal_p95_ms=max(0, p95-200) if p95 is not None else None, upstream_p95_ms=200, is_mock=True,
    )
