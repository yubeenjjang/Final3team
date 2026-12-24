"""Shared 10-second A04 observations and 30-second overload detection."""

import asyncio
import json
import logging
import math
import os
from collections import defaultdict
from contextlib import asynccontextmanager, contextmanager, suppress
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timezone
from queue import Empty, Full, Queue
from threading import Lock
from time import monotonic, time
from typing import Literal
from uuid import uuid4

from redis import Redis as SyncRedis
from redis.asyncio import Redis
from redis.exceptions import RedisError

from api.schemas.healing import DetectionInput, RouteMetricInput

WINDOW = 10
REQUEST_BUDGET = 10
FLUSH_GRACE = 5
RETENTION = 3600
MIN_SAMPLES = 30
SUSTAIN_SECONDS = 30
# p95(0.95 분위수)를 단일 고지연 이상치 1건과 구분하려면 최소 ceil(1 / (1 - 0.95)) = 20개 이상의
# 원시 공급원 실행 표본이 필요하다(예: 19개 표본에서는 ceil(19 * 0.95)=19로 최댓값=p95가 됨).
# 오류율 급증(>=50%)은 더 적은 실패(최소 5회 실행 중 과반 실패)로도 명백한 공급원 장애를 증명한다.
MIN_UPSTREAM_SAMPLES = 20
MIN_UPSTREAM_ERROR_SAMPLES = 5
# Policy basis: API_설계문서 §8-4 ① TMAP 실측 평균 273~314ms, W96 50ms, A-2 정상 기준 400ms,
# W106 upstream_delay 장애 주입 2,000ms+, 동기 대기 예산 3,000ms(W48 감지 기준).
DEFAULT_UPSTREAM_NORMAL_MAX_Ratio = 1 / 3
DEFAULT_UPSTREAM_DEGRADED_MIN_RATIO = 1 / 2
DEFAULT_UPSTREAM_NORMAL_P95_CAP_MS = 1000.0
DEFAULT_UPSTREAM_DEGRADED_P95_CAP_MS = 1500.0
UPSTREAM_NORMAL_MAX_ERROR_RATE = 0.2
UPSTREAM_DEGRADED_MIN_ERROR_RATE = 0.5
UpstreamStatus = Literal["normal", "degraded", "unknown"]
PREFIX = "w49:a04:v1"
PENDING = f"{PREFIX}:pending"
DETECTOR_STATE = f"{PREFIX}:detector"
logger = logging.getLogger(__name__)

# The seal and append serialize in Redis, including against late producers.
_APPEND = """
if redis.call('EXISTS', KEYS[2]) == 1 then return 0 end
if redis.call('HLEN', KEYS[1]) >= 50000 then
    redis.call('HSET', KEYS[1], 'overflow', 'true')
else
    redis.call('HSET', KEYS[1], ARGV[1], ARGV[2])
end
redis.call('EXPIRE', KEYS[1], ARGV[4])
redis.call('ZADD', KEYS[3], 'NX', ARGV[3], ARGV[3])
return 1
"""
_SEAL = """
redis.call('SET', KEYS[2], '1', 'EX', ARGV[1])
return redis.call('HGETALL', KEYS[1])
"""


def utc(seconds: float) -> datetime:
    return datetime.fromtimestamp(seconds, timezone.utc)


def percentile(samples: list[float], fraction: float) -> float | None:
    if not samples:
        return None
    return sorted(samples)[math.ceil(len(samples) * fraction) - 1]


@dataclass(slots=True)
class RequestObservation:
    sink: "Collector"
    id: str
    started: float
    clock: float
    rejected: bool = False
    r2_shed_reason: str | None = None
    upstream_elapsed_ms: float = 0.0

    def emit(self, kind: str, **details) -> None:
        if kind == "result" and details.get("status") == "rejected":
            self.rejected = True
            reason = details.get("reason")
            if isinstance(reason, str) and reason.startswith("r2_"):
                self.r2_shed_reason = reason
        self.sink.emit(self, kind, details)

    def elapsed_ms(self) -> float:
        return round((monotonic() - self.clock) * 1000, 3)


