"""Opt-in road-flow diagnostics for verified Seoul service links only.

The injected fetcher is the sole network boundary. No caller is wired into
route ranking, and the per-collection ceiling does not alter the 8-area budget.
"""

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import datetime, timedelta, timezone
from typing import Any

from api.services.topis_road_catalog import topis_traffic_records
from api.services.utic_road_flow import map_bus_candidates, normalize_records, resolve_standard_link_segments


MAX_ROAD_LINK_REQUESTS = 8
ROAD_CACHE_TTL = timedelta(seconds=60)


class TopisRoadCollector:
    def __init__(self, links: Sequence[Mapping[str, Any]],
                 fetch_xml: Callable[[str], Awaitable[bytes]],
                 acquire_quota: Callable[[], bool]):
        self._links = list(links)
        self._by_standard = {link["standard_link_id"]: link for link in links}
        self._fetch_xml = fetch_xml
        self._acquire_quota = acquire_quota
        self._lock = asyncio.Lock()
        self._cache: dict[str, tuple[datetime, dict[str, Any] | None]] = {}

    async def collect(self, candidates: Sequence[Mapping[str, Any]], *,
                      now: datetime | None = None) -> dict[str, Any]:
        now = now or datetime.now(timezone.utc)
        if now.tzinfo is None:
            raise ValueError("now must be timezone-aware")
        proofs = resolve_standard_link_segments(candidates, self._links)
        requested = []
        for legs in proofs.values():
            for segments in legs:
                for proof in segments:
                    if proof is not None and proof["standard_link_id"] not in requested:
                        requested.append(proof["standard_link_id"])
        selected = requested[:MAX_ROAD_LINK_REQUESTS]
        observations = {}
        calls = 0
        failures = 0
        async with self._lock:
            for standard_id in selected:
                link = self._by_standard[standard_id]
                service_id = link["service_link_id"]
                cached = self._cache.get(service_id)
                if cached and timedelta(0) <= now - cached[0] < ROAD_CACHE_TTL:
                    record = cached[1]
                else:
                    record = None
                    try:
                        if self._acquire_quota():
                            calls += 1
                            body = await asyncio.wait_for(self._fetch_xml(service_id), timeout=3.0)
                            rows = topis_traffic_records(
                                body, received_at=now.isoformat(),
                                service_to_standard={service_id: standard_id},
                            )
                            record = normalize_records(rows, now=now).get(standard_id)
                    except (TimeoutError, OSError, ValueError, TypeError):
                        pass
                    self._cache[service_id] = (now, record)  # negative cache avoids automatic retries
                if record is not None:
                    observations[standard_id] = record
                else:
                    failures += 1
        return {"source": "seoul_topis", "candidate_road_observations":
                map_bus_candidates(candidates, observations, proofs),
                "unique_verified_links": len(requested), "selected_links": len(selected),
                "link_budget_exceeded": len(requested) > MAX_ROAD_LINK_REQUESTS,
                "external_api_calls": calls, "unavailable_links": failures}
