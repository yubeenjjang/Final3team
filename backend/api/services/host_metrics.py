"""Read CPU and memory metrics for a single monitored Linux host."""

import asyncio
import math
import os
from datetime import datetime, timedelta, timezone
from typing import Literal

import httpx2
from pydantic import BaseModel, Field

from api.errors import ApiError

_IDLE = 'avg by (job, instance) (rate(node_cpu_seconds_total{job="host-resources",mode="idle"}[1m]))'
_AVAILABLE = 'node_memory_MemAvailable_bytes{job="host-resources"}'
_TOTAL = 'node_memory_MemTotal_bytes{job="host-resources"}'
_FRESH = 'and on (job, instance) ((up{job="host-resources"} == 1) and (time() - timestamp(up{job="host-resources"}) <= 45))'
_CPU = f"clamp(100 * (1 - {_IDLE}), 0, 100) {_FRESH}"
_MEMORY = f"clamp(100 * (1 - {_AVAILABLE} / {_TOTAL}), 0, 100) {_FRESH}"


class HostMetricPoint(BaseModel):
    at: datetime
    cpu_percent: float | None
    memory_percent: float | None


class HostMetricsResult(BaseModel):
    source: Literal["wsl", "aws"] | None
    step_seconds: int
    from_at: datetime = Field(serialization_alias="from")
    to: datetime
    series: list[HostMetricPoint]


def _step_seconds(duration: timedelta) -> int:
    if duration > timedelta(hours=3):
        return 300
    return 60 if duration > timedelta(hours=1) else 15


async def _query(client: httpx2.AsyncClient, query: str, start: datetime, end: datetime, step: int) -> dict[float, float]:
    response = await client.get("/api/v1/query_range", params={
        "query": query, "start": start.timestamp(), "end": end.timestamp(), "step": step,
    })
    response.raise_for_status()
    payload = response.json()
    if payload["status"] != "success" or payload["data"]["resultType"] != "matrix":
        raise ValueError("Unexpected Prometheus response")
    result = payload["data"]["result"]
    if len(result) > 1:
        raise ValueError("Expected one monitored host")
    values: dict[float, float] = {}
    for timestamp, sample in result[0]["values"] if result else ():
        value = float(sample)
        if math.isfinite(value) and 0 <= value <= 100:
            values[float(timestamp)] = value
    return values


async def read(start: datetime | None, end: datetime | None) -> HostMetricsResult:
    end = end or datetime.now(timezone.utc)
    start = start or end - timedelta(minutes=15)
    duration = end - start
    if not timedelta(0) < duration <= timedelta(days=1):
        raise ApiError(422, "VALIDATION_ERROR", "서버 리소스 조회 범위는 24시간 이내로 지정해 주세요.")
    step = _step_seconds(duration)
    url = os.getenv("HOST_METRICS_PROMETHEUS_URL")
    source = os.getenv("HOST_METRICS_SOURCE")
    if not url or source not in {"wsl", "aws"}:
        return HostMetricsResult(source=None, step_seconds=step, from_at=start, to=end, series=[])

    # Anchor the sampling grid at the end so all ranges include the most recent scrape.
    query_start = end - timedelta(seconds=int(duration.total_seconds()) // step * step)
    try:
        async with httpx2.AsyncClient(base_url=url, timeout=4, trust_env=False) as client:
            cpu, memory = await asyncio.gather(
                _query(client, _CPU, query_start, end, step),
                _query(client, _MEMORY, query_start, end, step),
            )
    except (httpx2.HTTPError, httpx2.InvalidURL, KeyError, TypeError, ValueError, OverflowError) as error:
        raise ApiError(503, "HOST_METRICS_UNAVAILABLE", "서버 리소스 지표를 불러오지 못했어요.") from error
    series = [
        HostMetricPoint(at=datetime.fromtimestamp(timestamp, timezone.utc),
                        cpu_percent=cpu.get(timestamp), memory_percent=memory.get(timestamp))
        for timestamp in sorted(cpu.keys() | memory.keys())
    ]
    return HostMetricsResult(source=source, step_seconds=step, from_at=start, to=end, series=series)