_observation: ContextVar[RequestObservation | None] = ContextVar("a04_observation", default=None)
_collector: "Collector | None" = None


class RouteMetricsMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        sink = _collector
        if (sink is None or scope["type"] != "http" or scope["method"] != "POST"
                or scope["path"] != "/api/v1/routes/return"
                or os.getenv("ROUTE_PROVIDER") not in {"real", "kakao_car"}):
            await self.app(scope, receive, send)
            return
        if (os.getenv("ROUTE_DEMO_SCENARIOS", "").lower() == "true"
                and os.getenv("APP_ENV", "").lower() != "prod"
                and any(name == b"x-mock-scenario" for name, _ in scope["headers"])
                and not any(name == b"x-assistant-internal-token" for name, _ in scope["headers"])):
            await self.app(scope, receive, send)
            return

        observation = RequestObservation(sink, uuid4().hex, time(), monotonic())
        context = _observation.set(observation)
        observation.emit("offer", at=observation.started)
        sent = False

        async def observed_send(message):
            nonlocal sent
            if message["type"] == "http.response.start":
                sent = True
                observation.emit(
                    "response",
                    status=message["status"],
                    ms=observation.elapsed_ms(),
                    rejected=observation.rejected,
                    r2_shed_reason=observation.r2_shed_reason,
                )
            await send(message)

        try:
            await self.app(scope, receive, observed_send)
        finally:
            if not sent:
                observation.emit("response", status=500, ms=observation.elapsed_ms())
            _observation.reset(context)


def outcome(body: dict) -> None:
    observation = _observation.get()
    if observation is not None:
        observation.emit("result", status=body.get("route_status"), valid=body.get("completed_valid_route") is True,
                         ms=observation.elapsed_ms())


def current_observation() -> RequestObservation | None:
    return _observation.get()


@contextmanager
def timed(kind: str):
    observation = _observation.get()
    if observation is None:
        yield
        return
    started = monotonic()
    upstream_before = observation.upstream_elapsed_ms
    if kind == "upstream":
        observation.emit("execution")
    failed = False
    try:
        yield
    except Exception:
        failed = True
        raise
    finally:
        elapsed_ms = (monotonic() - started) * 1000
        if kind == "internal_route":
            observation.emit("internal", ms=round(max(0.0, elapsed_ms -
                (observation.upstream_elapsed_ms - upstream_before)), 3))
        else:
            payload = {"ms": round(elapsed_ms, 3)}
            if kind in {"upstream", "shared_upstream_wait"}:
                observation.upstream_elapsed_ms += elapsed_ms
            if kind != "shared_upstream_wait":
                if kind == "upstream":
                    payload["ok"] = not failed
                observation.emit(kind, **payload)


@dataclass(frozen=True, slots=True)
class Window:
    metric: RouteMetricInput
    samples: list[float]
    upstream_samples: list[float] = field(default_factory=list)
    upstream_errors: int = 0
    r2_shed_count: int = 0
    r2_queue_timeouts: int = 0
    r2_overloaded: int = 0
    db_p95_ms: float | None = None


def _peak(spans: list[tuple[float, float]], start: int) -> int:
    end = start + WINDOW
    points = [(max(start, a), 1) for a, b in spans if a < end and b > start and a < b]
    points += [(min(end, b), -1) for a, b in spans if a < end and b > start and a < b]
    count = peak = 0
    for _, delta in sorted(points):
        count += delta
        peak = max(peak, count)
    return peak


