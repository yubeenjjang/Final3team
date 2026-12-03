"""Synthetic STEP 07 road geometry diagnostics; zero live API calls."""

import asyncio
from datetime import datetime, timedelta, timezone

from api.services.route_road_mapping import evaluate_bus_road_mapping
from api.services.seoul_areas import SeoulArea, SeoulAreaCatalog

NOW = datetime(2026, 12, 2, 12, tzinfo=timezone.utc)
RING = [[37.49, 126.98], [37.49, 127.04], [37.51, 127.04], [37.51, 126.98], [37.49, 126.98]]
CATALOG = SeoulAreaCatalog((SeoulArea("A", "A", [[RING]]),), "synthetic")


def link(code, start=126.99, end=127.0, lat=37.5, level="서행"):
    return {"type": "Feature", "geometry": {"type": "LineString", "coordinates": [[start, lat], [end, lat]]},
            "properties": {"link_id": code, "congest_level": level, "source": "seoul_citydata"}}


def bus(start=126.99, end=127.0, lat=37.5):
    return {"mode": "bus", "path": [[lat, start], [lat, end]]}


def reading(*features, age=0, status="ok"):
    return {"status": status, "observed_at": (NOW - timedelta(minutes=age)).isoformat(), "features": list(features)}


def run(routes, response, *, related=()):
    calls = []
    async def fetch(code):
        calls.append(code)
        if isinstance(response, Exception):
            raise response
        return response
    result = asyncio.run(evaluate_bus_road_mapping(routes, fetch, catalog=CATALOG,
                                                   related_area_ids=related, now=NOW))
    return result, calls


def test_same_direction_tmap_and_kakao_geometry_candidate_not_score():
    routes = [{"candidate_id": provider, "legs": [bus()]} for provider in ("tmap", "kakao")]
    result, calls = run(routes, reading(link("10")))
    assert calls == ["A"]
    for item in result:
        assert item["geometry_candidate_ratio"] > 0.95
        assert item["R"] is None and item["included_in_score"] is False
        assert item["legs"][0]["links"][0]["link_id"] == "10"
        assert item["legs"][0]["links"][0]["IDX"] == "서행"
        assert item["legs"][0]["links"][0]["minimum_window_overlap"] >= 0.7


def test_opposite_direction_rejected_even_if_near():
    item = run([{"candidate_id": "c", "legs": [bus()]}], reading(link("10", 127.0, 126.99)))[0][0]
    assert item["nearby_link_length_m"] > 0
    assert item["geometry_candidate_length_m"] == 0
    assert item["unmapped_reasons"]["opposite_direction"] > 0


def test_parallel_road_and_crossing_are_ambiguous():
    parallel = link("11", lat=37.50008)
    item = run([{"candidate_id": "c", "legs": [bus()]}], reading(link("10"), parallel))[0][0]
    assert item["geometry_candidate_length_m"] == 0
    assert item["unmapped_reasons"]["multiple_or_parallel_links"] > 0
    crossing = {"type": "Feature", "geometry": {"type": "LineString",
                "coordinates": [[126.995, 37.498], [126.995, 37.502]]},
                "properties": {"link_id": "12", "congest_level": "정체"}}
    cross = run([{"candidate_id": "x", "legs": [bus()]}], reading(link("10"), crossing))[0][0]
    assert cross["unmapped_reasons"]["multiple_or_parallel_links"] > 0
    assert cross["geometry_candidate_length_m"] < cross["bus_length_m"]


def test_partial_match_and_continuity_window():
    item = run([{"candidate_id": "c", "legs": [bus()]}], reading(link("10", 126.99, 126.995)))[0][0]
    assert 0 < item["geometry_candidate_length_m"] < item["bus_length_m"]
    assert item["geometry_candidate_ratio"] < 0.6
    short = run([{"candidate_id": "s", "legs": [bus()]}],
                reading(link("10", 126.99, 126.991), link("11", 126.991, 126.992)))[0][0]
    assert short["geometry_candidate_length_m"] == 0
    assert short["unmapped_reasons"]["insufficient_continuous_overlap"] > 0


def test_repeated_link_and_duplicate_bus_legs_never_overcount():
    route = {"candidate_id": "c", "legs": [bus(), bus()]}
    item = run([route], reading(link("10"), link("10")))[0][0]
    assert item["geometry_candidate_length_m"] <= item["bus_length_m"]
    assert len(item["legs"][0]["links"]) == 1


def test_grade_separation_remains_unverified():
    item = run([{"candidate_id": "c", "legs": [bus()]}], reading(link("10")))[0][0]
    assert item["mapping_uncertainty"] == "grade_and_link_identity_unverified"
    assert item["status"] == "unknown"
    assert item["legs"][0]["status"] == "unknown"


def test_missing_geometry_outside_area_and_no_bus():
    routes = [{"candidate_id": "missing", "legs": [{"mode": "bus", "path": []}]},
              {"candidate_id": "outside", "legs": [bus(127.05, 127.06)]},
              {"candidate_id": "walk", "legs": [{"mode": "walk"}]}]
    result, calls = run(routes, reading(link("10")))
    assert calls == []
    assert result[0]["legs"][0]["reason"] == "missing_bus_geometry"
    assert result[1]["geometry_candidate_length_m"] == 0
    assert result[2]["status"] == "not_applicable"


def test_stale_future_and_fetch_failure_are_not_candidates():
    route = [{"candidate_id": "c", "legs": [bus()]}]
    for response in (reading(link("10"), age=16), reading(link("10"), age=-1), RuntimeError("offline")):
        item = run(route, response)[0][0]
        assert item["geometry_candidate_length_m"] == 0
        assert item["R"] is None
    fresh = run(route, reading(link("10"), age=15))[0][0]
    assert fresh["geometry_candidate_length_m"] > 0


def test_bus_areas_prioritized_over_related_population_areas():
    item, calls = run([{"candidate_id": "c", "legs": [bus()]}], reading(link("10")), related=("A",))
    assert calls == ["A"]
    assert item[0]["selected_area_ids"] == ["A"]
