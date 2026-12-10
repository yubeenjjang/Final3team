"""Contract-gated UTIC road observations. No network endpoint is assumed here.

The public UTIC reference does not publish its issued URL or response fields.
An approved adapter must supply records with these explicit, verified fields.
"""

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import datetime, timedelta, timezone
from math import isfinite
from typing import Any

from api.services.seoul_areas import point_distance_m
from api.services.route_road_mapping import _near_segment, _xy


MAX_AGE = timedelta(minutes=15)
CACHE_TTL = timedelta(seconds=60)
MAX_MATCH_DISTANCE_M = 20.0
MAX_MATCH_ANGLE_DEGREES = 30.0


def normalize_records(records: Sequence[Mapping[str, Any]], *, now: datetime | None = None) -> dict[str, dict[str, Any]]:
    """Reject records without a standard link identity or fresh speed value.

    The field names form an internal adapter contract, not a claim about UTIC XML.
    Direction and road grade belong to the independent standard-link map; the
    public UTIC reference does not establish their presence in flow responses.
    Speed is an observed road speed, never a bus interior crowd score.
    """
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    result: dict[str, dict[str, Any]] = {}
    conflicted: set[str] = set()
    for record in records:
        if not isinstance(record, Mapping):
            continue
        link_id = record.get("standard_link_id")
        speed = record.get("speed_kmh")
        observed = record.get("observed_at")
        if not isinstance(link_id, str) or not link_id.strip():
            continue
        if isinstance(speed, bool) or not isinstance(speed, (int, float)) or not isfinite(speed) or speed < 0:
            continue
        try:
            instant = datetime.fromisoformat(observed) if isinstance(observed, str) else observed
            age = now - instant.astimezone(timezone.utc) if instant and instant.tzinfo else None
        except (ValueError, TypeError, OverflowError):
            age = None
        if age is None or age < timedelta(0) or age > MAX_AGE:
            continue
        key = link_id.strip()
        if key in conflicted:
            continue
        value = {"standard_link_id": key, "speed_kmh": float(speed), "observed_at": instant.isoformat()}
        if record.get("time_basis") == "response_received_at":
            value["time_basis"] = "response_received_at"
            value["source_observed_at"] = None
        if isinstance(record.get("service_link_id"), str):
            value["service_link_id"] = record["service_link_id"]
        travel = record.get("travel_time_s")
        if isinstance(travel, (int, float)) and not isinstance(travel, bool) and isfinite(travel) and travel >= 0:
            value["travel_time_s"] = float(travel)
        previous = result.get(key)
        if previous and previous["observed_at"] == value["observed_at"] and previous["speed_kmh"] != value["speed_kmh"]:
            result.pop(key, None)
            conflicted.add(key)
            continue
        if previous is None or instant > datetime.fromisoformat(previous["observed_at"]):
            result[key] = value
    return result


class RoadFlowCache:
    """One fetch per TTL; simultaneous consumers share one in-flight request."""

    def __init__(self, fetch: Callable[[], Awaitable[Sequence[Mapping[str, Any]]]]):
        self._fetch = fetch
        self._lock = asyncio.Lock()
        self._records: dict[str, dict[str, Any]] = {}
        self._fetched_at: datetime | None = None

    async def get(self, *, now: datetime | None = None) -> dict[str, dict[str, Any]]:
        now = now or datetime.now(timezone.utc)
        async with self._lock:
            if self._fetched_at and timedelta(0) <= now - self._fetched_at < CACHE_TTL:
                return normalize_records(list(self._records.values()), now=now)
            self._fetched_at = now  # failed lookups also cool down; never auto-retry per consumer
            try:
                records = await self._fetch()
                normalized = normalize_records(records, now=now)
            except (TimeoutError, OSError, ValueError, TypeError):
                self._records = {}
                return {}
            self._records = normalized
            return dict(normalized)