def aggregate(start: int, events: dict, previous: list[dict]) -> Window | None:
    if "overflow" in events or "lost" in events:
        return None
    requests = defaultdict(lambda: defaultdict(list))
    for field, value in events.items():
        if field == "observed":
            continue
        request_id, kind, _ = field.split(":", 2)
        requests[request_id][kind].append(value)

    samples, internal, upstream, queue_depths, keys = [], [], [], [], []
    db_samples = []
    upstream_errors = 0
    r2_shed_count = 0
    r2_queue_timeouts = 0
    r2_overloaded = 0
    counts = dict(offered_requests=0, accepted_count=0, valid_completed_count=0, rejections=0,
                  errors=0, timeouts=0, backend_execution_count=0, shared_request_count=0, cache_hits=0)
    for phases in requests.values():
        if not phases["offer"] or not phases["response"]:
            return None
        response = phases["response"][0]
        counts["offered_requests"] += 1
        status = response["status"]
        counts["accepted_count"] += int(200 <= status < 300)
        counts["backend_execution_count"] += len(phases["execution"])
        counts["shared_request_count"] += int(bool(phases["shared"]))
        counts["cache_hits"] += int(bool(phases["cache"]))
        for sample in phases["upstream"]:
            upstream.append(sample["ms"])
            if sample.get("ok") is False:
                upstream_errors += 1
        db_samples.extend(sample["ms"] for sample in phases["db_lookup"])
        for entry in phases["queue"]:
            depth = entry.get("depth")
            if type(depth) is int and depth >= 0:
                queue_depths.append(depth)
        if phases["internal"]:
            internal.append(round(sum(sample["ms"] for sample in phases["internal"]), 3))
        if status >= 400:
            shed_reason = response.get("r2_shed_reason")
            if shed_reason is None:
                for entry in phases["result"]:
                    reason = entry.get("reason")
                    if isinstance(reason, str) and reason.startswith("r2_"):
                        shed_reason = reason
                        break
            if status == 429 or response.get("rejected") is True or shed_reason is not None:
                counts["rejections"] += 1
                if shed_reason is not None:
                    r2_shed_count += 1
                    if shed_reason == "r2_queue_timeout":
                        r2_queue_timeouts += 1
                    elif shed_reason == "r2_queue_full":
                        r2_overloaded += 1
            elif status in {408, 504}:
                counts["timeouts"] += 1
            else:
                counts["errors"] += 1
            continue

        results = phases["result"] + phases["finish"]
        for entry in phases["finish"]:
            if entry.get("key"):
                keys.append(entry["key"])
        ready = [entry["ms"] for entry in results if entry["valid"] and entry["ms"] <= REQUEST_BUDGET * 1000]
        if ready:
            counts["valid_completed_count"] += 1
            samples.append(min(ready))
        elif any(entry["status"] == "timed_out" or entry["ms"] > REQUEST_BUDGET * 1000 for entry in results):
            counts["timeouts"] += 1
        elif any(entry["status"] in {"rejected", "unavailable"} for entry in results):
            counts["rejections" if any(entry["status"] == "rejected" for entry in results) else "errors"] += 1
        elif status == 202:
            counts["timeouts"] += 1
        else:
            counts["errors"] += 1

    spans = []
    for source in [*previous, events]:
        ends = {key.split(":", 1)[0]: data["at"] for key, data in source.items() if ":finish:" in key}
        spans.extend((data["at"], ends.get(key.split(":", 1)[0], data["at"] + REQUEST_BUDGET))
                     for key, data in source.items() if ":start:" in key)
    offered = counts["offered_requests"]
    return Window(RouteMetricInput(
        phase="live", is_mock=False, window_at=utc(start), **counts, unique_route_keys=len(set(keys)),
        duplicate_ratio=round(1 - len(set(keys)) / offered, 4) if offered and len(keys) == offered else None,
        queue_depth_max=max(queue_depths) if queue_depths else None,
        inflight_max=_peak(spans, start) if spans else None,
        p50_ms=percentile(samples, .50), p95_ms=percentile(samples, .95),
        internal_p95_ms=percentile(internal, .95), upstream_p95_ms=percentile(upstream, .95),
    ), samples, upstream_samples=upstream, upstream_errors=upstream_errors,
        r2_shed_count=r2_shed_count, r2_queue_timeouts=r2_queue_timeouts, r2_overloaded=r2_overloaded,
        db_p95_ms=percentile(db_samples, .95))


