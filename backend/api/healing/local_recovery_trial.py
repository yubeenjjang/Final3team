"""One bounded auto-recovery trial using an in-process route supplier."""

import asyncio
import logging
import os
from functools import partial
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from threading import Event, Lock
from time import perf_counter
from typing import Literal
from urllib.error import HTTPError
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from agents.a19_plan import build_a19_select_payload
from agents.healing_model import DEFAULT_MODEL, generate_diagnosis, generate_recovery
from agents.healing_contract import propose_from_a18
from agents.roles.diagnosis import diagnose_crowd_failure, diagnose_route_overload
from api.healing.executor import CrowdTrialProbe, FestivalProviderTrial
from agents.healing_input import normalize_diagnosis_snapshot
from api.healing.latency_trial import (
    DB_LIMIT_MS, LATENCY_SCENARIOS, LATENCY_WINDOW_S, SAMPLES, USER_LIMIT_MS,
    Action, LatencySandbox, Observation, Phase,
    choose_latency_recovery, diagnose_latency, verify_latency,
)
from api.healing.metrics import MIN_SAMPLES, percentile
from api.repositories import healing as store
from api.schemas.healing import CrowdDetectionInput, DetectionInput, RouteMetricInput
from api.services import healing
from shared.db.session import service_db_session

_THRESHOLD_MS = 3000
_WINDOW = timedelta(seconds=10)
_OFFERED = 24
_DEMO_BASELINE_REQUESTS = 10
_DEMO_BASELINE_SPACING_S = .7
_CAPACITY = 4
_FAULT_WINDOWS = 6
_ROUTE_RAMP_SECONDS = (0.65, 1.7)
_VALIDATION_WINDOWS = 3
_ROUTE_DETECTION_WINDOWS = 3
_ROUTE_VALIDATION_WINDOWS = 1
_ACTIONS = {"duplicate_work": "singleflight_enable", "capacity": "bounded_queue_adjust",
            "crowd_upstream": "valid_cache_serve"}
TrialScenario = Literal["A1", "A2", "B1", "B2", "B3", "B4", "B5", "C",
                        "DEMO_A1", "DEMO_A2", "DEMO_B1", "DEMO_B2", "DEMO_C1", "DEMO_C2",
                        "DEMO_D1", "DEMO_F1"]
_ROUTE_SCENARIOS = {"A1", "A2", "DEMO_A1", "DEMO_A2"}
_COMPOUND_SCENARIOS = {"C", "DEMO_C1", "DEMO_C2"}
_PROVIDER_SCENARIOS = {"DEMO_B1", "DEMO_B2", "DEMO_C1", "DEMO_C2"}


def _local_route_detection(
    fault: list[RouteMetricInput], completed_samples: list[list[float]],
) -> DetectionInput | None:
    recent = fault[-_ROUTE_DETECTION_WINDOWS:]
    if len(recent) < _ROUTE_DETECTION_WINDOWS or any(
        row.p95_ms is None or row.p95_ms <= _THRESHOLD_MS for row in recent
    ):
        return None
    if any(current.window_at != previous.window_at + _WINDOW for previous, current in zip(recent, recent[1:])):
        return None
    samples = [sample for window in completed_samples[-_ROUTE_DETECTION_WINDOWS:] for sample in window]
    p95 = percentile(samples, .95)
    if len(samples) < MIN_SAMPLES or p95 is None or p95 <= _THRESHOLD_MS:
        return None
    start = recent[0].window_at
    end = recent[-1].window_at + _WINDOW
    return DetectionInput(
        **{"from": start, "to": end},
        sample_count=len(samples), p95_ms=p95, threshold_exceeded_for_s=int((end - start).total_seconds()),
        sample_status="valid", upstream_status="normal",
    )


class TrialInterrupted(Exception):
    pass
_LOG = logging.getLogger(__name__)


class TrialTelemetry:
    """One-second request and completion buckets, isolated from incident detection."""

    def __init__(self, *, include_current: bool = False) -> None:
        self._lock = Lock()
        self._include_current = include_current
        self._buckets: dict[datetime, dict] = {}

    def record(self, *, offered: int = 0, elapsed_ms: float | None = None, valid: bool = False,
               provider_ms: float | None = None, provider_readings: list[dict] | None = None,
               db_ms: list[float] | None = None) -> None:
        second = datetime.now(timezone.utc).replace(microsecond=0)
        with self._lock:
            bucket = self._buckets.setdefault(second, {"offered": 0, "elapsed": [], "valid": 0, "provider": [], "readings": {}, "db": []})
            bucket["offered"] += offered
            if provider_ms is not None:
                bucket["provider"].append(provider_ms)
            if provider_readings:
                bucket["readings"].update((reading["name"], reading) for reading in provider_readings)
            if db_ms:
                bucket["db"].extend(db_ms)
            if elapsed_ms is not None:
                bucket["elapsed"].append(elapsed_ms)
                bucket["valid"] += int(valid)
            cutoff = second - timedelta(minutes=16)
            while self._buckets and next(iter(self._buckets)) < cutoff:
                del self._buckets[next(iter(self._buckets))]

    def snapshot(self) -> list[dict]:
        observed_at = datetime.now(timezone.utc)
        now = observed_at.replace(microsecond=0)
        with self._lock:
            return [
                {"at": min(at + timedelta(seconds=1), observed_at), "rps": bucket["offered"],
                 "mean": sum(elapsed) / len(elapsed) if elapsed else None,
                 "providers": list(bucket["readings"].values()) or (
                     [{"name": "격리 경로 API", "latency_ms": percentile(bucket["provider"], .95), "valid": True}]
                     if bucket["provider"] else []),
                 "dbP95": percentile(bucket["db"], .95) if bucket["db"] else None,
                 "p95": percentile(elapsed, .95) if elapsed else None,
                 "success": 100 * bucket["valid"] / len(elapsed) if elapsed else None,
                 "error": 100 * (len(elapsed) - bucket["valid"]) / len(elapsed) if elapsed else None}
                for at, bucket in sorted(self._buckets.items())
                if now - timedelta(minutes=15) <= at and (at < now or self._include_current)
                for elapsed in [bucket["elapsed"]]
            ]


async def run_normal_traffic(telemetry: TrialTelemetry, stop: asyncio.Event, paused: Callable[[], bool]) -> None:
    async def sample_until_stopped() -> None:
        festival_id = await asyncio.to_thread(_trial_festival_id)
        while not stop.is_set():
            started = asyncio.get_running_loop().time()
            if not paused():
                await _sample_requests(False, False, offered=1, telemetry=telemetry,
                                       festival_id=festival_id, min_valid=0)
            try:
                await asyncio.wait_for(stop.wait(), timeout=max(.05, 1 - (asyncio.get_running_loop().time() - started)))
            except TimeoutError:
                continue

    async with asyncio.timeout(900):
        await sample_until_stopped()


