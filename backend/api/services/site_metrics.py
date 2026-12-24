"""Collect dashboard-only HTTP metrics in Redis, with no request payloads."""

import asyncio
import logging
from bisect import bisect_left
from collections import Counter
from contextlib import asynccontextmanager, contextmanager, suppress
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from math import ceil
from queue import Empty, Full, Queue
from time import monotonic, time

from pydantic import BaseModel, Field
from redis.asyncio import Redis
from redis.exceptions import RedisError

from sqlalchemy import event
from sqlalchemy.engine import Engine

from api.errors import ApiError
from shared.redis import configured_url

_BUCKET_SECONDS = 10
_RETENTION_SECONDS = 2 * 24 * 60 * 60
_KEY_PREFIX = "noldaga:dashboard:http"
_LATENCY_LIMITS_MS = (5, 10, 25, 50, 75, 100, 150, 250, 400, 600, 1000,
                      1500, 2500, 4000, 6000, 10_000, 20_000, 40_000, 60_000)
_MAX_PENDING = 8192
_API_PREFIX = "/api/v1/"
_EXCLUDED_PREFIXES = {"admin", "health", "internal"}
_FEATURES = {
    "assistant": "assistant",
    "auth": "accounts",
    "bingo": "festivals",
    "chat-rooms": "chat",
    "companion-applications": "community",
    "companion-posts": "community",
    "festivals": "festivals",
    "friend-requests": "community",
    "me": "accounts",
    "reports": "community",
    "routes": "routes",
    "users": "accounts",
    "ws-tickets": "chat",
}
_LOG = logging.getLogger(__name__)
_observer: ContextVar["SiteMetrics | None"] = ContextVar("site_metrics", default=None)
_WINDOWS = {"10s": 10, "1m": 60, "5m": 300, "15m": 900}


class SiteMetricPoint(BaseModel):
    window_at: datetime
    requests: int | None
    response_p95_ms: int | None
    server_error_rate: float | None
    server_errors_by_feature: dict[str, int]
    external_p95_ms: dict[str, int]
    db_p95_ms: int | None


class SiteMetricsResult(BaseModel):
    from_at: datetime = Field(serialization_alias="from")
    to: datetime
    series: list[SiteMetricPoint]


def _percentile(counts: Counter[str], metric: str) -> int | None:
    histogram = [counts[f"{metric}:{index}"] for index in range(len(_LATENCY_LIMITS_MS) + 1)]
    if not any(histogram):
        return None
    target = ceil(sum(histogram) * 0.95)
    for bound, count in zip((*_LATENCY_LIMITS_MS, _LATENCY_LIMITS_MS[-1] + 1), histogram, strict=True):
        target -= count
        if target <= 0:
            return bound
    return None


def _point(epoch: int, counts: Counter[str]) -> SiteMetricPoint:
    requests = counts["requests"] or None
    providers = {field.split(":")[1] for field in counts if field.startswith("external:")}
    external = {name: p95 for name in sorted(providers)
                if (p95 := _percentile(counts, f"external:{name}")) is not None}
    return SiteMetricPoint(
        window_at=datetime.fromtimestamp(epoch, timezone.utc),
        requests=requests,
        response_p95_ms=_percentile(counts, "latency"),
        server_error_rate=counts["server_errors"] / requests if requests else None,
        server_errors_by_feature={feature: counts[f"server_errors:{feature}"]
                                  for feature in sorted({*_FEATURES.values(), "other"})} if requests else {},
        external_p95_ms=external,
        db_p95_ms=_percentile(counts, "db"),
    )