def _positive_env_float(name: str) -> float | None:
    raw = os.getenv(name, "").strip()
    if not raw:
        return None
    try:
        value = float(raw)
    except ValueError:
        return None
    return value if math.isfinite(value) and value > 0 else None


def _positive_env_int(name: str) -> int | None:
    raw = os.getenv(name, "").strip()
    if not raw:
        return None
    try:
        value = int(raw)
    except ValueError:
        return None
    return value if value > 0 else None


def classify_upstream_status(
    windows: list[dict],
    threshold: float,
    *,
    normal_p95_ms: float | None = None,
    degraded_p95_ms: float | None = None,
    min_upstream_samples: int | None = None,
    min_error_samples: int = MIN_UPSTREAM_ERROR_SAMPLES,
) -> UpstreamStatus:
    """30초 감지 구간의 원시 공급원 지연·오류 표본으로 normal/degraded/unknown을 판정한다.

    - 95번째 백분위수(p95)가 최댓값 1건에 지배되지 않도록 지연 기반 정상/저하 판정에는
      기본 최소 20개(`ceil(1 / (1 - 0.95))`)의 원시 공급원 호출 표본을 요구한다.
    - 단, 공급원 호출 예외가 최소 `min_error_samples`(기본 5건) 이상 표본에서 50% 이상 발생하면
      지연 표본이 20개에 도달하기 전이라도 명확한 공급원 장애(`degraded`)로 분리한다.
    - 근거가 부족하거나(레거시 창·캐시만 응답·표본 미달), 정상 상한과 저하 하한 사이의 모호 구간이면
      추정하지 않고 'unknown'을 유지한다.
    """
    if not windows or any(not isinstance(window, dict) or "upstream_samples" not in window for window in windows):
        return "unknown"

    upstream_samples: list[float] = []
    upstream_errors = 0
    for window in windows:
        raw_samples = window.get("upstream_samples")
        raw_errors = window.get("upstream_errors", 0)
        if not isinstance(raw_samples, list) or type(raw_errors) is not int or raw_errors < 0:
            return "unknown"
        for value in raw_samples:
            if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                return "unknown"
            upstream_samples.append(float(value))
        upstream_errors += raw_errors

    total_samples = len(upstream_samples)
    if total_samples == 0 or upstream_errors > total_samples:
        return "unknown"

    error_rate = upstream_errors / total_samples
    if total_samples >= max(1, min_error_samples) and error_rate >= UPSTREAM_DEGRADED_MIN_ERROR_RATE:
        return "degraded"

    required_samples = (
        min_upstream_samples
        if min_upstream_samples is not None
        else _positive_env_int("ROUTE_UPSTREAM_MIN_SAMPLES") or MIN_UPSTREAM_SAMPLES
    )
    if total_samples < max(1, required_samples):
        return "unknown"

    normal_limit = (
        normal_p95_ms
        if normal_p95_ms is not None
        else _positive_env_float("ROUTE_UPSTREAM_NORMAL_P95_MS")
        or min(DEFAULT_UPSTREAM_NORMAL_P95_CAP_MS, threshold * DEFAULT_UPSTREAM_NORMAL_MAX_Ratio)
    )
    degraded_limit = (
        degraded_p95_ms
        if degraded_p95_ms is not None
        else _positive_env_float("ROUTE_UPSTREAM_DEGRADED_P95_MS")
        or max(normal_limit, min(DEFAULT_UPSTREAM_DEGRADED_P95_CAP_MS, threshold * DEFAULT_UPSTREAM_DEGRADED_MIN_RATIO))
    )
    if degraded_limit < normal_limit:
        return "unknown"

    upstream_p95 = percentile(upstream_samples, .95)
    if upstream_p95 is None:
        return "unknown"

    if upstream_p95 > degraded_limit:
        return "degraded"
    if upstream_p95 <= normal_limit and error_rate < UPSTREAM_NORMAL_MAX_ERROR_RATE:
        return "normal"
    return "unknown"


