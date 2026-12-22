"""Attach observed Seoul crowd evidence to an existing less_crowded route response."""

import asyncio
import os
import time
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from typing import Any

from api.services.route_crowding_score import SCORE_VERSION, ObservationKey, evaluate_candidates
from api.services.metro_station_access import access_points_for_candidate
from api.services.seoul_areas import SeoulArea, classify_areas, load_catalog, point_distance_m
from api.services.route_walk_population import evaluate_walk_population
from api.services.route_station_population import (
    DEFAULT_AREA_LOOKUP_BUDGET, DEFAULT_COLLECTION_TIMEOUT_S,
    PopulationCollectionBudgetExceeded, evaluate_walk_and_station_population,
)
from api.services.route_road_mapping import evaluate_bus_road_mapping
from api.services.route_crowding_v2 import evaluate_crowd_v2
from api.services.route_decision_budget import checkpoint

COMPARISON_NOTICE = "확인된 구간의 혼잡 정보를 비교했어요. 확인되지 않은 구간도 있어요."
UNAVAILABLE_NOTICE = "혼잡 비교 근거가 부족해 빠른 경로 순서로 안내해요."
MAX_COVERAGE_GAP = 0.2
MAX_EXTRA_MINUTES = 15
MAX_EXTRA_RATIO = 0.3
MAX_SAMPLES_PER_WALK = 80
MAX_AREA_LOOKUPS = 8


async def collect_walk_population_evidence(
    candidates: list[dict[str, Any]], *, provider: str,
) -> list[dict[str, Any]]:
    """Prepare STEP 05 evidence without changing the v1 route response or ranking.

    The existing Seoul service supplies its 60-second cache. This entry point is
    opt-in until the v2 response contract is implemented in a later step.
    """
    from api.services import seoul_crowd

    try:
        if not seoul_crowd.uses_real_crowd():
            return []
        return await evaluate_walk_population(
            candidates, seoul_crowd.get_service().get_area, provider=provider,
        )
    except Exception:
        return []