async def read(collector: "SiteMetrics | None", window: str, start: datetime | None, end: datetime | None) -> SiteMetricsResult:
    end = end or datetime.now(timezone.utc)
    start = start or end - timedelta(minutes=15)
    if not timedelta(0) < end - start <= timedelta(days=1):
        raise ApiError(422, "VALIDATION_ERROR", "지표 조회 범위는 24시간 이내로 지정해 주세요.")
    if collector is None:
        raise ApiError(503, "SITE_METRICS_UNAVAILABLE", "운영 지표 저장소에 연결할 수 없어요.")
    bucket_size = _WINDOWS[window]
    first = ceil(start.timestamp() / _BUCKET_SECONDS) * _BUCKET_SECONDS
    last = int(end.timestamp()) // _BUCKET_SECONDS * _BUCKET_SECONDS
    grouped: dict[int, Counter[str]] = {}
    try:
        for offset in range(first, last, 240 * _BUCKET_SECONDS):
            periods = range(offset, min(last, offset + 240 * _BUCKET_SECONDS), _BUCKET_SECONDS)
            async with collector.redis.pipeline(transaction=False) as pipeline:
                for epoch in periods:
                    pipeline.hgetall(f"{_KEY_PREFIX}:{epoch}")
                rows = await pipeline.execute()
            for epoch, row in zip(periods, rows, strict=True):
                if row:
                    bucket = max(first, epoch // bucket_size * bucket_size)
                    counts = grouped.setdefault(bucket, Counter())
                    counts.update({key: int(value) for key, value in row.items()})
    except (RedisError, OSError):
        raise ApiError(503, "SITE_METRICS_UNAVAILABLE", "운영 지표 저장소에 연결할 수 없어요.") from None
    return SiteMetricsResult(from_at=start, to=end, series=[_point(epoch, counts) for epoch, counts in grouped.items()])


@contextmanager
def measure_provider(provider: str | None):
    collector = _observer.get()
    if collector is None or not provider:
        yield
        return
    started = monotonic()
    try:
        yield
    finally:
        collector.record_latency(f"external:{provider}", (monotonic() - started) * 1000)


def _start_query(_conn, _cursor, _statement, _parameters, context, _executemany):
    if _observer.get() is not None:
        context._dashboard_query_started = monotonic()


def _record_query(context) -> None:
    started = getattr(context, "_dashboard_query_started", None)
    collector = _observer.get()
    if collector is not None and started is not None:
        collector.record_latency("db", (monotonic() - started) * 1000)


def _finish_query(_conn, _cursor, _statement, _parameters, context, _executemany):
    _record_query(context)


def _fail_query(exception_context):
    _record_query(exception_context.execution_context)


def _observe_database() -> None:
    for name, listener in (("before_cursor_execute", _start_query),
                           ("after_cursor_execute", _finish_query), ("handle_error", _fail_query)):
        if not event.contains(Engine, name, listener):
            event.listen(Engine, name, listener)


def feature_for_path(path: str) -> str | None:
    if not path.startswith(_API_PREFIX):
        return None
    resource, _, suffix = path.removeprefix(_API_PREFIX).partition("/")
    if not resource or resource in _EXCLUDED_PREFIXES or resource.startswith("_"):
        return None
    feature_resource = suffix.partition("/")[0]
    if resource == "me" and feature_resource in {"chat-rooms", "notifications"}:
        return "chat"
    if resource == "festivals" and suffix.partition("/")[2].partition("/")[0] == "companion-posts":
        return "community"
    return _FEATURES.get(resource, "other")


class SiteMetrics:
    def __init__(self, redis: Redis) -> None:
        self.redis = redis
        self.pending: Queue[tuple[int, dict[str, int]]] = Queue(maxsize=_MAX_PENDING)

    def _record(self, timestamp: float, counts: dict[str, int]) -> None:
        bucket = int(timestamp) // _BUCKET_SECONDS * _BUCKET_SECONDS
        with suppress(Full):
            self.pending.put_nowait((bucket, counts))

    def record(self, timestamp: float, feature: str, status: int, elapsed_ms: float) -> None:
        counts = {"requests": 1, f"requests:{feature}": 1,
                  f"latency:{bisect_left(_LATENCY_LIMITS_MS, elapsed_ms)}": 1}
        if 500 <= status < 600:
            counts.update({"server_errors": 1, f"server_errors:{feature}": 1})
        self._record(timestamp, counts)

    def record_latency(self, metric: str, elapsed_ms: float) -> None:
        self._record(time(), {f"{metric}:{bisect_left(_LATENCY_LIMITS_MS, elapsed_ms)}": 1})

    async def flush(self) -> None:
        buckets: dict[int, Counter[str]] = {}
        for _ in range(self.pending.qsize()):
            try:
                bucket, counts = self.pending.get_nowait()
            except Empty:
                break
            buckets.setdefault(bucket, Counter()).update(counts)
        if not buckets:
            return

        try:
            async with self.redis.pipeline(transaction=True) as pipeline:
                for bucket, counts in buckets.items():
                    key = f"{_KEY_PREFIX}:{bucket}"
                    for field, count in counts.items():
                        pipeline.hincrby(key, field, count)
                    pipeline.expire(key, _RETENTION_SECONDS)
                await pipeline.execute()
        except (RedisError, OSError):
            _LOG.warning("Dashboard HTTP metrics batch could not be stored")

    async def run(self) -> None:
        while True:
            await asyncio.sleep(1)
            await self.flush()


@asynccontextmanager
async def lifespan(app):
    url = configured_url()
    if not url:
        yield
        return

    _observe_database()
    async with Redis.from_url(url, socket_timeout=1, socket_connect_timeout=1, decode_responses=True) as redis:
        collector = SiteMetrics(redis)
        app.state.site_metrics = collector
        task = asyncio.create_task(collector.run(), name="dashboard-http-metrics")
        try:
            yield
        finally:
            app.state.site_metrics = None
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
            await collector.flush()


class SiteMetricsMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] == "OPTIONS":
            await self.app(scope, receive, send)
            return
        collector = getattr(scope["app"].state, "site_metrics", None)
        feature = feature_for_path(scope["path"])
        if collector is None or feature is None:
            await self.app(scope, receive, send)
            return

        started = monotonic()
        timestamp = time()
        responded = False

        def record(status: int) -> None:
            collector.record(timestamp, feature, status, (monotonic() - started) * 1000)

        async def observed_send(message):
            nonlocal responded
            if message["type"] == "http.response.start" and not responded:
                responded = True
                record(message["status"])
            await send(message)

        token = _observer.set(collector)
        try:
            await self.app(scope, receive, observed_send)
        except Exception:
            if not responded:
                record(500)
            raise
        finally:
            _observer.reset(token)
