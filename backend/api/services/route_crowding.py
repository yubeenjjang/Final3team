"""Attach observed Seoul crowd evidence to an existing less_crowded route response."""

import asyncio
from collections.abc import Mapping
from typing import Any

from api.services.route_crowding_score import SCORE_VERSION, ObservationKey, evaluate_candidates
from api.services.metro_station_access import access_points_for_candidate
from api.services.seoul_areas import SeoulArea, classify_areas, load_catalog, point_distance_m

COMPARISON_NOTICE = "확인된 구간의 혼잡 정보를 비교했어요. 확인되지 않은 구간도 있어요."
UNAVAILABLE_NOTICE = "혼잡 비교 근거가 부족해 빠른 경로 순서로 안내해요."
MAX_COVERAGE_GAP = 0.2
MAX_EXTRA_MINUTES = 15
MAX_EXTRA_RATIO = 0.3
MAX_SAMPLES_PER_WALK = 80
MAX_AREA_LOOKUPS = 8


def _walk_area(leg: Mapping[str, Any], areas: tuple[SeoulArea, ...]) -> SeoulArea | None:
    path = leg.get("path")
    if not isinstance(path, list) or len(path) < 2:
        return None
    samples: list[tuple[float, float]] = []
    for start, end in zip(path, path[1:]):
        if not (isinstance(start, list) and isinstance(end, list) and len(start) == len(end) == 2
                and all(isinstance(value, (int, float)) for value in (*start, *end))):
            return None
        length = point_distance_m(start[0], start[1], end[0], end[1])
        steps = max(1, int(length / 50) + 1)
        if len(samples) + steps + 1 > MAX_SAMPLES_PER_WALK:
            return None
        samples.extend((start[0] + (end[0] - start[0]) * i / steps,
                        start[1] + (end[1] - start[1]) * i / steps) for i in range(steps))
    samples.append((path[-1][0], path[-1][1]))
    first = classify_areas(*samples[0], areas).auto_areas
    if len(first) != 1:
        return None
    area = first[0]
    for lat, lng in samples[1:]:
        if classify_areas(lat, lng, (area,)).auto_areas != (area,):
            return None
    return area


async def _observations(candidates: list[dict[str, Any]]) -> dict[ObservationKey, dict[str, Any]]:
    # Import here so pure comparison tests do not initialize live providers.
    from api.services import seoul_crowd

    if not seoul_crowd.uses_real_crowd():
        return {}
    catalog = load_catalog()
    targets: list[tuple[str, int, SeoulArea]] = []
    for candidate in candidates:
        for index, leg in enumerate(candidate.get("legs") or []):
            if isinstance(leg, dict) and leg.get("mode") == "walk":
                area = _walk_area(leg, catalog.areas)
                if area is not None:
                    targets.append((candidate["candidate_id"], index, area))
    unique_areas = {area.code: area for _, _, area in targets}
    if len(unique_areas) > MAX_AREA_LOOKUPS:
        return {}
    service = seoul_crowd.get_service()
    readings = await asyncio.gather(*(service._area_result(area, 0.0) for area in unique_areas.values()))
    by_code = dict(zip(unique_areas, readings, strict=True))
    result = {}
    for candidate_id, index, area in targets:
        reading = by_code[area.code]
        result[(candidate_id, index, "population")] = {
            "status": "available" if reading.status == "ok" else reading.status,
            "match_status": "unique", "source": "seoul_citydata", "target_id": area.code,
            "level": reading.data.congest_level if reading.data is not None else None,
            "observed_at": reading.data.observed_at.isoformat() if reading.data is not None else None,
            "is_mock": False,
        }
    return result


