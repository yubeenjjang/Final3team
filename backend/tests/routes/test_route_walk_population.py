"""Synthetic, network-free STEP 05 geometry and evidence checks."""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from api.services.route_walk_population import evaluate_walk_population, map_walk_leg
from api.services.seoul_areas import SeoulArea, SeoulAreaCatalog, point_distance_m

NOW = datetime(2026, 12, 2, 12, tzinfo=timezone.utc)


def square(west, east, south=-0.01, north=0.01):
    return [[south, west], [south, east], [north, east], [north, west], [south, west]]


def catalog(*areas):
    return SeoulAreaCatalog(tuple(areas), "synthetic")


def area(code, *rings):
    return SeoulArea(code, code, [[list(ring) for ring in rings]])


def walk(west, east, minutes, lat=0):
    return {"mode": "walk", "duration_min": minutes, "path": [[lat, west], [lat, east]]}


def reading(level="보통", age=0, status="ok"):
    return SimpleNamespace(status=status, data=SimpleNamespace(congest_level=level, observed_at=NOW - timedelta(minutes=age)))


def evaluate(candidates, coverage, provider="tmap", observations=None):
    calls = []

    async def get_area(target):
        calls.append(target.code)
        value = (observations or {}).get(target.code, reading())
        if isinstance(value, Exception):
            raise value
        return value

    result = asyncio.run(evaluate_walk_population(candidates, get_area, provider=provider, catalog=coverage, now=NOW))
    return result, calls


def test_single_area_and_per_leg_time_weighting():
    coverage = catalog(area("A", square(0, 0.02)))
    candidates = [{"candidate_id": "c", "legs": [walk(0.002, 0.008, 12), walk(0.003, 0.009, 3)]}]
    result, calls = evaluate(candidates, coverage, observations={"A": reading("붐빔")})
    item = result[0]
    assert calls == ["A"]
    assert item["status"] == "available"
    assert item["observed_walk_minutes"] == 15
    assert item["time_coverage"] == 1
    assert item["p_partial_score"] == 100


def test_multiple_areas_partial_geometry_and_time():
    coverage = catalog(area("A", square(0, 0.01)), area("B", square(0.01, 0.02)))
    candidates = [{"candidate_id": "c", "legs": [walk(0.005, 0.025, 20)]}]
    item = evaluate(candidates, coverage, observations={"A": reading("여유"), "B": reading("붐빔")})[0][0]
    assert abs(item["time_coverage"] - 0.75) < 0.001
    assert abs(item["distance_coverage"] - 0.75) < 0.001
    assert item["observed_walk_minutes"] == 15
    assert abs(item["p_partial_score"] - 66.67) < 0.01
    assert item["legs"][0]["unmapped_distance_m"] > 0


def test_hole_and_overlap_are_not_double_counted():
    a = area("A", square(0, 0.02), square(0.008, 0.012, -0.002, 0.002))
    b = area("B", square(0.015, 0.025))
    leg = map_walk_leg(walk(0.005, 0.025, 10), catalog(a, b))
    assert abs(sum(leg["area_distance_m"].values()) / leg["distance_m"] - 0.55) < 0.002
    assert leg["unmapped_distance_m"] > 0


def test_boundary_line_is_not_assigned():
    coverage = catalog(area("A", square(0, 0.01)), area("B", square(0.01, 0.02)))
    leg = map_walk_leg({"mode": "walk", "duration_min": 5, "path": [[0, 0.01], [0.005, 0.01]]}, coverage)
    assert leg["area_distance_m"] == {}


def test_different_leg_speeds_determine_partial_score():
    coverage = catalog(area("A", square(0, 0.01)), area("B", square(0.01, 0.02)))
    candidate = {"candidate_id": "c", "legs": [walk(0.002, 0.008, 20), walk(0.012, 0.018, 2)]}
    item = evaluate([candidate], coverage, observations={"A": reading("붐빔"), "B": reading("여유")})[0][0]
    assert item["p_partial_score"] == 90.91


def test_outside_missing_geometry_and_kakao_access_walks():
    coverage = catalog(area("A", square(0, 0.01)))
    candidates = [
        {"candidate_id": "outside", "legs": [walk(0.03, 0.04, 4)]},
        {"candidate_id": "missing", "legs": [{"mode": "walk", "duration_min": 5, "path": []}]},
        {"candidate_id": "access", "legs": [{"mode": "subway"}, walk(0.001, 0.005, 3), {"mode": "bus"}]},
    ]
    outside, missing, access = evaluate(candidates, coverage, provider="kakao")[0]
    assert outside["status"] == "unsupported" and outside["p_partial_score"] is None
    assert missing["status"] == "unknown" and missing["distance_coverage"] is None
    assert access["first_access_walk_missing"] and access["last_access_walk_missing"]
    assert access["whole_route_coverage_known"] is False
    assert access["p_partial_score"] == 33.33


def test_stale_failure_and_deduplication():
    coverage = catalog(area("A", square(0, 0.01)), area("B", square(0.01, 0.02)))
    candidates = [{"candidate_id": "one", "legs": [walk(0.002, 0.008, 5), walk(0.012, 0.018, 5)]},
                  {"candidate_id": "two", "legs": [walk(0.002, 0.008, 5)]}]
    items, calls = evaluate(candidates, coverage, observations={"A": reading(age=46), "B": RuntimeError("offline")})
    assert sorted(calls) == ["A", "B"]
    assert items[0]["status"] == "stale" and items[0]["p_partial_score"] is None
    assert items[1]["time_coverage"] == 0
    assert items[0]["areas"][0]["status"] == "stale"
    assert items[0]["areas"][1]["status"] == "unknown"


def test_real_catalog_has_121_official_areas():
    from api.services.seoul_areas import load_catalog
    assert len(load_catalog().areas) == 121