def resolve_standard_link_segments(candidates: Sequence[Mapping[str, Any]],
                                   standard_links: Sequence[Mapping[str, Any]]) -> dict[str, list[list[dict[str, str] | None]]]:
    """Build proofs from an independently supplied, authoritative link map.

    Link geometry is [lat, lng]. A route leg must independently establish its
    road grade. Current TMAP/Kakao bus legs do not, so they remain unobserved.
    """
    proofs = {}
    for candidate in candidates:
        legs = []
        for leg in candidate.get("legs") or []:
            if not isinstance(leg, Mapping) or leg.get("mode") != "bus":
                legs.append([])
                continue
            path = leg.get("path")
            grade = leg.get("verified_road_grade")
            if not isinstance(path, list) or len(path) < 2:
                legs.append([])
                continue
            segment_proofs = []
            for a, b in zip(path, path[1:]):
                matches = []
                if isinstance(grade, str) and grade:
                    try:
                        midpoint = ((float(a[0]) + float(b[0])) / 2, (float(a[1]) + float(b[1])) / 2)
                        ax, ay = _xy((float(a[0]), float(a[1])), midpoint[0])
                        bx, by = _xy((float(b[0]), float(b[1])), midpoint[0])
                    except (ValueError, TypeError, IndexError):
                        segment_proofs.append(None)
                        continue
                    for link in standard_links:
                        coords = link.get("path")
                        if (link.get("road_grade") != grade or not isinstance(coords, list) or len(coords) < 2
                                or not all(isinstance(link.get(k), str) and link[k] for k in
                                           ("standard_link_id", "start_node_id", "end_node_id"))):
                            continue
                        try:
                            geometry = [(float(point[0]), float(point[1])) for point in coords]
                        except (ValueError, TypeError, IndexError):
                            continue
                        def best(point):
                            return min((_near_segment(point, x, y, (bx - ax, by - ay))
                                        for x, y in zip(geometry, geometry[1:])), default=(float("inf"), 180.0))
                        distances = [best(point) for point in ((float(a[0]), float(a[1])), midpoint,
                                                                (float(b[0]), float(b[1])))]
                        if all(distance <= MAX_MATCH_DISTANCE_M and angle <= MAX_MATCH_ANGLE_DEGREES
                               for distance, angle in distances):
                            matches.append({k: link[k] for k in
                                            ("standard_link_id", "start_node_id", "end_node_id", "road_grade")})
                segment_proofs.append(matches[0] if len(matches) == 1 else None)
            legs.append(segment_proofs)
        proofs[str(candidate.get("candidate_id"))] = legs
    return proofs


def map_bus_candidates(candidates: Sequence[Mapping[str, Any]], observations: Mapping[str, Mapping[str, Any]],
                       verified_segments: Mapping[str, Sequence[Sequence[Mapping[str, Any]]]] | None = None) -> list[dict[str, Any]]:
    """Map only legs carrying independently verified standard-link segment proofs.

    A proof corresponds to one pair of path vertices. It must come from a trusted
    link-map resolver, separately from the route and UTIC observation payloads.
    """
    output = []
    for candidate in candidates:
        candidate_id = str(candidate.get("candidate_id"))
        total_m = observed_m = total_min = observed_min = 0.0
        observed = []
        reasons: dict[str, int] = {}
        for leg_index, leg in enumerate(candidate.get("legs") or []):
            if not isinstance(leg, Mapping) or leg.get("mode") != "bus":
                continue
            path = leg.get("path")
            duration = leg.get("duration_min")
            if not isinstance(path, list) or len(path) < 2:
                reasons["missing_bus_geometry"] = reasons.get("missing_bus_geometry", 0) + 1
                continue
            lengths = []
            try:
                for a, b in zip(path, path[1:]):
                    lengths.append(point_distance_m(float(a[0]), float(a[1]), float(b[0]), float(b[1])))
            except (TypeError, ValueError, IndexError):
                reasons["invalid_bus_geometry"] = reasons.get("invalid_bus_geometry", 0) + 1
                continue
            leg_length = sum(lengths)
            leg_min = float(duration) if isinstance(duration, (int, float)) and not isinstance(duration, bool) and isfinite(duration) and duration > 0 else 0.0
            candidate_proofs = (verified_segments or {}).get(candidate_id, ())
            proofs = candidate_proofs[leg_index] if leg_index < len(candidate_proofs) else None
            valid_proofs = isinstance(proofs, list) and len(proofs) == len(lengths)
            total_m += leg_length
            total_min += leg_min
            for index, length in enumerate(lengths):
                proof = proofs[index] if valid_proofs else None
                if not isinstance(proof, Mapping) or not all(isinstance(proof.get(k), str) and proof[k] for k in
                                                              ("standard_link_id", "start_node_id", "end_node_id", "road_grade")):
                    reason = "unverified_link_identity"
                else:
                    record = observations.get(str(proof.get("standard_link_id")))
                    if record is None:
                        reason = "missing_or_stale_observation"
                    else:
                        reason = None
                if reason:
                    reasons[reason] = reasons.get(reason, 0) + 1
                    continue
                observed_m += length
                minutes = leg_min * length / leg_length if leg_length else 0.0
                observed_min += minutes
                observed.append({"standard_link_id": record["standard_link_id"],
                                 "speed_kmh": record["speed_kmh"], "observed_at": record["observed_at"],
                                 "time_basis": record.get("time_basis", "source_observed_at"),
                                 "source_observed_at": record.get("source_observed_at", record["observed_at"]),
                                 "service_link_id": record.get("service_link_id"),
                                 "length_m": round(length, 2), "duration_min": round(minutes, 3)})
        output.append({"candidate_id": candidate.get("candidate_id"),
                       "status": "observed" if observed_m > 0 else "unobserved",
                       "road_congestion_score": None, "included_in_score": False,
                       "bus_distance_m": round(total_m, 2), "bus_duration_min": round(total_min, 3),
                       "observed_distance_m": round(observed_m, 2), "observed_duration_min": round(observed_min, 3),
                       "distance_coverage": round(observed_m / total_m, 4) if total_m else None,
                       "time_coverage": round(observed_min / total_min, 4) if total_min else None,
                       "observations": observed, "unobserved_reasons": reasons})
    return output