async def _metro_access_evidence(
    candidates: list[dict[str, Any]], observations: Mapping[ObservationKey, Mapping[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    """Show station-area evidence separately; never add it to the route score."""
    from api.services import seoul_crowd

    catalog = load_catalog()
    by_candidate = {candidate["candidate_id"]: access_points_for_candidate(candidate) for candidate in candidates}
    area_by_code = {}
    for points in by_candidate.values():
        for point in points:
            if point["status"] != "matched":
                continue
            matched = classify_areas(point["lat"], point["lng"], catalog.areas).auto_areas
            if len(matched) == 1:
                area_by_code[matched[0].code] = matched[0]
                point["surrounding_area_code"] = matched[0].code
            else:
                point["surrounding_area_code"] = None
    readings = {}
    if seoul_crowd.uses_real_crowd() and len(area_by_code) <= MAX_AREA_LOOKUPS:
        service = seoul_crowd.get_service()
        values = await asyncio.gather(*(service._area_result(area, 0.0) for area in area_by_code.values()))
        readings = dict(zip(area_by_code, values, strict=True))
    for candidate_id, points in by_candidate.items():
        walk_area_codes = {item.get("target_id") for key, item in observations.items()
                           if key[0] == candidate_id and key[2] == "population" and item.get("status") == "available"}
        for point in points:
            area_code = point.get("surrounding_area_code")
            point["already_counted_in_walk"] = bool(area_code and area_code in walk_area_codes)
            point["included_in_score"] = False
            reading = readings.get(area_code)
            point["surrounding_population"] = {
                "status": reading.status if reading is not None else "unavailable",
                "level": reading.data.congest_level if reading is not None and reading.data is not None else None,
                "observed_at": reading.data.observed_at.isoformat() if reading is not None and reading.data is not None else None,
                "source": "seoul_citydata" if reading is not None else None,
            }
    return by_candidate


def _attach_access(
    body: dict[str, Any], access: Mapping[str, list[dict[str, Any]]],
) -> dict[str, Any]:
    result = dict(body)
    result["route_candidates"] = [
        {**candidate, "crowd_evidence": {**candidate["crowd_evidence"],
                                          "metro_access": access.get(candidate["candidate_id"], [])}}
        for candidate in body["route_candidates"]
    ]
    return result


def apply_comparison(
    body: dict[str, Any], observations: Mapping[ObservationKey, Mapping[str, Any]],
) -> dict[str, Any]:
    """Reorder only comparable slots; retain all other candidates in fastest order."""
    candidates = body.get("route_candidates")
    if body.get("route_status") != "ready" or body.get("route_preference") != "less_crowded" or not isinstance(candidates, list):
        return body
    scored = evaluate_candidates(candidates, observations)
    eligible = [index for index, candidate in enumerate(scored)
                if candidate["crowd_evidence"]["status"] == "comparable"]
    comparable = len(eligible) >= 2
    if comparable:
        coverage = [scored[index]["crowd_evidence"]["coverage"] for index in eligible]
        comparable = max(coverage) - min(coverage) <= MAX_COVERAGE_GAP
    if comparable:
        fastest = min(scored[index]["duration_min"] for index in eligible)
        comparable = all(scored[index]["duration_min"] - fastest <= MAX_EXTRA_MINUTES
                         and scored[index]["duration_min"] <= fastest * (1 + MAX_EXTRA_RATIO)
                         for index in eligible)
    output = dict(body)
    if comparable:
        ordered = sorted((scored[index] for index in eligible),
                         key=lambda candidate: (-candidate["crowd_evidence"]["score"], candidate["duration_min"]))
        for index, candidate in zip(eligible, ordered, strict=True):
            scored[index] = candidate
    output["route_candidates"] = scored
    output["crowd_comparison_status"] = "compared" if comparable else "insufficient"
    output["score_version"] = SCORE_VERSION if comparable else None
    output["notices"] = [*body.get("notices", []), COMPARISON_NOTICE if comparable else UNAVAILABLE_NOTICE]
    return output


async def enrich_route_response(
    body: dict[str, Any], live_candidates: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    if body.get("route_status") != "ready" or body.get("route_preference") != "less_crowded":
        return body
    if body.get("coverage", {}).get("region_code") != "SEOUL":
        return apply_comparison(body, {})
    candidates = live_candidates or body.get("route_candidates", [])
    try:
        observations = await _observations(candidates)
    except Exception:
        observations = {}
    try:
        compared = apply_comparison(body, observations)
    except Exception:
        return {**body, "crowd_comparison_status": "insufficient", "score_version": None,
                "notices": [*body.get("notices", []), UNAVAILABLE_NOTICE]}
    try:
        access = await _metro_access_evidence(candidates, observations)
        return _attach_access(compared, access)
    except Exception:
        return compared