def detect(windows: list[dict | None], end: int, threshold: float, state: dict) -> tuple[dict, DetectionInput | None]:
    # A gap or insufficient evidence breaks the observed duration without clearing an open episode.
    next_state = {"end": end, "since": None, "active": state.get("active", False),
                  "safety_active": state.get("safety_active", False)}
    if not all(windows):
        return next_state, None
    samples = [sample for window in windows for sample in window["samples"]]
    # STEP 5-7: R2 의도적 차단(r2_shed_count)은 안전 신호(safety_count)에서 제외하고,
    # 일반 거절(non_r2_rejections)과 실제 처리 시간 초과(timeouts)만 안전 신호로 유지한다.
    safety_count = sum(
        max(0, window.get("rejections", 0) - window.get("r2_shed_count", 0))
        + window.get("timeouts", 0)
        for window in windows
    )
    new_safety_signal = safety_count > 0 and not state.get("safety_active", False)
    next_state["safety_active"] = safety_count > 0
    if len(samples) < MIN_SAMPLES:
        if new_safety_signal:
            return next_state, DetectionInput(
                from_at=utc(end - 3 * WINDOW), to_at=utc(end), sample_count=len(samples),
                p95_ms=None, threshold_exceeded_for_s=0, sample_status="insufficient_sample",
                upstream_status="unknown",
            )
        return next_state, None
    p95 = percentile(samples, .95)
    if p95 <= threshold:
        next_state["active"] = False
        if new_safety_signal:
            return next_state, DetectionInput(
                from_at=utc(end - 3 * WINDOW), to_at=utc(end), sample_count=len(samples),
                p95_ms=p95, threshold_exceeded_for_s=0, sample_status="valid",
                upstream_status=classify_upstream_status(windows, threshold),
            )
        return next_state, None

    since = state.get("since") if state.get("end") == end - WINDOW else None
    next_state["since"] = end if since is None else since
    sustained = end - next_state["since"]
    if sustained < SUSTAIN_SECONDS or next_state["active"]:
        if new_safety_signal:
            return next_state, DetectionInput(
                from_at=utc(end - 3 * WINDOW), to_at=utc(end), sample_count=len(samples),
                p95_ms=p95, threshold_exceeded_for_s=0, sample_status="valid",
                upstream_status=classify_upstream_status(windows, threshold),
            )
        return next_state, None

    next_state["active"] = True
    upstream_status = classify_upstream_status(windows, threshold)
    return next_state, DetectionInput(from_at=utc(end - 3 * WINDOW), to_at=utc(end),
                                      sample_count=len(samples), p95_ms=p95,
                                      threshold_exceeded_for_s=sustained, sample_status="valid",
                                      upstream_status=upstream_status)