async def collect_walk_and_station_population_evidence(
    candidates: list[dict[str, Any]], *, provider: str,
    max_area_lookups: int = DEFAULT_AREA_LOOKUP_BUDGET,
    timeout_s: float = DEFAULT_COLLECTION_TIMEOUT_S,
    diagnostics: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Opt-in private v2 evidence; keep current v1 ranking and response intact."""
    from api.services import seoul_crowd

    try:
        if not seoul_crowd.uses_real_crowd():
            return [], []
        service = seoul_crowd.get_service()
        if diagnostics is not None and isinstance(getattr(service, "_provider", None), seoul_crowd.SeoulCityData):
            diagnostics["external_api_call_count"] = 0
        return await evaluate_walk_and_station_population(
            candidates, lambda area: service.get_area(
                area, cancel_orphaned_on_cancel=True, metrics=diagnostics,
            ), provider=provider,
            max_area_lookups=max_area_lookups, timeout_s=timeout_s, diagnostics=diagnostics,
        )
    except (PopulationCollectionBudgetExceeded, TimeoutError):
        raise
    except Exception:
        return [], []


async def collect_bus_road_mapping_evidence(
    candidates: list[dict[str, Any]], *, related_area_ids: tuple[str, ...] = (),
) -> list[dict[str, Any]]:
    """Opt-in diagnostic road geometry; never feeds v1 or v2 route scores."""
    from api.services import seoul_road_traffic

    try:
        if not seoul_road_traffic.uses_real_roads():
            return []
        return await evaluate_bus_road_mapping(
            candidates, seoul_road_traffic.get_service().get_area,
            related_area_ids=related_area_ids,
        )
    except Exception:
        return []


def _parse_iso_aware(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        return None
    return dt if dt.utcoffset() is not None else None


def _build_v2_crowd_decision(
    candidates: list[Mapping[str, Any]],
    citydata_decision: Mapping[str, Any] | None,
    *,
    evaluated_at: Any = None,
    is_mock: bool = False,
    withheld_reason: str | None = None,
) -> dict[str, Any]:
    """Compute the unified Alternative D crowd_decision without altering ops ranking."""
    from api.services.route_step47_multisource_selection import (
        build_crowd_decision_view,
        select_less_crowded_candidate,
    )

    kst = timezone(timedelta(hours=9))
    clock = _parse_iso_aware(evaluated_at) or datetime.now(kst)
    if withheld_reason is not None or is_mock:
        valid_ids = [
            c["candidate_id"] for c in candidates
            if isinstance(c, Mapping) and isinstance(c.get("candidate_id"), str)
        ]
        reason = withheld_reason or ("mock_route_unobserved" if is_mock else "observation_unavailable")
        return build_crowd_decision_view(
            {
                "selection_status": "withheld",
                "crowd_recommendation_mode": "insufficient_observation",
                "recommendation_level": "withheld",
                "selected_candidate_id": None,
                "fastest_candidate_id": valid_ids[0] if valid_ids else None,
                "selection_tier": None,
                "selection_basis": [],
                "feasible_cohort": valid_ids,
                "compared_ids": [],
                "uncompared_eligible_ids": valid_ids,
                "uncompared_reasons": {cid: reason for cid in valid_ids},
                "comparison_coverage": "none",
                "cohort_coverage_ratio": 0.0,
                "reason": reason,
                "limitations": ["관측 근거가 부족하거나 지원 범위 밖이라 혼잡 비교를 보류했습니다."],
            },
            is_mock=is_mock,
        )

    step45_dir = os.environ.get("ROUTE_STEP45_DATA_DIR") or None
    road_source_dir = os.environ.get("ROUTE_ROAD_SOURCE_DIR") or None
    public_data_dir = os.environ.get("ROUTE_PUBLIC_DATA_DIR") or None
    bus_flows = None
    if public_data_dir:
        checkpoint()
        try:
            from api.services.route_public_context import cached_public_flows
            _, bus = cached_public_flows(str(public_data_dir))
            bus_flows = bus if bus else None
        except Exception:
            bus_flows = None
    checkpoint()
    raw_rows = [dict(c) for c in candidates if isinstance(c, Mapping) and isinstance(c.get("candidate_id"), str)]
    try:
        from api.services.route_step49_kakao_adapter import enrich_candidates_for_selection
        enriched = enrich_candidates_for_selection(
            raw_rows, road_source_dir=road_source_dir, step45_dir=step45_dir,
        )
    except Exception:
        enriched = raw_rows
    checkpoint()
    staged = select_less_crowded_candidate(
        enriched,
        departure_at=clock,
        now=clock,
        citydata_decision=citydata_decision,
        bus_flows=bus_flows,
        step45_dir=step45_dir,
    )
    checkpoint()
    return build_crowd_decision_view(staged, is_mock=False)


async def collect_v2_comparison(
    candidates: list[dict[str, Any]], *, provider: str,
    max_area_lookups: int = DEFAULT_AREA_LOOKUP_BUDGET,
    timeout_s: float = DEFAULT_COLLECTION_TIMEOUT_S,
    include_road_diagnostics: bool = False,
    decision_deadline: float | None = None,
) -> dict[str, Any]:
    """Opt-in internal comparison only; does not alter A04/A05 or v1 ranking."""
    from api.services import seoul_crowd

    diagnostics: dict[str, Any] = {}
    def checkpoint() -> None:
        if decision_deadline is not None and time.monotonic() >= decision_deadline:
            raise TimeoutError("crowd_decision_budget_exhausted")
    try:
        checkpoint()
        if not seoul_crowd.uses_real_crowd():
            return evaluate_crowd_v2(candidates, [], [], evidence_kind="unknown")
        walk, station = await collect_walk_and_station_population_evidence(
            candidates, provider=provider, max_area_lookups=max_area_lookups,
            timeout_s=timeout_s, diagnostics=diagnostics,
        )
        checkpoint()
        road = []
        if include_road_diagnostics:
            related = tuple(dict.fromkeys(
                area.get("area_id") for item in (*walk, *station)
                for area in (*item.get("areas", []), *item.get("points", []))
                if isinstance(area.get("area_id"), str)
            ))
            road = await collect_bus_road_mapping_evidence(candidates, related_area_ids=related)
        result = evaluate_crowd_v2(candidates, walk, station, road, evidence_kind="observed")
        checkpoint()
        source_evidence = {}
        by_walk = {item["candidate_id"]: item for item in walk}
        by_station = {item["candidate_id"]: item for item in station}
        for candidate in candidates:
            checkpoint()
            code = candidate["candidate_id"]
            p = by_walk.get(code, {})
            s = by_station.get(code, {})
            source_evidence[code] = {
                "P": {"status": p.get("status", "unknown"), "areas": [
                    {key: area.get(key) for key in ("area_id", "source", "status", "level", "observed_at")}
                    for area in p.get("areas", [])]},
                "S": {"status": s.get("status", "unknown"), "deduplicated_count": s.get("deduplicated_count", 0),
                      "points": [{
                          **{key: point.get(key) for key in (
                              "station_id", "line", "area_id", "source", "status", "level", "observed_at",
                              "match_method", "role")},
                          **{key: point[key] for key in (
                              "area_ids", "level_range", "mapping_resolution", "loss_reason")
                              if key in point},
                      } for point in s.get("points", [])]},
            }
        from api.services.route_observation_comparison import compare_observed_segments, decide_observation_scope

        eval_dt = _parse_iso_aware(diagnostics.get("evaluated_at")) or datetime.now(timezone.utc)
        observed = compare_observed_segments([c["candidate_id"] for c in candidates], walk, station,
                                             now=eval_dt, evidence_kind="observed")
        checkpoint()
        decision = decide_observation_scope(candidates, observed)
        checkpoint()
        crowd_decision = _build_v2_crowd_decision(
            candidates, decision, evaluated_at=decision.get("evaluated_at"), is_mock=False,
        )
        checkpoint()
        return {**result, "collection_diagnostics": diagnostics, "source_evidence": source_evidence,
                "observation_decision": decision, "crowd_decision": crowd_decision}
    except PopulationCollectionBudgetExceeded:
        reason = "population_area_budget_exceeded"
    except TimeoutError:
        reason = "population_collection_timeout"
    except Exception:
        reason = "population_collection_failed"
        diagnostics["status"] = "failed"
    result = evaluate_crowd_v2(candidates, [], [], evidence_kind="unknown")
    return {**result, "reason": reason, "collection_diagnostics": diagnostics}


def v2_response_summary(comparison: Mapping[str, Any], *, decision_deadline: float | None = None) -> dict[str, Any]:
    """Project private v2 evidence into a geometry-free, persistable API summary."""
    candidates = comparison.get("candidates", [])
    ranked = comparison.get("ranked_comparable_candidate_ids", [])
    compared = comparison.get("crowd_comparison_status") == "compared"
    comparison_scope = ("all_candidates" if len(ranked) == len(candidates) else "comparable_subset") if compared else "none"
    assessed = {item["candidate_id"]: item for item in comparison.get("evaluations", [])}
    excluded_candidates = []
    for candidate in candidates:
        candidate_id = candidate.get("candidate_id")
        if not isinstance(candidate_id, str) or (compared and candidate_id in ranked):
            continue
        reasons = assessed.get(candidate_id, {}).get("reasons") or [comparison.get("reason", "observation_unavailable")]
        excluded_candidates.append({"candidate_id": candidate_id, "reasons": reasons})
    evaluations = []
    for item in comparison.get("evaluations", []):
        checkpoint()
        if decision_deadline is not None and time.monotonic() >= decision_deadline:
            raise TimeoutError("crowd_summary_budget_exhausted")
        candidate = next((candidate for candidate in comparison.get("candidates", [])
                          if candidate.get("candidate_id") == item["candidate_id"]), {})
        has_bus = any(leg.get("mode") == "bus" for leg in candidate.get("legs", []) if isinstance(leg, dict))
        evaluations.append({
            "candidate_id": item["candidate_id"],
            "status": "comparable" if comparison.get("crowd_comparison_status") == "compared" and item["eligible"] else "insufficient",
            "score": item["score"] if comparison.get("crowd_comparison_status") == "compared" else None,
            "components": item["components"], "coverage": item["coverage"],
            "reasons": item["reasons"],
            "coverage_scope": item.get("coverage_scope"),
            "first_access_walk_missing": item.get("first_access_walk_missing", False),
            "last_access_walk_missing": item.get("last_access_walk_missing", False),
            "signals": {**comparison.get("source_evidence", {}).get(item["candidate_id"], {}),
                        "R": {"status": "unknown" if has_bus else "not_applicable",
                              "score": None, "included_in_score": False}},
        })
    return {
        **({"observation_decision": comparison["observation_decision"]} if "observation_decision" in comparison else {}),
        **({"crowd_decision": comparison["crowd_decision"]} if "crowd_decision" in comparison else {}),
        "score_version": "crowd-v2",
        "crowd_comparison_status": comparison.get("crowd_comparison_status", "insufficient"),
        "recommended_candidate_id": comparison.get("recommended_candidate_id"),
        "ranked_comparable_candidate_ids": comparison.get("ranked_comparable_candidate_ids", []),
        "comparison_scope": comparison_scope,
        "excluded_candidates": excluded_candidates,
        "crowd_comparison_reason": comparison.get("reason"),
        "crowd_evidence_kind": comparison.get("evidence_kind", "unknown"),
        "crowd_collection_diagnostics": comparison.get("collection_diagnostics", {}),
        "candidate_evaluations": evaluations,
    }


def attach_v2_response(body: dict[str, Any], summary: Mapping[str, Any] | None) -> dict[str, Any]:
    """Keep default candidate order and attach only bounded per-candidate evidence."""
    if body.get("route_status") != "ready":
        return body
    summary = summary or v2_response_summary(evaluate_crowd_v2(body.get("route_candidates", []), [], []))
    by_id = {item["candidate_id"]: item for item in summary.get("candidate_evaluations", [])}
    candidates = [{**candidate, "crowd_evidence_v2": by_id.get(candidate.get("candidate_id"), {
        "status": "insufficient", "score": None, "R": None, "included_in_score": False,
    })} for candidate in body.get("route_candidates", [])]
    public = {key: value for key, value in summary.items() if key != "candidate_evaluations"}
    # A persisted weighted comparison has no independent observation decision.
    # Keep its evidence for diagnostics, but never promote its score to a route proposal.
    decision = public.get("observation_decision") or {
        "scope": "withheld", "candidate_id": None, "eligible_ids": [], "costs": {}, "signals": {}, "pairs": [],
        "message": {"population_collection_timeout": "혼잡 조회 시간이 초과됐어요.",
                    "population_area_budget_exceeded": "조회 구역 한도를 넘어 추천을 보류했어요.",
                    "population_collection_failed": "혼잡 자료 조회에 실패했어요."}.get(
                        public.get("crowd_comparison_reason"), "신선한 혼잡 비교 근거가 부족해요.")}
    for candidate in candidates:
        candidate["crowd_evidence_v2"] = {**candidate["crowd_evidence_v2"], "score": None}
    region_code = (body.get("coverage") or {}).get("region_code") if isinstance(body.get("coverage"), Mapping) else None
    comp_reason = public.get("crowd_comparison_reason")
    guard_reasons = {
        "insufficient_sync_time",
        "population_area_budget_exceeded",
        "population_collection_timeout",
        "population_collection_failed",
        "unsupported_region",
    }
    if body.get("is_mock") is True:
        crowd_decision = _build_v2_crowd_decision(candidates, None, is_mock=True)
    elif region_code is not None and region_code != "SEOUL":
        crowd_decision = _build_v2_crowd_decision(candidates, None, withheld_reason="unsupported_region")
    elif comp_reason in guard_reasons and "observation_decision" not in public:
        crowd_decision = _build_v2_crowd_decision(candidates, None, withheld_reason=str(comp_reason))
    elif isinstance(public.get("crowd_decision"), Mapping):
        crowd_decision = dict(public["crowd_decision"])
    else:
        crowd_decision = _build_v2_crowd_decision(
            candidates,
            decision,
            evaluated_at=decision.get("evaluated_at") or body.get("queried_at"),
            is_mock=False,
        )
    return {**body, **public, "observation_decision": decision, "crowd_decision": crowd_decision,
            "crowd_comparison_reason": decision["scope"] if "observation_decision" in public else public.get("crowd_comparison_reason"), "excluded_candidates": [
                {"candidate_id": cid, "reasons": ["excessive_detour"]}
                for cid, cost in decision["costs"].items() if not cost["within_detour"]],
            "recommended_candidate_id": decision["candidate_id"],
            "ranked_comparable_candidate_ids": [], "comparison_scope": "none",
            "crowd_comparison_status": "compared" if decision["candidate_id"] else "insufficient",
            "route_candidates": candidates}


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
    readings = await asyncio.gather(*(service.get_area(area) for area in unique_areas.values()))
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
        values = await asyncio.gather(*(service.get_area(area) for area in area_by_code.values()))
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