@dataclass
class LocalRecoveryTrial:
    scenario: TrialScenario = "A2"
    duration_s: int = 120
    judge_mode: Literal["rules", "model"] = "rules"
    warning_only: bool = False
    skip_warning: bool = False
    _warning_cleared: bool = False
    _recovery_hold: str | None = None
    telemetry: TrialTelemetry = field(default_factory=lambda: TrialTelemetry(include_current=True), repr=False)
    request_loop: asyncio.AbstractEventLoop | None = field(default=None, repr=False)
    trial_id: UUID = field(default_factory=uuid4)
    deadline_at: datetime | None = None
    database_query: Callable[[float], Awaitable[tuple[str, ...]]] | None = field(default=None, repr=False)
    _lock: Lock = field(default_factory=Lock, repr=False)
    _stop: Event = field(default_factory=Event, repr=False)
    _injected_at: datetime | None = None
    _expires_at: datetime | None = None
    _release: str | None = None
    _released_at: datetime | None = None
    _series: list[dict] = field(default_factory=list)
    _incident_id: str | None = None
    _early_warning: dict | None = None
    _status: str = "running"
    _observed_windows: int = 0
    _latency_events: list[dict] = field(default_factory=list)
    _latency_diagnosis: str | None = None
    _latency_strategy: str | None = None
    _latency_verified: bool = False

    @property
    def validation_windows(self) -> int:
        if self.scenario in LATENCY_SCENARIOS:
            return 2
        if self.scenario in _ROUTE_SCENARIOS or self.scenario in _COMPOUND_SCENARIOS:
            return _ROUTE_VALIDATION_WINDOWS
        return _VALIDATION_WINDOWS

    def snapshot(self) -> dict:
        with self._lock:
            warning_windows = 0 if self.skip_warning else 2
            latency_trial = self.scenario in LATENCY_SCENARIOS
            return {
                "trial_id": self.trial_id,
                "incident_id": self._incident_id,
                "early_warning": self._early_warning,
                "warning_only": self.warning_only,
                "skip_warning": self.skip_warning,
                "warning_cleared": self._warning_cleared,
                "recovery_hold": self._recovery_hold,
                "status": self._status,
                "scenario": self.scenario,
                "judge_mode": self.judge_mode,
                "injected_at": self._injected_at,
                "expires_at": self._expires_at,
                "released_at": self._released_at,
                "release_reason": self._release,
                "series": list(self._series),
                "threshold_ms": USER_LIMIT_MS if latency_trial else _THRESHOLD_MS,
                "db_threshold_ms": DB_LIMIT_MS if latency_trial else None,
                "latency_events": list(self._latency_events),
                "latency_diagnosis": self._latency_diagnosis,
                "latency_strategy": self._latency_strategy,
                "latency_verified": self._latency_verified,
                "validation_windows": self.validation_windows,
                "observed_windows": self._observed_windows,
                "required_windows": (2 if self.warning_only else 2 + warning_windows) if latency_trial
                                    else 3 if self.warning_only else _ROUTE_DETECTION_WINDOWS + warning_windows,
            }

    def pauses_normal_traffic(self) -> bool:
        with self._lock:
            return bool(
                self.scenario not in LATENCY_SCENARIOS
                and not self.scenario.startswith(("B", "DEMO_B"))
                and self._release is None
                and self._injected_at is not None
                and healing.now() >= self._injected_at
            )

    def stop(self) -> bool:
        with self._lock:
            if self._status != "running" or self._release:
                return False
            self._stop.set()
            return True

    @property
    def duplicate(self) -> bool:
        return self.scenario == "A1"

    @property
    def model_label(self) -> str:
        return (os.getenv("OPENAI_MODEL") or DEFAULT_MODEL) if self.judge_mode == "model" else "local-observation-rules"

    def _judgment(self, stage: str, context: dict) -> dict:
        local = _diagnosis_judge if stage == "diagnosis" else _recovery_judge
        model = generate_diagnosis if stage == "diagnosis" else generate_recovery
        judge = (partial(model, api_key=os.environ["OPENAI_API_KEY"], model=self.model_label)
                 if self.judge_mode == "model" else local)
        try:
            return judge(context)
        except HTTPError as error:
            _LOG.warning("Local recovery model request failed: stage=%s http_status=%s", stage, error.code)
            raise
        except Exception as error:
            _LOG.warning("Local recovery judgment failed: stage=%s error=%s", stage, type(error).__name__)
            raise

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

    def _fault_deadline(self) -> datetime | None:
        deadlines = [item for item in (self._expires_at, self.deadline_at) if item is not None]
        return min(deadlines) if deadlines else None

    def _check_active(self) -> None:
        if self._stop.is_set():
            self._finish_injection("manual")
            raise TrialInterrupted
        deadline = self._fault_deadline()
        if deadline is not None and healing.now() >= deadline:
            self._finish_injection("automatic")
            raise TrialInterrupted

    def _wait_until(self, at: datetime) -> None:
        expires = self._fault_deadline()
        deadline = min(at, expires) if expires is not None else at
        self._stop.wait(max(0, (deadline - healing.now()).total_seconds()))
        self._check_active()

    def _observe(self, row: RouteMetricInput, signal: str | None = None,
                 action_counts: dict[str, int] | None = None, *,
                 samples: list[float] | None = None, providers: list[dict] | None = None) -> None:
        with self._lock:
            self._series.append({
                "at": row.window_at, "phase": row.phase, "p95_ms": row.p95_ms,
                "mean_ms": sum(samples) / len(samples) if samples else None,
                "offered_requests": row.offered_requests,
                "window_seconds": _WINDOW.total_seconds(),
                "error_rate": (row.rejections + row.timeouts + row.errors) / row.offered_requests,
                "valid_rate": row.valid_completed_count / row.offered_requests,
                "provider_calls": row.backend_execution_count, "peak": row.inflight_max, "signal": signal,
                "action_counts": action_counts or {},
                "providers": providers if providers is not None else (
                    [{"name": "격리 경로 API", "latency_ms": row.upstream_p95_ms, "valid": True}]
                    if row.upstream_p95_ms is not None else []),
                "queue_depth_max": row.queue_depth_max,
            })
            if row.phase == "fault":
                self._observed_windows += 1

    @staticmethod
    def _query_local_db() -> None:
        with service_db_session() as db:
            db.execute(text("SET LOCAL statement_timeout = '1s'"))
            db.execute(text("SELECT 1"))

    async def _observe_local_db(self) -> None:
        while True:
            started = perf_counter()
            try:
                await asyncio.to_thread(self._query_local_db)
            except (SQLAlchemyError, TimeoutError):
                pass
            else:
                latency_ms = (perf_counter() - started) * 1000
                if latency_ms < 1000:
                    self.telemetry.record(db_ms=[latency_ms])
            await asyncio.sleep(max(0.1, 1 - (perf_counter() - started)))

    def execute(self, actor: UUID) -> None:
        db_observer = None
        if (self.request_loop is not None and self.scenario not in LATENCY_SCENARIOS
                and os.environ.get("APP_ENV") == "local" and os.environ.get("DB_HOST") == "db"
                and os.environ.get("HEALING_LAB_ENABLED") == "true" and os.environ.get("ROUTE_PROVIDER") == "mock"):
            db_observer = asyncio.run_coroutine_threadsafe(self._observe_local_db(), self.request_loop)
        try:
            self._run(actor)
        except TrialInterrupted:
            if self._incident_id:
                healing.finish_unapplied_local_trial(self._incident_id)
            with self._lock:
                self._status = "stopped" if self._release == "manual" else "expired"
        except Exception as error:
            self._finish_injection("failed")
            if self._incident_id:
                healing.finish_unapplied_local_trial(self._incident_id)
            _LOG.warning("Local recovery trial failed: %s", type(error).__name__)
            with self._lock:
                self._status = "failed"
        else:
            self._finish_injection("completed")
            with self._lock:
                self._status = "completed"
        finally:
            if db_observer is not None:
                db_observer.cancel()

    def _run_async(self, coroutine):
        # Scoped ASGI requests share the API's async DB pool. Use its owning loop.
        if self.request_loop is None:
            return asyncio.run(coroutine)
        return asyncio.run_coroutine_threadsafe(coroutine, self.request_loop).result()

    def _sample(self, **options) -> "Samples":
        return self._run_async(_sample_requests(**options))

    def _run(self, actor: UUID) -> None:
        if self.scenario in LATENCY_SCENARIOS:
            self._run_latency_demo()
            return
        if not self.skip_warning:
            self._check_active()
            if self.scenario in _PROVIDER_SCENARIOS:
                probe = FestivalProviderTrial(route_switch=self.scenario in {"DEMO_B1", "DEMO_C1"})
                observed = self._run_async(probe.observe(fault="normal"))
                self.telemetry.record(provider_readings=observed["providers"])
            self._sample(recovered=False, duplicate=self.duplicate, offered=1,
                         telemetry=self.telemetry, min_valid=0)
        first_window = _next_window(healing.now())
        measure_route_baseline = self.scenario in _ROUTE_SCENARIOS and not self.skip_warning
        start = first_window + _WINDOW if measure_route_baseline else first_window
        with self._lock:
            self._injected_at = start if self.scenario in _ROUTE_SCENARIOS or self.skip_warning else start + _WINDOW
            self._expires_at = start + timedelta(seconds=self.duration_s)
        if measure_route_baseline:
            self._wait_until(first_window)
            offered = _DEMO_BASELINE_REQUESTS if self.scenario.startswith("DEMO_") else _CAPACITY
            control = self._sample(
                recovered=False, duplicate=self.duplicate, offered=offered, telemetry=self.telemetry,
                pace_seconds=_DEMO_BASELINE_SPACING_S if offered != _CAPACITY else 0,
            )
            self._wait_until(start)
            self._observe(_metric(first_window, "baseline", control, duplicate=self.duplicate),
                          samples=control.completed)
        simulation_id = "sim_" + self.trial_id.hex[:24]
        if self.scenario in _PROVIDER_SCENARIOS:
            self._run_provider_demo(actor, start, simulation_id)
            return
        if self.scenario not in _ROUTE_SCENARIOS:
            self._run_crowd(actor, start, simulation_id)
            return
        fault_offered = 64 if self.scenario == "DEMO_A2" else _OFFERED
        ramp_delays = () if self.skip_warning else _ROUTE_RAMP_SECONDS
        route_windows = len(ramp_delays) + (1 if self.warning_only else _FAULT_WINDOWS)
        baseline: list[RouteMetricInput] = []
        ramp_loads = tuple(zip((12, 18) if self.scenario.startswith("DEMO_") else (8, 16), ramp_delays))
        with store.transaction() as db:
            db.execute(text("""
                INSERT INTO public.load_simulations
                    (simulation_id, idempotency_key, comparison_arm, scenario, concurrency,
                     offered_requests, duration_s, unique_route_keys, cache_state, code_version, started_at)
                VALUES (:id, :id, 'A1', :scenario, :concurrency,
                        :offered, :duration, :unique, 'cold', 'local-live-trial', :started)
            """), {
                "id": simulation_id, "concurrency": fault_offered, "offered": sum(offered for offered, _ in ramp_loads) + (_CAPACITY if self.warning_only else fault_offered * _FAULT_WINDOWS),
                "duration": int(_WINDOW.total_seconds()) * route_windows, "started": start,
                "scenario": "duplicate_keys" if self.duplicate else "unique_keys",
                "unique": 1 if self.duplicate else fault_offered,
            })

        ramp: list[RouteMetricInput] = []
        for offered, delay in ramp_loads:
            self._wait_until(start)
            samples = self._sample(recovered=False, duplicate=self.duplicate, offered=offered, overload_delay=delay, telemetry=self.telemetry)
            row = _metric(start, "fault", samples, duplicate=self.duplicate)
            start += _WINDOW
            self._wait_until(start)
            ramp.append(row)
            self._observe(row, samples=samples.completed)
        first_p95, latest_p95 = (row.p95_ms for row in ramp) if ramp else (None, None)
        if first_p95 is not None and latest_p95 is not None and first_p95 + 500 <= latest_p95 < _THRESHOLD_MS:
            with self._lock:
                self._early_warning = {"at": healing.now().isoformat(), "from_p95_ms": first_p95, "p95_ms": latest_p95}

        if self.warning_only:
            self._wait_until(start)
            samples = self._sample(recovered=False, duplicate=self.duplicate, offered=_CAPACITY, telemetry=self.telemetry)
            eased = _metric(start, "fault", samples, duplicate=self.duplicate)
            self._check_active()
            self._observe(eased, samples=samples.completed)
            with self._lock:
                self._warning_cleared = (
                    self._early_warning is not None and eased.p95_ms is not None
                    and latest_p95 is not None and eased.p95_ms <= latest_p95 - 500
                )
            return

        fault: list[RouteMetricInput] = []
        completed_samples: list[list[float]] = []
        detection = None
        for index in range(_FAULT_WINDOWS):
            at = start + index * _WINDOW
            self._wait_until(at)
            if index < _ROUTE_DETECTION_WINDOWS:
                control = self._sample(recovered=False, duplicate=self.duplicate, offered=_CAPACITY)
                baseline.append(_metric(at, "baseline", control, duplicate=self.duplicate))
            samples = self._sample(recovered=False, duplicate=self.duplicate, offered=fault_offered, telemetry=self.telemetry)
            fault.append(_metric(at, "fault", samples, duplicate=self.duplicate))
            completed_samples.append(samples.completed)
            end = at + _WINDOW
            self._wait_until(end)
            self._observe(fault[-1], samples=samples.completed)

            detection = _local_route_detection(fault, completed_samples)
            if detection is not None:
                break
        if detection is None:
            raise RuntimeError("Local overload was not detected")

        before_rate = sum(row.valid_completed_count for row in fault[-_ROUTE_DETECTION_WINDOWS:]) / (
            _ROUTE_DETECTION_WINDOWS * fault_offered
        )
        detected_at = healing.now()
        warning = self._early_warning
        if warning:
            lead_seconds = max(0, int((detected_at - datetime.fromisoformat(warning["at"])).total_seconds()))
            warning = {**warning, "lead_seconds": lead_seconds}
        incident_id = healing.record_detection(
            detected_at=detected_at,
            detection=detection,
            detection_rule="로컬 시험 · p95 3,000 ms 초과 30초 지속",
            metrics=[*ramp, *baseline, *fault], simulation_id=simulation_id, test_mode=True,
            metrics_baseline={"kind": "measured_low_load_control", "festival_demo": self.scenario if self.scenario == "A1" or self.scenario.startswith("DEMO_") else None, "p95_ms": max(row.p95_ms for row in baseline),
                              "valid_route_rate": sum(row.valid_completed_count for row in baseline) / (3 * _CAPACITY)},
            metrics_before={"valid_route_rate": before_rate, **({"early_warning": warning} if warning else {})},
        )
        with self._lock:
            self._incident_id = incident_id
            self._early_warning = warning

        facts = healing.build_diagnosis_input(incident_id)
        if facts is None:
            raise RuntimeError("Missing diagnostic evidence")
        diagnosis = diagnose_route_overload(normalize_diagnosis_snapshot(facts), partial(self._judgment, "diagnosis"))
        if diagnosis.get("cause") not in _ACTIONS:
            with self._lock:
                self._recovery_hold = "cause_uncertain"
            raise RuntimeError("Diagnosis did not validate")
        self._apply(
            actor, incident_id, diagnosis, ["return_route"],
            lambda attempt, enabled, action: self._validate(
                incident_id, attempt, enabled, detection.p95_ms, before_rate, action,
                offered_count=fault_offered, actor=actor, diagnosis=diagnosis,
            ),
        )

    def _latency_event(self, note: str) -> None:
        with self._lock:
            self._latency_events.append({"at": healing.now(), "note": note})

    def _run_aws_f1_worker_trial(
        self,
        *,
        acquire_f1_lock,
        release_f1_lock,
        is_f1_trial_cache_active,
        deactivate_f1_trial_cache,
        probe_isolated_member_db,
        code_version: str,
        redis_client=None,
        db_query=None,
        window_s: float = LATENCY_WINDOW_S,
        worker_wait_s: float = 30.0,
        poll_interval_s: float = 0.5,
        record_detection_fn=None,
    ) -> None:
        from redis.asyncio import from_url as redis_from_url

        owned_redis = redis_client is None
        trial_loop = asyncio.new_event_loop()

        def _run_on_loop(coro):
            self._check_active()
            return trial_loop.run_until_complete(coro)

        redis = redis_client or redis_from_url(
            os.getenv("REDIS_URL", "redis://127.0.0.1:6379/0"), decode_responses=True
        )
        lock_token: str | None = None
        incident_id: str | None = None
        expected = ("family_relaxed",)
        cached_value: tuple[str, ...] | None = None
        interval = timedelta(seconds=window_s)

        async def _observe_window(injected_delay_s: float, *, use_cache: bool = False) -> Observation:
            async def _req():
                start = perf_counter()
                if use_cache and cached_value is not None:
                    return cached_value, (perf_counter() - start) * 1000.0
                return await probe_isolated_member_db(
                    injected_delay_s=injected_delay_s, db_query=db_query
                )

            reqs, probes = await asyncio.gather(
                asyncio.gather(*(_req() for _ in range(SAMPLES))),
                asyncio.gather(*(
                    probe_isolated_member_db(injected_delay_s=injected_delay_s, db_query=db_query)
                    for _ in range(SAMPLES)
                )),
            )
            outcomes, user_ms = zip(*reqs)
            return Observation(list(user_ms), [ms for _, ms in probes], list(outcomes))

        def _sample(delay_s: float, bucket: str, *, use_cache: bool = False) -> Observation:
            self._check_active()
            start = healing.now()
            self.telemetry.record(offered=SAMPLES)
            observed = _run_on_loop(_observe_window(delay_s, use_cache=use_cache))
            self.telemetry.record(db_ms=observed.db_ms)
            for elapsed, result in zip(observed.user_ms, observed.outcomes):
                self.telemetry.record(elapsed_ms=elapsed, valid=result == expected)
            if window_s > 0:
                self._wait_until(start + interval)
            with self._lock:
                self._series.append({
                    "at": start, "phase": bucket, "p95_ms": observed.user_p95,
                    "db_p95_ms": observed.db_p95, "mean_ms": sum(observed.user_ms) / len(observed.user_ms),
                    "offered_requests": len(observed.outcomes), "window_seconds": int(window_s) or 1,
                    "valid_rate": sum(item == expected for item in observed.outcomes) / len(observed.outcomes),
                    "error_rate": 0, "provider_calls": 0, "peak": len(observed.outcomes), "providers": [],
                })
                if bucket == "fault":
                    self._observed_windows += 1
            return observed

        try:
            lock_token = _run_on_loop(acquire_f1_lock(redis, ttl_s=self.duration_s + 30))
            if not lock_token:
                raise RuntimeError("F-1 isolated trial is already running (distributed lock active).")

            # Warm up DB connection pool once so cold handshake does not skew baseline p95.
            _run_on_loop(probe_isolated_member_db(injected_delay_s=0.0, db_query=db_query))

            baseline = _sample(0.0, "baseline")
            if all(r == expected for r in baseline.outcomes):
                cached_value = baseline.outcomes[0]
            with self._lock:
                self._injected_at = healing.now()
                self._expires_at = self._injected_at + timedelta(seconds=self.duration_s)

            windows = [_sample(0.52, "fault"), _sample(0.52, "fault"), _sample(0.52, "fault")]
            cause = diagnose_latency(windows)
            if cause != "database":
                with self._lock:
                    self._recovery_hold = "cause_uncertain"
                raise RuntimeError("F-1 DB latency cause did not validate")
            self._latency_event("detected")

            if record_detection_fn is not None:
                incident_id = record_detection_fn(
                    failure_domain="internal_route",
                    injected_test=True,
                    code_version=code_version,
                    metrics_baseline={"festival_demo": self.scenario, "p95_ms": baseline.user_p95},
                    detection={
                        "user_p95_ms": windows[-1].user_p95,
                        "db_p95_ms": windows[-1].db_p95,
                        "observed_windows": len(windows),
                    },
                )
            else:
                from api.schemas.healing import DetectionInput

                sim_id = f"sim_f1{uuid4().hex[:12]}"
                detected_at = healing.now()
                window_end = detected_at.replace(second=(detected_at.second // 10) * 10, microsecond=0)
                with store.transaction() as db:
                    db.execute(
                        text("""
                            INSERT INTO public.load_simulations
                                (simulation_id, idempotency_key, comparison_arm, scenario, concurrency,
                                 offered_requests, duration_s, unique_route_keys, cache_state, code_version, started_at)
                            VALUES (:id, :id, 'A1', 'unique_keys', 10, 30, :duration, 10, 'cold', :cv, :started)
                        """),
                        {"id": sim_id, "duration": self.duration_s, "cv": code_version, "started": detected_at},
                    )
                # Build 3 real 10s RouteMetricInput rows covering the 30s observation window.
                fault_metrics = [
                    RouteMetricInput(
                        window_at=window_end - timedelta(seconds=30 - idx * 10),
                        phase="fault",
                        is_mock=True,
                        offered_requests=10,
                        accepted_count=10,
                        valid_completed_count=10,
                        rejections=0,
                        timeouts=0,
                        errors=0,
                        unique_route_keys=10,
                        backend_execution_count=10,
                        shared_request_count=0,
                        cache_hits=0,
                        p95_ms=round(win.user_p95, 1),
                        internal_p95_ms=round(win.db_p95, 1),
                    )
                    for idx, win in enumerate(windows)
                ]
                det_input = DetectionInput(
                    from_at=window_end - timedelta(seconds=30),
                    to_at=window_end,
                    sample_count=30,
                    p95_ms=round(windows[-1].user_p95, 1),
                    threshold_exceeded_for_s=30,
                    sample_status="valid",
                    upstream_status="normal",
                )
                incident_id = healing.record_detection(
                    detected_at=detected_at,
                    detection=det_input,
                    detection_rule="F-1 격리 시험 · 사용자 p95 350 ms · DB p95 250 ms 초과 30초(3윈도우) 지속",
                    metrics=fault_metrics,
                    simulation_id=sim_id,
                    test_mode=True,
                    metrics_baseline={"festival_demo": self.scenario, "p95_ms": round(baseline.user_p95, 1)},
                    metrics_before={
                        "user_p95_ms": round(windows[-1].user_p95, 1),
                        "db_p95_ms": round(windows[-1].db_p95, 1),
                        "observed_windows": len(windows),
                    },
                )
            with self._lock:
                self._incident_id = incident_id
                self._latency_diagnosis = "사용자 응답과 DB 조회 시간이 두 관측 구간에서 함께 늘었어요."
            self._latency_event("diagnosis_recorded")

            # Wait for AutoHealingWorker to claim, decide valid_cache_serve, and activate trial Redis cache.
            deadline = perf_counter() + worker_wait_s
            cache_active = False
            while perf_counter() < deadline:
                self._check_active()
                cache_active = _run_on_loop(is_f1_trial_cache_active(redis, incident_id))
                if cache_active:
                    break
                _run_on_loop(asyncio.sleep(poll_interval_s))
            if not cache_active:
                with self._lock:
                    self._recovery_hold = "worker_timeout"
                raise RuntimeError("AutoHealingWorker did not activate F-1 trial cache in time")

            with self._lock:
                self._latency_strategy = "검증된 최근 취향 캐시 적용 (valid_cache_serve)"
            self._latency_event("reserved")
            self._latency_event("applied")

            mitigated = _sample(0.52, "after_action", use_cache=True)
            if not verify_latency(mitigated, expected, verify_db=False):
                raise RuntimeError("F-1 trial cache mitigation did not restore user latency")

            # Release injected delay and deactivate trial cache, then verify direct DB path.
            _run_on_loop(deactivate_f1_trial_cache(redis, incident_id))
            normal = _sample(0.0, "after_action", use_cache=False)
            if not verify_latency(normal, expected, verify_db=True):
                raise RuntimeError("Direct DB path did not recover after F-1 trial")
            self._latency_event("validated")
        finally:
            if incident_id:
                try:
                    trial_loop.run_until_complete(deactivate_f1_trial_cache(redis, incident_id))
                except Exception:
                    pass
            if lock_token:
                try:
                    trial_loop.run_until_complete(release_f1_lock(redis, lock_token))
                except Exception:
                    pass
            if owned_redis:
                try:
                    trial_loop.run_until_complete(redis.aclose())
                except Exception:
                    pass
            trial_loop.close()

    def _run_latency_demo(self) -> None:
        from api.healing.f1_trial_runtime import (
            F1_TRIAL_CODE_VERSION,
            F1_TRIAL_SCENARIO,
            acquire_f1_lock,
            deactivate_f1_trial_cache,
            f1_trial_enabled,
            is_f1_trial_cache_active,
            probe_isolated_member_db,
            release_f1_lock,
        )

        if (
            self.scenario == F1_TRIAL_SCENARIO
            and f1_trial_enabled()
            and os.environ.get("APP_ENV", "").strip().lower() != "local"
        ):
            self._run_aws_f1_worker_trial(
                acquire_f1_lock=acquire_f1_lock,
                release_f1_lock=release_f1_lock,
                is_f1_trial_cache_active=is_f1_trial_cache_active,
                deactivate_f1_trial_cache=deactivate_f1_trial_cache,
                probe_isolated_member_db=probe_isolated_member_db,
                code_version=F1_TRIAL_CODE_VERSION,
            )
            return

        sandbox = LatencySandbox(self.scenario, self.database_query)
        provider_probe = FestivalProviderTrial(route_switch=True)
        interval = timedelta(seconds=LATENCY_WINDOW_S)

        async def observe_provider() -> list[dict]:
            observation = await provider_probe.observe(fault="normal")
            readings = [{**point, "name": "격리 기준 API"} for point in observation["providers"]]
            self.telemetry.record(provider_readings=readings)
            return readings

        async def observe_window(phase: Phase, action: Action | None) -> tuple[Observation, list[dict]]:
            observed, providers = await asyncio.gather(sandbox.observe(phase, action), observe_provider())
            return observed, providers

        def sample(phase: Phase, bucket: str, action: Action | None = None) -> Observation:
            self._check_active()
            start = healing.now()
            self.telemetry.record(offered=SAMPLES)
            observed, providers = self._run_async(observe_window(phase, action))
            self.telemetry.record(db_ms=observed.db_ms)
            for elapsed, result in zip(observed.user_ms, observed.outcomes):
                self.telemetry.record(elapsed_ms=elapsed, valid=result == sandbox.expected)
            self._wait_until(start + interval)
            with self._lock:
                self._series.append({
                    "at": start, "phase": bucket, "p95_ms": observed.user_p95,
                    "db_p95_ms": observed.db_p95, "mean_ms": sum(observed.user_ms) / len(observed.user_ms),
                    "offered_requests": len(observed.outcomes), "window_seconds": LATENCY_WINDOW_S,
                    "valid_rate": sum(item == sandbox.expected for item in observed.outcomes) / len(observed.outcomes),
                    "error_rate": 0, "provider_calls": len(providers), "peak": len(observed.outcomes), "providers": providers,
                })
                if bucket == "fault":
                    self._observed_windows += 1
            return observed

        baseline = sample("normal", "baseline")
        with self._lock:
            self._injected_at = healing.now()
            self._expires_at = self._injected_at + timedelta(seconds=self.duration_s)
        if not self.skip_warning:
            sample("warning", "fault")
            warning = sample("warning", "fault")
            if warning.user_p95 > baseline.user_p95 + 80:
                with self._lock:
                    self._early_warning = {"at": healing.now(), "from_p95_ms": baseline.user_p95,
                                           "p95_ms": warning.user_p95}
            if self.warning_only:
                normal = sample("normal", "baseline")
                with self._lock:
                    self._warning_cleared = bool(self._early_warning) and verify_latency(
                        normal, sandbox.expected, verify_db=True,
                    )
                return

        windows = [sample("fault", "fault"), sample("fault", "fault")]
        cause = diagnose_latency(windows)
        if cause is None:
            with self._lock:
                self._recovery_hold = "cause_uncertain"
            raise RuntimeError("Latency cause did not validate")
        self._latency_event("detected")
        with self._lock:
            self._latency_diagnosis = (
                "사용자 응답과 DB 조회 시간이 두 관측 구간에서 함께 늘었어요."
                if cause == "database" else "사용자 응답만 느려졌고 모의 DB 조회는 정상이에요."
            )
        self._latency_event("diagnosis_recorded")
        action = choose_latency_recovery(cause, cache_ready=sandbox.cache_ready)
        if action is None:
            with self._lock:
                self._recovery_hold = "invalid_policy"
            raise RuntimeError("No allowed recovery for the latency trial")
        with self._lock:
            self._latency_strategy = (
                "검증된 최근 취향 캐시 적용" if action == "verified_local_cache" else "격리 대체 워커 전환"
            )
        self._latency_event("reserved")
        self._latency_event("applied")
        mitigated = sample("fault", "after_action", action)
        if not verify_latency(mitigated, sandbox.expected, verify_db=cause != "database"):
            raise RuntimeError("Local mitigation did not restore the expected result")

        # Remove the injected delay and temporary strategy, then confirm the direct path.
        normal = sample("normal", "after_action")
        if not verify_latency(normal, sandbox.expected, verify_db=True):
            raise RuntimeError("Direct latency path is not healthy")
        self._latency_event("validated")
        with self._lock:
            self._latency_verified = True

    def _run_provider_demo(self, actor: UUID, start: datetime, simulation_id: str) -> None:
        switch = self.scenario in {"DEMO_B1", "DEMO_C1"}
        compound = self.scenario.startswith("DEMO_C")
        probe = FestivalProviderTrial(route_switch=switch)

        async def measure(fault, action):
            observed = await probe.observe(fault=fault, action=action)
            self.telemetry.record(provider_readings=observed["providers"])
            offered = _OFFERED if compound and fault == "stop" else _DEMO_BASELINE_REQUESTS
            routes = await _sample_requests(
                recovered=compound and action is not None, duplicate=False, offered=offered,
                overload_delay=4.2 if compound and fault == "stop" else .25,
                telemetry=self.telemetry, pace_seconds=_DEMO_BASELINE_SPACING_S if offered == _DEMO_BASELINE_REQUESTS else 0,
                blocked_requests=(offered // 4 if compound else offered) if not observed["valid"] and switch else 0,
                min_valid=0,
            )
            return observed, routes

        def window(at, phase, fault, action=None):
            self._wait_until(at)
            observed, routes = self._run_async(measure(fault, action))
            row = _metric(at, phase, routes, duplicate=False)
            self._wait_until(at + _WINDOW)
            self._observe(row, observed["signal"], samples=routes.completed, providers=observed["providers"])
            return row, observed, routes

        baseline_row = None
        if not self.skip_warning:
            baseline_row, baseline, _ = window(start, "baseline", "normal")
            start += _WINDOW
            _, warning, _ = window(start, "fault", "slow")
            if baseline["valid"] and warning["signal"]:
                with self._lock:
                    self._early_warning = {"at": healing.now().isoformat(), "signal": warning["signal"]}
            start += _WINDOW
            if self.warning_only:
                _, restored, _ = window(start, "baseline", "normal")
                with self._lock:
                    self._warning_cleared = bool(self._early_warning and restored["valid"])
                return

        with store.transaction() as db:
            db.execute(text("""
                INSERT INTO public.load_simulations
                    (simulation_id, idempotency_key, comparison_arm, scenario, concurrency,
                     offered_requests, duration_s, unique_route_keys, cache_state, code_version, started_at)
                VALUES (:id, :id, 'A1', 'mixed', :count, :offered, :duration, :count,
                        'cold', 'festival-provider-demo', :started)
            """), {"id": simulation_id, "count": _OFFERED if compound else _DEMO_BASELINE_REQUESTS,
                   "offered": (_FAULT_WINDOWS if compound else 3) * (_OFFERED if compound else _DEMO_BASELINE_REQUESTS),
                   "duration": 60 if compound else 30, "started": start})
        fault: list[RouteMetricInput] = []
        signals: list[str | None] = []
        latencies: list[float] = []
        completed_samples: list[list[float]] = []
        count = _FAULT_WINDOWS if compound else 3
        route_detection = None
        for index in range(count):
            row, observed, routes = window(start + index * _WINDOW, "fault", "stop")
            fault.append(row)
            signals.append(observed["signal"])
            latencies.append(observed["latency_ms"])
            end = row.window_at + _WINDOW
            if compound:
                completed_samples.append(routes.completed)
                route_detection = _local_route_detection(fault, completed_samples)
                if route_detection and signals[-3:].count("connect") >= 2:
                    break
        failures = Counter(signal for signal in signals[-3:] if signal)
        observation_failures = {"connect": failures["connect"]} if failures["connect"] else {}
        if sum(observation_failures.values()) < 2 or (compound and route_detection is None):
            raise RuntimeError("Festival demo fault was not detected")
        detection = CrowdDetectionInput(
            from_at=end - 3 * _WINDOW, to_at=end, sample_count=3, p95_ms=percentile(latencies[-3:], .95),
            failures=observation_failures,
            route_p95_ms=route_detection.p95_ms if route_detection else None,
            route_threshold_seconds=route_detection.threshold_exceeded_for_s if route_detection else None,
        )
        incident_id = healing.record_detection(
            detection=detection, failure_domain="route_upstream" if switch else "crowd_upstream",
            detection_rule="격리 공급원 반복 실패" + (" 및 경로 과부하" if compound else ""),
            metrics=([baseline_row] if baseline_row else []) + fault, simulation_id=simulation_id, test_mode=True,
            metrics_baseline={"festival_demo": self.scenario}, metrics_before={"early_warning": self._early_warning},
        )
        with self._lock:
            self._incident_id = incident_id
        evidence = healing.incident_detail(incident_id).detection["evidence_refs"]
        facts = {"provider_failures": dict(failures), "route_p95_ms": detection.route_p95_ms,
                 "supplier_mode": "transit" if switch else "crowd_evidence"}
        diagnosis = {"incident_id": incident_id, "decision": "diagnosed",
                     "cause": "route_upstream" if switch else "crowd_upstream",
                     "facts": facts, "evidence_refs": evidence,
                     "reason": "격리 공급원 실패가 반복됐습니다." + (" 경로 처리 과부하도 관측했습니다." if compound else "")}

        def validate(attempt, enabled, action):
            after = []
            confirmed = []
            expected = "fallback_provider_switch" if switch else "safe_degrade"
            for index in range(self.validation_windows):
                row, observed, _ = window(_next_window(enabled) + index * _WINDOW, "after_action", "stop", action)
                after.append(row)
                confirmed.append(observed["valid"] and observed["signal"] == "connect" and (
                    observed["providers"][-1]["valid"] if switch else
                    sum(source["valid"] for source in observed["providers"]) == 2 and len(observed["comparison"]) >= 2
                ))
            completed = sum(row.valid_completed_count for row in after)
            offered = sum(row.offered_requests for row in after)
            passed = action == expected and all(confirmed) and completed == offered and (
                not compound or all(row.p95_ms and row.p95_ms <= _THRESHOLD_MS and row.inflight_max <= _CAPACITY
                                    for row in after))
            at = healing.now()
            healing.record_rollback(attempt, disabled_at=at, reason="격리 시험 복구 조치 해제")
            result = "improved" if passed else "no_effect"
            healing.record_validation(attempt, validated_at=at, result=result, stop_reason=result, metrics=after,
                                      after_metrics={"valid_route_rate": completed / offered,
                                                     "supplier_validation_windows": sum(confirmed)})
            final = ("alternate_source" if switch else "degraded") if passed else "unresolved"
            healing.close_incident(incident_id, attempt_id=attempt, closed_at=at, final_mode=final,
                                   offered_requests=offered, verified_route_count=completed, ui_data_mode=final)

        self._apply(actor, incident_id, diagnosis, ["return_route"] if switch else ["crowd", "return_route"], validate)

    def _run_crowd(self, actor: UUID, start: datetime, simulation_id: str) -> None:
        compound = self.scenario == "C"
        probe = CrowdTrialProbe("B2" if compound else self.scenario, transient=self.scenario == "B2")
        self._run_async(probe.warm())

        def record_provider(observation: dict) -> None:
            self.telemetry.record(provider_readings=[{
                "name": "격리 혼잡 정보 API",
                "latency_ms": observation["latency_ms"],
                "valid": observation["valid"] and not observation["signal"],
                "signal": observation["signal"],
            }])
        if not self.skip_warning:
            probe.fault_active = False
            self._wait_until(start)
            baseline = self._run_async(probe.observe())
            record_provider(baseline)
            self._wait_until(start + _WINDOW)
            self._observe(_crowd_metric(start, "fault", baseline), samples=[baseline["latency_ms"]])
            start += _WINDOW
            probe.fault_active = True
            observation = self._run_async(probe.observe())
            record_provider(observation)
            self._wait_until(start + _WINDOW)
            self._observe(_crowd_metric(start, "fault", observation), observation["signal"],
                              samples=[observation["latency_ms"]])
            if baseline["valid"] and not baseline["signal"] and observation["signal"]:
                with self._lock:
                    self._early_warning = {"at": healing.now().isoformat(), "signal": observation["signal"]}
            start += _WINDOW
            if self.warning_only:
                probe.fault_active = False
                recovered = self._run_async(probe.observe())
                record_provider(recovered)
                self._check_active()
                self._observe(_crowd_metric(start, "fault", recovered), recovered["signal"],
                              samples=[recovered["latency_ms"]])
                with self._lock:
                    self._warning_cleared = bool(self._early_warning and recovered["valid"] and not recovered["signal"])
                return

        count = _FAULT_WINDOWS if compound else 3
        with store.transaction() as db:
            db.execute(text("""
                INSERT INTO public.load_simulations
                    (simulation_id, idempotency_key, comparison_arm, scenario, concurrency,
                     offered_requests, duration_s, unique_route_keys, cache_state, code_version, started_at)
                VALUES (:id, :id, 'A1', 'mixed', :concurrency, :offered, :duration, :unique,
                        'warm', :version, :started)
            """), {"id": simulation_id, "concurrency": _OFFERED if compound else 1,
                   "offered": count * (_OFFERED if compound else 1), "duration": count * 10,
                   "unique": _OFFERED if compound else 1, "started": start,
                   "version": "local-compound-trial" if compound else "local-crowd-trial"})

        fault: list[RouteMetricInput] = []
        signals: list[str | None] = []
        completed_samples: list[list[float]] = []
        route_detection = None
        for index in range(count):
            at = start + index * _WINDOW
            end = at + _WINDOW
            self._wait_until(at)
            if compound:
                observation, route_sample = self._run_async(_sample_compound(probe, recovered=False, telemetry=self.telemetry))
                row = _metric(at, "fault", route_sample, duplicate=False)
                completed_samples.append(route_sample.completed)
            else:
                observation = self._run_async(probe.observe())
                row = _crowd_metric(at, "fault", observation)
            record_provider(observation)
            fault.append(row)
            self._wait_until(end)
            signals.append(observation["signal"])
            self._observe(row, observation["signal"],
                          samples=route_sample.completed if compound else [observation["latency_ms"]])
            if compound:
                route_detection = _local_route_detection(fault, completed_samples)
                if route_detection and sum(signal is not None for signal in signals[-3:]) >= 2:
                    break

        failures = dict(Counter(signal for signal in signals[-3:] if signal))
        if sum(failures.values()) < 2 or (compound and route_detection is None):
            raise RuntimeError("Local provider failure was not detected")
        before_rate = sum(row.valid_completed_count for row in fault[-3:]) / sum(row.offered_requests for row in fault[-3:])
        p95 = route_detection.p95_ms if route_detection else max(row.p95_ms for row in fault)
        detection = CrowdDetectionInput(
            from_at=end - 3 * _WINDOW, to_at=end, sample_count=3, p95_ms=p95, failures=failures,
            route_p95_ms=route_detection.p95_ms if route_detection else None,
            route_threshold_seconds=route_detection.threshold_exceeded_for_s if route_detection else None,
        )
        detected_at = healing.now()
        warning = self._early_warning
        if warning:
            warning = {**warning, "lead_seconds": max(0, int((detected_at - datetime.fromisoformat(warning["at"])).total_seconds()))}
        incident_id = healing.record_detection(
            detected_at=detected_at, detection=detection, failure_domain="crowd_upstream", metrics=fault,
            detection_rule="로컬 복합 장애 관측" if compound else "혼잡 조회 실패 또는 오래된 관측 30초",
            simulation_id=simulation_id, test_mode=True, metrics_before={"valid_route_rate": before_rate, **({"early_warning": warning} if warning else {})},
            metrics_baseline={"fresh_crowd_observation": probe.baseline.data.observed_at.isoformat()},
        )
        with self._lock:
            self._incident_id = incident_id
            self._early_warning = warning
        evidence = healing.incident_detail(incident_id).detection["evidence_refs"][-1]
        diagnosis = diagnose_crowd_failure(incident_id, evidence, detection.failures, detection.sample_count,
                                           partial(self._judgment, "diagnosis"), route_p95_ms=detection.route_p95_ms)
        if diagnosis.get("decision") != "diagnosed":
            raise RuntimeError("Crowd diagnosis did not validate")
        affected = ["crowd"] + (["return_route"] if compound else [])
        self._apply(actor, incident_id, diagnosis, affected,
                    lambda attempt, enabled, action: self._validate_crowd(incident_id, attempt, enabled, action, probe))

    def _validate_crowd(self, incident_id: str, attempt_id: str, enabled: datetime, action: str,
                        probe: CrowdTrialProbe) -> None:
        start = _next_window(enabled)
        compound = action == "safe_degrade"
        if action == "circuit_breaker":
            probe.activate_circuit()
        after: list[RouteMetricInput] = []
        counts: Counter[str] = Counter()
        restored = 0
        retry_verified = 0
        validation_windows = self.validation_windows
        for index in range(validation_windows):
            at = start + index * _WINDOW
            self._wait_until(at)
            if compound:
                observed, routes = self._run_async(_sample_compound(probe, recovered=True, telemetry=self.telemetry))
                row = _metric(at, "after_action", routes, duplicate=False)
            else:
                observed = self._run_async(probe.observe(recovered=True, action=action))
                row = _crowd_metric(at, "after_action", observed)
            counts.update(observed["action_counts"])
            if observed["valid"] and not observed["fallback"] and observed["action_counts"].get("retry_calls") == 1:
                retry_verified += 1
            after.append(row)
            restored += int(observed["valid"] and observed["fallback"] and bool(observed["signal"]))
            self._wait_until(at + _WINDOW)
            self._observe(row, observed["signal"], observed["action_counts"],
                          samples=routes.completed if compound else [observed["latency_ms"]])
        at = healing.now()
        offered = sum(row.offered_requests for row in after)
        verified = sum(row.valid_completed_count for row in after)
        passed = restored == validation_windows and verified == offered
        if action == "bounded_retry":
            passed = retry_verified == validation_windows and counts["retry_calls"] == offered and verified == offered
        if action == "circuit_breaker":
            provider_calls = sum(row.backend_execution_count for row in after)
            passed = (passed and counts["blocked_calls"] > 0 and counts["half_open_failures"] > 0
                      and counts["half_open_probes"] == provider_calls
                      and counts["blocked_calls"] + provider_calls == offered)
        if compound:
            passed = passed and all(row.inflight_max <= _CAPACITY and row.p95_ms <= _THRESHOLD_MS for row in after)
        if not passed:
            healing.record_rollback(attempt_id, disabled_at=at, reason="시험 재검증 기준 미달")
        verdict = "improved" if passed else "no_effect"
        healing.record_validation(attempt_id, validated_at=at, result=verdict, stop_reason=verdict,
                                  after_metrics={"p95_ms": max(row.p95_ms or 0 for row in after),
                                                 "valid_route_rate": verified / offered,
                                                 "crowd_fallback_verified": restored,
                                                 "retry_verified": retry_verified,
                                                 "action_counts": dict(counts)}, metrics=after)
        if passed:
            healing.record_rollback(attempt_id, disabled_at=at, reason="시험 종료로 격리 복구 조치 해제")
        success_mode = {"safe_degrade": "degraded", "bounded_retry": "normal_recovered"}.get(action, "valid_cache")
        final = success_mode if passed else "unresolved"
        healing.close_incident(incident_id, attempt_id=attempt_id, closed_at=at, final_mode=final,
                               offered_requests=offered, verified_route_count=verified,
                               ui_data_mode=final if passed else "unavailable")

    def _apply(self, actor: UUID, incident_id: str, diagnosis: dict, features: list[str],
               validate: Callable[[str, datetime, str], None]) -> None:
        self._check_active()
        diagnosis_run = _record_agent(incident_id, "diagnosis", self.model_label)
        diagnostic_id = healing.record_diagnosis(
            incident_id, verified_facts=diagnosis["facts"], hypotheses=[diagnosis["reason"]],
            unknowns=[], evidence_refs=diagnosis["evidence_refs"], affected_features=features,
            agent_run_id=diagnosis_run,
        )
        diagnosis["evidence_refs"] = [*diagnosis["evidence_refs"], diagnostic_id]
        policy = healing.healing_service.allowed_actions(incident_id).model_dump(mode="json")
        proposal = propose_from_a18(diagnosis, policy, partial(self._judgment, "recovery"), independent_singleflight_toggle=True)
        if proposal.get("decision") != "select":
            known_reasons = {
                "invalid_handoff", "cause_uncertain", "invalid_policy", "budget_exhausted",
                "judge_unavailable", "invalid_judgment", "model_deferred",
                "invalid_or_forbidden_action", "singleflight_prerequisite_missing",
            }
            reason = proposal.get("reason")
            hold = reason if isinstance(reason, str) and reason in known_reasons else "model_deferred"
            with self._lock:
                self._recovery_hold = hold
            _LOG.warning("Local recovery proposal deferred: reason=%s", hold)
            raise RuntimeError("Policy did not allow local recovery")
        self._check_active()
        recovery_run = _record_agent(incident_id, "recovery", self.model_label)
        fresh_policy = healing.healing_service.allowed_actions(incident_id).model_dump(mode="json")
        body = build_a19_select_payload(diagnosis, fresh_policy, proposal, independent_singleflight_toggle=True)
        reservation = healing.submit_agent_plan(
            incident_id, body, agent_run_id=recovery_run, submitted_by=actor,
            idempotency_key=uuid4(), request_id=f"req_local_{uuid4().hex}",
        )
        attempt_id = reservation["attempt_id"]
        if not attempt_id:
            _LOG.warning("Local recovery plan did not create a reservation")
            raise RuntimeError("Recovery reservation unavailable")
        if healing.healing_service.claim_reservation(attempt_id) is None:
            _LOG.warning("Local recovery reservation could not be claimed")
            raise RuntimeError("Recovery reservation unavailable")
        enabled = healing.now()
        healing.record_application(attempt_id, enabled_at=enabled)
        try:
            validate(attempt_id, enabled, proposal["action"])
        except TrialInterrupted:
            at = healing.now()
            healing.record_rollback(attempt_id, disabled_at=at, reason="장애 주입 해제로 복구 조치를 원복했습니다.")
            healing.record_validation(attempt_id, validated_at=at, result="no_effect",
                                      stop_reason="time_limit" if self._release == "automatic" else "no_effect",
                                      after_metrics={})
            healing.close_incident(incident_id, attempt_id=attempt_id, closed_at=at, final_mode="unresolved",
                                   offered_requests=0, verified_route_count=0, ui_data_mode="unavailable")
            raise
        except Exception:
            healing.record_rollback(attempt_id, disabled_at=healing.now(), reason="시험 오류로 모의 조치를 해제했습니다.")
            raise

    def _validate(self, incident_id: str, attempt_id: str, enabled: datetime,
                  before_p95: float | None, before_rate: float, action: str, *,
                  offered_count: int = _OFFERED, actor: UUID | None = None, diagnosis: dict | None = None) -> None:
        start = _next_window(enabled)
        after: list[RouteMetricInput] = []
        for index in range(_ROUTE_VALIDATION_WINDOWS):
            at = start + index * _WINDOW
            self._wait_until(at)
            sample = self._sample(recovered=True, duplicate=action == "singleflight_enable", offered=offered_count,
                             telemetry=self.telemetry, queue_limit=24 if action == "safe_degrade" else None)
            after.append(_metric(at, "after_action", sample, duplicate=self.duplicate))
            self._wait_until(at + _WINDOW)
            self._observe(after[-1], samples=sample.completed)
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
        limited = (action == "safe_degrade" and p95 is not None and p95 <= _THRESHOLD_MS
                   and 0 < verified < offered and all(row.queue_depth_max <= 24 for row in after))
        improved = improved or limited
        if not improved:
            healing.record_rollback(attempt_id, disabled_at=at, reason="로컬 재검증 기준 미달")
        result = "improved" if improved else "no_effect"
        healing.record_validation(
            attempt_id, validated_at=at, result=result, stop_reason=result,
            after_metrics={"p95_ms": p95, "valid_route_rate": verified / offered,
                           "duration_s": int(_ROUTE_VALIDATION_WINDOWS * _WINDOW.total_seconds())},
            metrics=after,
        )
        if improved:
            healing.record_rollback(attempt_id, disabled_at=at, reason="로컬 시험 종료로 모의 조치를 해제했습니다.")
        if (self.scenario == "DEMO_A2" and not improved and action == "bounded_queue_adjust"
                and actor is not None and diagnosis is not None):
            followup = {**diagnosis, "reason": "같은 유입량에서 첫 조치 후에도 p95 또는 유효 응답 기준을 충족하지 못했습니다."}
            self._apply(actor, incident_id, followup, ["return_route"],
                        lambda attempt, enabled, next_action: self._validate(
                            incident_id, attempt, enabled, before_p95, before_rate, next_action,
                            offered_count=offered_count,
                        ))
            return
        healing.close_incident(
            incident_id, attempt_id=attempt_id, closed_at=at,
            final_mode="degraded" if limited else "normal_recovered" if improved else "unresolved",
            offered_requests=offered, verified_route_count=verified,
            ui_data_mode="degraded" if limited else "normal" if improved else "unavailable",
        )


def _record_agent(incident_id: str, name: str, model: str) -> str:
    at = healing.now().isoformat()
    return healing.record_agent_run({
        "incident_id": incident_id, "agent_name": name, "status": "ok",
        "started_at": at, "ended_at": at, "model": model,
    })["agent_run_id"]


def _diagnosis_judge(context: dict) -> dict:
    facts = context["facts"]
    if facts.get("crowd_failures"):
        reason = "혼잡 정보 조회 실패 또는 오래된 응답을 관측했습니다."
        if facts.get("route_p95_ms"):
            reason += " 같은 시점에 귀가 경로 응답 지연도 관측했습니다."
        return {"cause": "crowd_upstream", "reason": reason, "evidence_refs": [context["metric_id"]]}
    duplicate = (facts.get("duplicate_ratio") or 0) >= .5
    capacity = facts.get("upstream_status") == "normal" and (facts.get("p95_ms") or 0) > _THRESHOLD_MS
    return {
        "cause": "duplicate_work" if duplicate else "capacity" if capacity else "uncertain",
        "reason": "동일 경로 요청 비율이 높습니다." if duplicate else "공급원 응답은 정상이고 내부 처리 지연이 늘었습니다.",
        "evidence_refs": [context["metric_id"]],
    }


def _recovery_judge(context: dict) -> dict:
    action = _ACTIONS.get(context["cause"])
    if context["cause"] in {"crowd_upstream", "route_upstream"} or action not in context["allowed"]:
        action = next(iter(context["allowed"]), None)
    selected = action in context["allowed"]
    reason = {
        "singleflight_enable": "같은 키를 조회하는 요청을 공급원 호출 한 건으로 합칩니다.",
        "bounded_queue_adjust": "모의 공급원 동시 처리를 4건으로 제한합니다.",
        "valid_cache_serve": "혼잡 공급원 오류가 지속되는 동안 시각이 검증된 관측을 제공합니다.",
        "bounded_retry": "관측된 서버 오류에 한해 실패한 혼잡 요청을 한 번 더 시도합니다.",
        "circuit_breaker": "반복된 호출 제한으로 잠시 호출을 차단하고, 차단 시간이 지나면 한 건만 탐색합니다.",
        "safe_degrade": "허용 범위 안에서 요청 처리를 유지하고 부족한 정보 또는 대기 요청을 제한합니다.",
        "fallback_provider_switch": "검증된 격리 대중교통 공급원으로 전환합니다.",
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
    offered: int
    queue_peak: int
    upstream: list[float] = field(default_factory=list)


def _trial_festival_id() -> str:
    from api.mocks.store import public_mock_festivals
    from api.routers.festivals.catalog import uses_festival_db

    if not uses_festival_db():
        festival = next((row for row in public_mock_festivals() if row.lat is not None and row.lng is not None), None)
        if festival is None:
            raise RuntimeError("Local trial requires a public festival with a venue")
        return festival.festival_id
    with store.transaction(read_only=True) as db:
        festival_id = db.scalar(text("""
            SELECT festival_id FROM public.festivals
            WHERE review_status = 'approved' AND latitude IS NOT NULL AND longitude IS NOT NULL
            ORDER BY festival_id LIMIT 1
        """))
    if festival_id is None:
        raise RuntimeError("Local trial requires an approved festival with a venue")
    return festival_id


async def _sample_requests(recovered: bool, duplicate: bool, offered: int = _OFFERED,
                           overload_delay: float = 4.2, *, telemetry: TrialTelemetry | None = None,
                           festival_id: str | None = None, min_valid: int = 4,
                           queue_limit: int | None = None, blocked_requests: int = 0,
                           pace_seconds: float = 0) -> Samples:
    import httpx2
    from api.errors import ApiError
    from api.main import app
    from api.routers.routes.routes import return_trial_provider
    from api.services import mock_routes

    festival_id = festival_id or await asyncio.to_thread(_trial_festival_id)
    active = peak = calls = waiting = queue_peak = 0
    slots = asyncio.Semaphore(_CAPACITY)
    shared = {}
    upstream = []
    request_ids = [f"local-trial-{uuid4().hex}" for _ in range(offered)]

    async def provider(load):
        nonlocal active, peak, calls
        calls += 1
        ordinal = calls
        active += 1
        peak = max(peak, active)
        overloaded = active > _CAPACITY
        try:
            started = perf_counter()
            await asyncio.sleep(overload_delay if overloaded else 0.25)
            if not overloaded:
                delay_ms = (perf_counter() - started) * 1000
                upstream.append(delay_ms)
                if telemetry:
                    telemetry.record(provider_ms=delay_ms)
            if overloaded and overload_delay >= 4.2 and ordinal > offered - 2:
                raise ApiError(503, "ROUTE_OVERLOADED", "격리 시험 공급원의 처리 한도를 넘었습니다.")
            return await load()
        finally:
            active -= 1

    blocked_keys = {f"시험 목적지 {index + 1}" for index in range(blocked_requests)}

    async def scoped_provider(route, load):
        nonlocal waiting, queue_peak
        if route.destination.query in blocked_keys:
            raise ApiError(503, "ROUTE_OVERLOADED", "격리 시험 공급원이 응답하지 않습니다.")
        if recovered and duplicate:
            key = route.destination.query
            if key not in shared:
                shared[key] = asyncio.create_task(provider(load))
            return await asyncio.shield(shared[key])
        if recovered:
            if queue_limit is not None and slots.locked() and waiting >= queue_limit:
                raise ApiError(503, "ROUTE_OVERLOADED", "격리 시험 경로 대기열이 가득 찼습니다.")
            waiting += 1
            queue_peak = max(queue_peak, waiting) if slots.locked() else queue_peak
            async with slots:
                waiting -= 1
                return await provider(load)
        return await provider(load)

    async def request(client: httpx2.AsyncClient, index: int) -> float | None:
        if pace_seconds and index:
            await asyncio.sleep(index * pace_seconds)
        began = perf_counter()
        if telemetry:
            telemetry.record(offered=1)
        result = await client.post("/api/v1/routes/return", json={
            "request_id": request_ids[index], "festival_id": festival_id,
            "destination": {"type": "place", "query": "시험 목적지" if duplicate else f"시험 목적지 {index + 1}"},
        })
        valid = result.status_code == 200 and result.json().get("route_status") == "ready"
        elapsed = round((perf_counter() - began) * 1000, 1)
        if telemetry:
            telemetry.record(elapsed_ms=elapsed, valid=valid)
        return elapsed if valid else None

    token = return_trial_provider.set(scoped_provider)
    try:
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url="http://testserver",
                                      trust_env=False) as client:
            timings = await asyncio.gather(*(request(client, index) for index in range(offered)))
    finally:
        return_trial_provider.reset(token)
        with mock_routes.route_lock:
            for request_id in request_ids:
                route_id = mock_routes.route_request_keys.pop(("return", request_id), None)
                if route_id:
                    mock_routes.route_requests.pop(route_id, None)
    samples = [value for value in timings if value is not None]
    if len(samples) < min_valid:
        raise RuntimeError("Local route endpoint returned too few valid samples")
    return Samples(samples, peak, calls, offered, queue_peak, upstream)


def _sample(*, recovered: bool, duplicate: bool, offered: int = _OFFERED, overload_delay: float = 4.2,
            telemetry: TrialTelemetry | None = None, queue_limit: int | None = None) -> Samples:
    return asyncio.run(_sample_requests(recovered, duplicate, offered, overload_delay,
                                        telemetry=telemetry, queue_limit=queue_limit))


def _metric(at: datetime, phase, samples: Samples, *, duplicate: bool) -> RouteMetricInput:
    p95 = percentile(samples.completed, .95)
    return RouteMetricInput(
        phase=phase, window_at=at, offered_requests=samples.offered, accepted_count=samples.offered,
        valid_completed_count=len(samples.completed), rejections=samples.offered-len(samples.completed), timeouts=0,
        errors=0, unique_route_keys=1 if duplicate else samples.offered, backend_execution_count=samples.calls,
        shared_request_count=samples.offered-samples.calls if duplicate else 0, cache_hits=0,
        duplicate_ratio=1-1/samples.offered if duplicate else 0, queue_depth_max=samples.queue_peak,
        inflight_max=samples.peak, p50_ms=percentile(samples.completed, .5), p95_ms=p95,
        upstream_p95_ms=percentile(samples.upstream, .95), is_mock=True,
    )

async def _sample_compound(probe: CrowdTrialProbe, *, recovered: bool,
                           telemetry: TrialTelemetry) -> tuple[dict, Samples]:
    observation, route = await asyncio.gather(
        probe.observe(recovered=recovered), _sample_requests(recovered, False, telemetry=telemetry),
    )
    return observation, route


def _crowd_metric(at: datetime, phase, observation: dict) -> RouteMetricInput:
    return RouteMetricInput(
        phase=phase, window_at=at, offered_requests=1, accepted_count=1,
        valid_completed_count=int(observation["valid"]), rejections=int(observation["signal"] == "rate_limited"),
        timeouts=int(observation["signal"] == "timeout"), errors=int(observation["signal"] in {"connect", "server_error", "unavailable"}),
        unique_route_keys=1, backend_execution_count=observation["calls"], shared_request_count=0,
        cache_hits=int(observation["fallback"]), inflight_max=1, p95_ms=observation["latency_ms"], is_mock=True,
    )