class Collector:
    def __init__(self, redis: Redis, threshold: float | None):
        self.redis = redis
        self.threshold = threshold
        self.events = Queue(maxsize=8192)
        self.loss = set()
        self.loss_lock = Lock()
        self.next_observed = math.ceil(time() / WINDOW) * WINDOW

    def emit(self, observation: RequestObservation, kind: str, payload: dict) -> None:
        start = int(observation.started) // WINDOW * WINDOW
        event = (start, f"{observation.id}:{kind}:{uuid4().hex}", json.dumps(payload))
        try:
            self.events.put_nowait(event)
        except Full:
            with self.loss_lock:
                self.loss.add(start)

    async def flush(self) -> None:
        with self.loss_lock:
            loss, self.loss = self.loss, set()
        batch = [(start, "lost", "true") for start in loss]
        now = time()
        if self.next_observed + WINDOW <= now:
            if now - self.next_observed < WINDOW + FLUSH_GRACE:
                batch.append((self.next_observed, "observed", "true"))
            self.next_observed = int(now) // WINDOW * WINDOW
        for _ in range(2048):
            try:
                batch.append(self.events.get_nowait())
            except Empty:
                break
        if not batch:
            return
        try:
            async with self.redis.pipeline(transaction=False) as pipe:
                for start, key, value in batch:
                    pipe.eval(_APPEND, 3, self.raw(start), self.seal(start), PENDING, key, value, start, RETENTION)
                late = (await pipe.execute()).count(0)
                if late:
                    logger.warning("W49 missed observations after window seal: %d", late)
        except RedisError:
            # Suppress a partial window if Redis recovers before sealing.
            self.next_observed = math.ceil(time() / WINDOW) * WINDOW
            with self.loss_lock:
                self.loss.update(start for start, _, _ in batch)
            raise

    @staticmethod
    def raw(start: int) -> str:
        return f"{PREFIX}:raw:{start}"

    @staticmethod
    def seal(start: int) -> str:
        return f"{PREFIX}:sealed:{start}"

    @staticmethod
    def saved(start: int) -> str:
        return f"{PREFIX}:saved:{start}"

    async def collect(self) -> None:
        from api.services import healing

        lock = self.redis.lock(f"{PREFIX}:collector", timeout=120, blocking_timeout=0)
        if not await lock.acquire():
            return
        try:
            due = int(time()) - WINDOW - REQUEST_BUDGET - FLUSH_GRACE
            for member in await self.redis.zrangebyscore(PENDING, "-inf", due, start=0, num=5):
                await lock.extend(120, replace_ttl=True)
                start = int(member)
                raw = await self.redis.eval(_SEAL, 2, self.raw(start), self.seal(start), RETENTION)
                values = {key: json.loads(value) for key, value in zip(raw[::2], raw[1::2])}
                overlaps = [await self.redis.hgetall(self.raw(start - offset)) for offset in (WINDOW, 2 * WINDOW)]
                result = aggregate(start, values, [{key: json.loads(value) for key, value in rows.items()}
                                                   for rows in overlaps]) if values.get("observed") else None
                if result is None:
                    await self.redis.zrem(PENDING, member)
                    continue

                try:
                    stored_id = await asyncio.to_thread(healing.record_route_metric, result.metric)
                except ValueError:
                    logger.warning("W49 metric rejected; leaving a gap in detection evidence")
                    await self.redis.zrem(PENDING, member)
                    continue
                saved = {
                    "id": stored_id,
                    "samples": result.samples,
                    "db_p95_ms": result.db_p95_ms,
                    "upstream_samples": result.upstream_samples,
                    "upstream_errors": result.upstream_errors,
                    "rejections": result.metric.rejections,
                    "r2_shed_count": result.r2_shed_count,
                    "timeouts": result.metric.timeouts,
                }
                state = json.loads(await self.redis.get(DETECTOR_STATE) or "{}")
                if self.threshold is not None:
                    if state.get("threshold") != self.threshold:
                        state = {"active": state.get("active", False)}
                    prior_keys = [self.saved(start - offset) for offset in (2 * WINDOW, WINDOW)]
                    prior = [json.loads(value) if value else None for value in await self.redis.mget(prior_keys)]
                    state, detection = detect([*prior, saved], start + WINDOW, self.threshold, state)
                    state["threshold"] = self.threshold
                    if detection is not None:
                        domain = "route_upstream" if detection.upstream_status == "degraded" else "internal_route"
                        # STEP 5-7: 동일 장애 영역(internal_route)에 대해 R2 조치가 이미 활성 상태이고
                        # 실제 시간 초과/일반 거절 안전 신호가 아닌 경우 중복 신규 사건 생성을 억제하고 활성 사건에 연결한다.
                        linked_active_incident: str | None = None
                        if domain == "internal_route":
                            from api.healing.r2_runtime import get_active_r2_toggle
                            active_r2 = await get_active_r2_toggle(self.redis)
                            is_safety_rule = detection.threshold_exceeded_for_s < SUSTAIN_SECONDS
                            if active_r2 is not None and not is_safety_rule:
                                linked_active_incident = active_r2.incident_id
                                saved["linked_incident_id"] = linked_active_incident
                                logger.info(
                                    "W49 linked internal_route observation to active R2 incident %s",
                                    linked_active_incident,
                                )
                        if linked_active_incident is None:
                            try:
                                await asyncio.to_thread(
                                    healing.record_detection, detection=detection,
                                    metric_ids=[window["id"] for window in [*prior, saved]],
                                    detection_rule=(
                                        f"a04_p95_gt_{self.threshold:g}ms_for_30s"
                                        if detection.threshold_exceeded_for_s >= SUSTAIN_SECONDS
                                        else "a04_rejections_or_timeouts_safety"
                                    ),
                                    failure_domain=domain,
                                )
                            except ValueError:
                                # A previous collector may have committed before saving its Redis state.
                                # Confirm ownership against the existing repository contract.
                                from api.repositories import healing as store
                                def linked():
                                    with store.transaction() as db:
                                        rows = store.lock_metrics(db, [int(window["id"][4:]) for window in [*prior, saved]])
                                        return len({row["incident_id"] for row in rows}) == 1 and len(rows) == 3 and bool(rows[0]["incident_id"])
                                if not await asyncio.to_thread(linked):
                                    raise
                async with self.redis.pipeline() as pipe:
                    pipe.set(self.saved(start), json.dumps(saved), ex=RETENTION)
                    if self.threshold is not None:
                        pipe.set(DETECTOR_STATE, json.dumps(state))
                    pipe.zrem(PENDING, member)
                    await pipe.execute()
        finally:
            await lock.release()

    async def run(self, stop: asyncio.Event) -> None:
        async def loop(action, interval):
            retry_at = 0.0
            while not stop.is_set():
                try:
                    await action()
                except Exception:
                    # No addresses, identifiers or exception payloads in diagnostics.
                    if monotonic() >= retry_at:
                        logger.warning("W49 telemetry operation failed; retrying")
                        retry_at = monotonic() + 30
                with suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), timeout=interval)

        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(loop(self.flush, .25))
            tasks.create_task(loop(self.collect, 1))
        with suppress(RedisError):
            await self.flush()


