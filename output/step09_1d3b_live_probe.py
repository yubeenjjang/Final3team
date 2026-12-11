"""One-shot, aggregate-only STEP 09-1D-3-B probe. Never persist route geometry."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
from collections import Counter
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from api.providers.kakao import KakaoClient
from api.providers.route_base import KST, RouteQuery
from api.providers.seoul_citydata import SeoulCityData
from api.services.metro_station_access import load_stations
from api.services.route_crowding_v2 import evaluate_crowd_v2
from api.services.route_station_population import (
    _station_points, _target_area_codes, evaluate_station_population,
    evaluate_walk_and_station_population,
)
from api.services.route_walk_population import evaluate_walk_population
from api.services.seoul_areas import load_catalog
from api.services.seoul_crowd import SeoulCrowdService

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "output"
SAMPLES = {
    1: ("Gangnam Station to Jamsil Station", (37.49799, 127.027912), (37.513262, 127.100159)),
    2: ("Gwanghwamun Square to Hongik University Station", (37.5734095, 126.9769211),
        (37.55679, 126.923708)),
}


def _load_keys() -> None:
    for line in (ROOT / ".env").read_text(encoding="utf-8-sig").splitlines():
        if line.startswith(("KAKAO_REST_API_KEY=", "SEOUL_OPEN_API_KEY=")):
            name, value = line.split("=", 1)
            os.environ[name] = value.strip().strip('"').strip("'")
    if not os.environ.get("KAKAO_REST_API_KEY") or not os.environ.get("SEOUL_OPEN_API_KEY"):
        raise RuntimeError("required_api_key_missing")
    os.environ["KAKAO_ACCESS_WALK_ENABLED"] = "false"
    os.environ["CROWD_QUOTA_FILE"] = str(OUTPUT / ".step09_1d3b_crowd_quota.json")
    os.environ["CROWD_SEOUL_DAILY_LIMIT"] = "16"


def _rates(item: dict) -> dict:
    keys = ("status", "provided_walk_distance_m", "provided_walk_minutes", "observed_walk_distance_m",
            "observed_walk_minutes", "distance_coverage", "time_coverage", "p_partial_score",
            "first_access_walk_missing", "last_access_walk_missing", "whole_route_coverage_known",
            "loss_distance_m", "loss_minutes", "mapping_balance_error_m", "unquantified_missing_walk_count")
    return {key: item.get(key) for key in keys}


def _station(item: dict) -> dict:
    keys = ("status", "target_point_count", "station_match_count", "station_match_failure_count",
            "population_observation_rate", "fresh_observation_count", "scored_point_count",
            "s_partial_score", "observation_loss_point_count", "proxy_master_area_difference_count")
    return {key: item.get(key) for key in keys}


async def _measure(candidates: list[dict], report: dict) -> None:
    catalog = load_catalog()
    stations = load_stations()
    now = datetime.now(KST)

    async def all_fresh(_area):
        return SimpleNamespace(status="ok", data=SimpleNamespace(congest_level="보통", observed_at=now))

    upper_walk = await evaluate_walk_population(candidates, all_fresh, provider="kakao", catalog=catalog, now=now)
    upper_station = await evaluate_station_population(candidates, all_fresh, provider="kakao",
                                                     walk_evidence=upper_walk, catalog=catalog,
                                                     stations=stations, now=now)
    upper_comparison = evaluate_crowd_v2(candidates, upper_walk, upper_station, evidence_kind="synthetic")
    walk_codes, station_codes = _target_area_codes(candidates, "kakao", catalog, stations)
    target_codes = walk_codes | station_codes
    candidate_areas = {}
    for candidate, walk, station in zip(candidates, upper_walk, upper_station, strict=True):
        areas = {item["area_id"] for item in walk.get("areas", []) if item.get("area_id")}
        areas.update(point["area_id"] for point in station.get("points", []) if point.get("area_id"))
        candidate_areas[candidate["candidate_id"]] = areas
        report["candidates"].append({
            "id": candidate["candidate_id"], "duration_min": candidate.get("duration_min"),
            "transfers": candidate.get("transfers"),
            "modes": [leg.get("mode") for leg in candidate.get("legs", [])],
            "walk_scope": candidate.get("walk_m_scope"),
            "geometric_upper_P": _rates(walk), "geometric_upper_S": _station(station),
            "area_codes": sorted(areas),
        })
    common = set.intersection(*candidate_areas.values()) if candidate_areas else set()
    report["area_diagnostics"] = {
        "target_area_count": len(target_codes), "target_area_codes": sorted(target_codes),
        "common_candidate_area_codes": sorted(common),
        "unique_candidate_area_codes": {code: sorted(areas - set.union(*(other for name, other in candidate_areas.items()
                                                       if name != code)) if len(candidate_areas) > 1 else areas)
                                        for code, areas in candidate_areas.items()},
    }
    report["all_fresh_upper_comparison"] = {
        "status": upper_comparison["crowd_comparison_status"], "reason": upper_comparison["reason"],
        "eligible_count": sum(item["eligible"] for item in upper_comparison["evaluations"]),
        "candidate_reasons": {item["candidate_id"]: item["reasons"] for item in upper_comparison["evaluations"]},
    }
    report["actual_fresh_status"] = "not_queried"
    for item in report["candidates"]:
        item["fresh_P"] = None
        item["fresh_S"] = None
    if len(target_codes) > 8:
        report["citydata_decision"] = "skip_budget_exceeded"
        return
    if upper_comparison["crowd_comparison_status"] != "compared":
        report["citydata_decision"] = "skip_geometrically_impossible"
        return

    service = SeoulCrowdService(SeoulCityData())
    calls = Counter()

    async def get_area(area):
        metrics = {"external_api_call_count": 0}
        reading = await service.get_area(area, metrics=metrics)
        calls["seoul_citydata"] += metrics["external_api_call_count"] or 0
        return reading

    diagnostics = {}
    try:
        walk, station = await evaluate_walk_and_station_population(
            candidates, get_area, provider="kakao", catalog=catalog, stations=stations, now=now,
            max_area_lookups=8, timeout_s=20.0, diagnostics=diagnostics,
        )
        result = evaluate_crowd_v2(candidates, walk, station, evidence_kind="observed")
        by_walk = {item["candidate_id"]: item for item in walk}
        by_station = {item["candidate_id"]: item for item in station}
        for item in report["candidates"]:
            code = item["id"]
            item["fresh_P"] = _rates(by_walk[code])
            item["fresh_S"] = _station(by_station[code])
        report["actual_comparison"] = {
            "status": result["crowd_comparison_status"], "reason": result["reason"],
            "recommended_candidate_id": result["recommended_candidate_id"],
            "ranked_comparable_candidate_ids": result["ranked_comparable_candidate_ids"],
            "evaluations": [{key: item.get(key) for key in ("candidate_id", "eligible", "reasons", "coverage", "components", "score")}
                            for item in result["evaluations"]],
        }
        report["citydata_decision"] = "queried"
        report["actual_fresh_status"] = "queried"
    except Exception as error:
        report["citydata_decision"] = f"collection_error_{type(error).__name__}"
    report["api_calls"]["seoul_citydata"] = calls["seoul_citydata"]
    report["collection_diagnostics"] = {key: value for key, value in diagnostics.items()
                                        if key in ("status", "target_area_count", "area_lookup_count", "cache_hit_count")}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("sample", type=int, choices=(1, 2))
    sample = parser.parse_args().sample
    _load_keys()
    result_path = OUTPUT / f"step09_1d3b_sample{sample}_result.json"
    marker_path = OUTPUT / f".step09_1d3b_sample{sample}_attempted"
    if result_path.exists() or marker_path.exists():
        raise SystemExit("duplicate_probe_disabled")
    # Persist only the attempt flag before the HTTP request. Never retry.
    marker_path.write_text(datetime.now(KST).isoformat(), encoding="utf-8")
    label, origin, destination = SAMPLES[sample]
    report = {"sample": sample, "public_place_pair": label, "status": "started",
              "candidate_selection": "all_provider_candidates_before_citydata", "api_calls": {"kakao_publictraffic": 0, "seoul_citydata": 0},
              "candidates": [], "external_response_saved": False}
    try:
        report["api_calls"]["kakao_publictraffic"] = 1
        routes = KakaoClient().query(RouteQuery(origin, destination)).candidates
        report["candidate_count"] = len(routes)
        asyncio.run(_measure(routes, report))
        report["status"] = "complete"
    except Exception as error:
        report["status"] = f"failed_{type(error).__name__}"
    result_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({key: report.get(key) for key in ("sample", "status", "candidate_count", "citydata_decision", "api_calls")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
