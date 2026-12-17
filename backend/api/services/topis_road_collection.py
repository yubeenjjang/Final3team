"""Opt-in road-flow diagnostics for verified Seoul service links only.

The injected fetcher is the sole network boundary. No caller is wired into
route ranking, and the per-collection ceiling does not alter the 8-area budget.
"""

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import datetime, timedelta, timezone
from math import isfinite
from typing import Any

from api.services.bus_route_link_map import BusRouteLinkCatalog, match_bus_leg
from api.services.seoul_areas import point_distance_m
from api.services.topis_road_catalog import topis_traffic_records
from api.services.utic_road_flow import map_bus_candidates, normalize_records, resolve_standard_link_segments


MAX_ROAD_LINK_REQUESTS = 8
ROAD_CACHE_TTL = timedelta(seconds=60)


class TopisRoadCollector:
    def __init__(self, links: Sequence[Mapping[str, Any]],
                 fetch_xml: Callable[[str], Awaitable[bytes]],
                 acquire_quota: Callable[[], bool], *,
                 boarded_groups: Sequence[Mapping[str, Any]] = (),
                 unmatched_reasons: Mapping[str, str] | None = None):
        self._links = list(links)
        self._by_standard = {link["standard_link_id"]: link for link in links}
        self._by_road_key = {**self._by_standard,
                             **{link["observation_key"]: link for link in boarded_groups}}
        self._unmatched_reasons = unmatched_reasons or {}
        self._fetch_xml = fetch_xml
        self._acquire_quota = acquire_quota
        self._lock = asyncio.Lock()
        self._cache: dict[str, tuple[datetime, dict[str, Any] | None]] = {}

    async def _read_links(self, requested: list[str], now: datetime):
        selected = requested[:MAX_ROAD_LINK_REQUESTS]
        observations = {}
        calls = failures = 0
        async with self._lock:
            for standard_id in selected:
                link = self._by_road_key[standard_id]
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
                    except Exception:
                        # An individual transport failure leaves only that link unobserved.
                        pass
                    self._cache[service_id] = (now, record)
                if record is not None:
                    observations[standard_id] = record
                else:
                    failures += 1
        return observations, calls, failures, len(selected)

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
        observations, calls, failures, selected_count = await self._read_links(requested, now)
        return {"source": "seoul_topis", "candidate_road_observations":
                map_bus_candidates(candidates, observations, proofs),
                "unique_verified_links": len(requested), "selected_links": selected_count,
                "link_budget_exceeded": len(requested) > MAX_ROAD_LINK_REQUESTS,
                "external_api_calls": calls, "unavailable_links": failures}

    async def collect_boarded(self, candidates: Sequence[Mapping[str, Any]], bus: BusRouteLinkCatalog,
                              *, now: datetime | None = None) -> dict[str, Any]:
        """Observe only full road links strictly between verified boarding stops."""
        now = now or datetime.now(timezone.utc)
        if now.tzinfo is None:
            raise ValueError("now must be timezone-aware")
        matches = []
        requested = []
        for candidate in candidates:
            legs = []
            for leg in candidate.get("legs") or []:
                if isinstance(leg, Mapping) and leg.get("mode") == "bus":
                    result = match_bus_leg(leg, bus, self._by_road_key, allow_inferred=True,
                                           unmatched_reasons=self._unmatched_reasons)
                    legs.append((leg, result))
                    for link in result["links"]:
                        key = link.get("observation_key") or link["standard_link_id"]
                        if key not in requested:
                            requested.append(key)
            matches.append((candidate.get("candidate_id"), legs))
        observations, calls, failures, selected_count = await self._read_links(requested, now)
        results = []
        for candidate_id, legs in matches:
            total_distance = observed_distance = 0.0
            total_known = True
            details = []
            for leg, match in legs:
                raw_distance = leg.get("distance_m")
                if not isinstance(raw_distance, (int, float)) or isinstance(raw_distance, bool) or not isfinite(raw_distance) or raw_distance <= 0:
                    total_known = False
                else:
                    total_distance += float(raw_distance)
                matched_distance = 0.0
                link_details = []
                for link in match["links"]:
                    length = sum(point_distance_m(*a, *b) for a, b in zip(link["path"], link["path"][1:]))
                    record = observations.get(link.get("observation_key") or link["standard_link_id"])
                    if record is not None:
                        matched_distance += length
                        observed_distance += length
                    link_details.append({"standard_link_id": link["standard_link_id"],
                                         "standard_link_ids": link.get("standard_link_ids") or [link["standard_link_id"]],
                                         "service_link_id": link["service_link_id"],
                                         "id_match_basis": link.get("id_match_basis"),
                                         "distance_m": round(length, 2), "speed_kmh": record["speed_kmh"] if record else None,
                                         "road_level": _road_level(record["speed_kmh"], link.get("traffic_class")) if record else None,
                                         "received_at": record["observed_at"] if record else None,
                                         "source_observed_at": None})
                details.append({"status": match["status"], "reason": match["reason"],
                                "identity_source": match.get("identity_source"),
                                "board_stop_id": match.get("board_stop_id"),
                                "alight_stop_id": match.get("alight_stop_id"),
                                "interior_link_count": len(match["links"]),
                                "observed_distance_m": round(matched_distance, 2), "links": link_details})
            results.append({"candidate_id": candidate_id, "status": "observed" if observed_distance else "unobserved",
                            "bus_distance_m": round(total_distance, 2) if total_known and legs else None,
                            "observed_distance_m": round(observed_distance, 2),
                            "distance_coverage": round(observed_distance / total_distance, 4)
                            if total_known and total_distance > 0 and observed_distance <= total_distance * 1.02 else None,
                            "bus_duration_min": sum(float(leg["duration_min"]) for leg, _ in legs)
                            if legs and all(isinstance(leg.get("duration_min"), (int, float))
                                            and not isinstance(leg["duration_min"], bool)
                                            and isfinite(leg["duration_min"]) and leg["duration_min"] > 0
                                            for leg, _ in legs) else None,
                            "observed_duration_min": None, "time_coverage": None,
                            "time_unobserved_reason": "no_measured_bus_link_times",
                            "source_freshness": "unverified", "fresh_distance_coverage": None,
                            "road_congestion_score": None, "included_in_score": False, "legs": details})
        return {"source": "seoul_topis", "candidate_road_observations": results,
                "unique_verified_links": len(requested), "selected_links": selected_count,
                "link_budget_exceeded": len(requested) > MAX_ROAD_LINK_REQUESTS,
                "external_api_calls": calls, "unavailable_links": failures}


def _road_level(speed: float, traffic_class: str | None) -> str | None:
    if traffic_class == "도시고속":
        jam, slow = 30.0, 50.0
    elif traffic_class == "시내":
        jam, slow = 15.0, 25.0
    else:
        return None
    return "정체" if speed < jam else "서행" if speed < slow else "원활"