def monitoring_threshold() -> float | None:
    return _collector.threshold if _collector is not None else None


def monitoring_latencies(points) -> dict[str, tuple[float | None, float | None]]:
    url = os.getenv("REDIS_URL")
    if not url or not points:
        return {}
    keys = [Collector.saved(int(point.window_at.timestamp())) for point in points]
    try:
        with SyncRedis.from_url(url, decode_responses=True, socket_timeout=1, socket_connect_timeout=1) as redis:
            windows = redis.mget(keys)
    except RedisError:
        return {}
    latencies = {}
    for point, raw in zip(points, windows, strict=True):
        if raw:
            saved = json.loads(raw)
            samples = saved.get("samples")
            if saved.get("id") == point.metric_id:
                mean = sum(samples) / len(samples) if samples else None
                latencies[point.metric_id] = (mean, saved.get("db_p95_ms"))
    return latencies


@asynccontextmanager
async def lifespan():
    global _collector
    url = os.getenv("REDIS_URL")
    if os.getenv("ROUTE_METRICS_ENABLED", "").lower() != "true" or not url:
        yield
        return
    threshold = None
    value = os.getenv("ROUTE_DETECTION_P95_MS", "").strip()
    if value:
        try:
            threshold = float(value)
            if not math.isfinite(threshold) or threshold <= 0:
                threshold = None
        except ValueError:
            pass
        if threshold is None:
            logger.warning("W49 incident detection disabled: invalid p95 threshold")

    async with Redis.from_url(url, decode_responses=True, socket_timeout=2, socket_connect_timeout=2) as redis:
        stop = asyncio.Event()
        _collector = Collector(redis, threshold)
        task = asyncio.create_task(_collector.run(stop))
        try:
            yield
        finally:
            _collector = None
            stop.set()
            await task
