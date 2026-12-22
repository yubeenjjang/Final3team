"""STEP 06 synthetic station surroundings checks; no network or provider calls."""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from api.services.route_station_population import (
    evaluate_station_population, evaluate_walk_and_station_population,
)
from api.services.metro_station_access import match_station
from api.services.seoul_areas import SeoulArea, SeoulAreaCatalog
from api.services.seoul_areas import load_catalog
from api.services.metro_station_access import load_stations
from api.services.route_station_population import _area_decision, _nested_overlap_codes

NOW = datetime(2026, 12, 2, 12, tzinfo=timezone.utc)


def area(code, west, east):
    ring = [[37.49, west], [37.49, east], [37.51, east], [37.51, west], [37.49, west]]
    return SeoulArea(code, code, [[ring]])


CATALOG = SeoulAreaCatalog((area("A", 126.98, 127.00), area("B", 127.00, 127.02)), "synthetic")
STATIONS = (
    {"station_id": "s1", "name": "가역", "line": "1호선", "lat": 37.5, "lng": 126.99},
    {"station_id": "s2", "name": "나역", "line": "1호선", "lat": 37.5, "lng": 127.01},
    {"station_id": "s3", "name": "나역", "line": "2호선", "lat": 37.5, "lng": 127.01},
    {"station_id": "s4", "name": "다역", "line": "2호선", "lat": 37.5, "lng": 126.992},
)


def leg(start, end, line="1호선", *, coordinates=True):
    stops = []
    for station in (start, end):
        stop = {"name": station["name"]}
        if coordinates:
            stop.update(lat=station["lat"], lng=station["lng"])
        stops.append(stop)
    return {"mode": "subway", "line": line, "stops": stops,
            "path": [[start["lat"], start["lng"]], [end["lat"], end["lng"]]]}


def reading(level="보통", age=0, status="ok"):
    return SimpleNamespace(status=status, data=SimpleNamespace(congest_level=level, observed_at=NOW - timedelta(minutes=age)))


def run(candidates, *, provider="tmap", observations=None, walk=()):
    calls = []

    async def fetch(target):
        calls.append(target.code)
        value = (observations or {}).get(target.code, reading())
        if isinstance(value, Exception):
            raise value
        return value

    result = asyncio.run(evaluate_station_population(candidates, fetch, provider=provider,
                                                     walk_evidence=walk, catalog=CATALOG,
                                                     stations=STATIONS, now=NOW))
    return result, calls


def test_tmap_board_alight_counts_rates_and_equal_weight_score():
    route = {"candidate_id": "c", "legs": [leg(STATIONS[0], STATIONS[1])]}
    item, calls = run([route], observations={"A": reading("여유"), "B": reading("붐빔")})
    item = item[0]
    assert sorted(calls) == ["A", "B"]
    assert (item["target_point_count"], item["station_match_count"], item["fresh_observation_count"]) == (2, 2, 2)
    assert item["station_match_rate"] == item["population_observation_rate"] == 1
    assert item["s_partial_score"] == 50
    assert all(point["match_method"] == "provided_stop_coordinates" for point in item["points"])


def test_kakao_path_endpoints_are_explicit_proxies():
    route = {"candidate_id": "c", "legs": [leg(STATIONS[0], STATIONS[1], coordinates=False)]}
    item = run([route], provider="kakao")[0][0]
    assert item["station_match_count"] == 2
    assert all(point["match_method"] == "path_endpoint" and point["coordinate_is_proxy"] for point in item["points"])
    route["legs"][0]["path"] = []
    missing = run([route], provider="kakao")[0][0]
    assert missing["station_match_count"] == 0
    assert all(point["reason"] == "missing_path_endpoint" for point in missing["points"])
    assert missing["station_match_failure_reason_count"]["missing_path_endpoint"] == 2
    assert missing["observation_loss_point_count"]["station_match_failed"] == 2


def test_transfer_board_alight_and_same_station_observation_dedup():
    route = {"candidate_id": "c", "legs": [leg(STATIONS[0], STATIONS[1]), leg(STATIONS[2], STATIONS[3], "2호선")]}
    item = run([route], observations={"A": reading("여유"), "B": reading("붐빔")})[0][0]
    assert item["target_point_count"] == item["station_match_count"] == 4
    assert item["fresh_observation_count"] == 4
    assert item["deduplicated_count"] == 0  # transfer lines identify distinct observations
    assert item["scored_point_count"] == 4
    duplicate = {"candidate_id": "d", "legs": [leg(STATIONS[0], STATIONS[1]), leg(STATIONS[0], STATIONS[1])]}
    second = run([duplicate])[0][0]
    assert second["deduplicated_count"] == 2 and second["scored_point_count"] == 2
    assert [p["status"] for p in second["points"]].count("deduplicated") == 2


def test_ambiguous_name_line_mismatch_and_missing_coordinates():
    duplicate_name = STATIONS + ({**STATIONS[0], "station_id": "s1b"},)
    candidate = {"candidate_id": "c", "legs": [leg(STATIONS[0], STATIONS[1])]}
    async def fake(_):
        return reading()
    ambiguous = asyncio.run(evaluate_station_population([candidate], fake, provider="tmap",
                                                         catalog=CATALOG, stations=duplicate_name, now=NOW))[0]
    assert ambiguous["station_match_count"] == 1
    assert ambiguous["points"][0]["reason"] == "multiple_station_matches"
    assert ambiguous["station_match_failure_reason_count"]["multiple_station_matches"] == 1
    candidate["legs"][0]["line"] = "3호선"
    mismatch = run([candidate])[0][0]
    assert mismatch["station_match_count"] == 0 and mismatch["s_partial_score"] is None
    candidate["legs"][0]["line"] = "1호선"
    del candidate["legs"][0]["stops"][0]["lat"]
    missing = run([candidate])[0][0]
    assert missing["points"][0]["reason"] == "missing_station_coordinates"


def test_outside_and_overlapping_areas_are_not_observed():
    outside = {"station_id": "outside", "name": "밖역", "line": "1호선", "lat": 37.5, "lng": 127.04}
    overlap = area("C", 126.985, 126.995)
    route = {"candidate_id": "c", "legs": [leg(STATIONS[0], outside)]}
    async def fake(_):
        return reading()
    item = asyncio.run(evaluate_station_population([route], fake, provider="tmap",
                                                    catalog=SeoulAreaCatalog(CATALOG.areas + (overlap,), "synthetic"),
                                                    stations=STATIONS + (outside,), now=NOW))[0]
    assert item["points"][0]["status"] == "unknown"
    assert item["points"][1]["status"] == "unsupported"
    assert item["fresh_observation_count"] == 0


def test_stale_future_failure_and_dedup_state_are_distinct():
    route = {"candidate_id": "c", "legs": [leg(STATIONS[0], STATIONS[1])]}
    item = run([route], observations={"A": reading(age=46), "B": RuntimeError("offline")})[0][0]
    assert [p["status"] for p in item["points"]] == ["stale", "unknown"]
    assert item["s_partial_score"] is None and item["population_observation_rate"] == 0
    future = run([route], observations={"A": reading(age=-1), "B": reading(age=45)})[0][0]
    assert [p["status"] for p in future["points"]] == ["stale", "available"]
    assert future["fresh_observation_count"] == 1


def test_walk_station_shared_reading_and_actual_walk_dedup():
    route = {"candidate_id": "c", "legs": [
        {"mode": "walk", "duration_min": 4, "path": [[37.5, 126.988], [37.5, 126.991]]},
        leg(STATIONS[0], STATIONS[1]),
    ]}
    calls = []
    async def fetch(target):
        calls.append(target.code)
        return reading("붐빔" if target.code == "A" else "여유")
    walk, station = asyncio.run(evaluate_walk_and_station_population([route], fetch, provider="tmap",
                                                                     catalog=CATALOG, stations=STATIONS, now=NOW))
    assert sorted(calls) == ["A", "B"]
    assert walk[0]["p_partial_score"] == 100
    assert station[0]["fresh_observation_count"] == 2
    assert station[0]["deduplicated_count"] == 1
    assert station[0]["scored_point_count"] == 1
    assert station[0]["s_partial_score"] == 0
    assert station[0]["points"][0]["reason"] == "counted_in_walk"


def test_not_applicable_when_no_subway():
    item = run([{"candidate_id": "c", "legs": [{"mode": "walk"}]}])[0][0]
    assert item["status"] == "not_applicable" and item["target_point_count"] == 0
    assert item["station_match_rate"] is None and item["s_partial_score"] is None


def test_step04_proxy_and_master_can_land_in_different_areas_without_changing_match():
    route = {"candidate_id": "c", "legs": [leg(STATIONS[0], STATIONS[1], coordinates=False)]}
    route["legs"][0]["path"][0] = [37.5, 126.9908]
    shifted_catalog = SeoulAreaCatalog((area("A", 126.985, 126.9904),
                                        area("B", 126.9904, 126.995),
                                        area("C", 127.005, 127.015)), "synthetic")

    async def fetch(_):
        return reading()

    item = asyncio.run(evaluate_station_population([route], fetch, provider="kakao",
                                                   catalog=shifted_catalog, stations=STATIONS, now=NOW))[0]
    assert item["station_match_count"] == 2
    assert item["population_observation_rate"] == 1
    assert item["proxy_master_area_difference_count"] == 1
    assert item["points"][0]["proxy_area_decision"] == "B"
    assert item["points"][0]["master_area_decision"] == "A"


def test_step04_loss_reasons_and_candidate_coverage_gap_are_counted():
    routes = [{"candidate_id": "fresh", "legs": [leg(STATIONS[0], STATIONS[1])]},
              {"candidate_id": "mixed", "legs": [leg(STATIONS[0], STATIONS[1])]}]
    routes[1]["legs"][0]["stops"][1]["name"] = "없는역"
    fresh = run(routes)[0]
    assert [item["population_observation_rate"] for item in fresh] == [1, 0.5]
    assert fresh[0]["population_observation_rate"] - fresh[1]["population_observation_rate"] == 0.5
    stale = run(routes, observations={"B": reading(age=46)})[0]
    assert [item["population_observation_rate"] for item in stale] == [0.5, 0.5]
    assert stale[0]["observation_loss_point_count"]["stale_observation"] == 1
    failed = run(routes, observations={"B": RuntimeError("mock failure")})[0]
    assert failed[0]["observation_loss_point_count"]["api_failure"] == 1
    assert failed[0]["observation_loss_point_count"]["stale_observation"] == 0


def test_step04_excluded_area_is_not_api_failure():
    route = {"candidate_id": "c", "legs": [leg(STATIONS[0], STATIONS[1])]}
    calls = []

    async def fetch(target):
        calls.append(target.code)
        return reading()

    item = asyncio.run(evaluate_station_population([route], fetch, provider="tmap",
                                                    catalog=CATALOG, stations=STATIONS, now=NOW,
                                                    selected_area_codes={"A"}))[0]
    assert calls == ["A"]
    assert item["population_observation_rate"] == 0.5
    assert item["observation_loss_point_count"]["area_not_selected"] == 1
    assert item["observation_loss_point_count"]["api_failure"] == 0


def test_official_single_inside_boundary_recovers_but_outside_does_not():
    catalog = load_catalog()
    official = load_stations()
    terminal = next(s for s in official if s["line"] == "9호선" and s["name"] == "고속터미널")
    outside = next(s for s in official if s["line"] == "3호선" and s["name"].startswith("경복궁"))
    assert _area_decision(terminal["lat"], terminal["lng"], catalog) == "POI017"
    assert _area_decision(outside["lat"], outside["lng"], catalog) in {"boundary", "outside_observation_areas"}


def test_official_nested_regions_require_both_fresh_and_use_conservative_score():
    catalog = load_catalog()
    official = load_stations()
    board = next(s for s in official if s["line"] == "5호선" and s["name"].startswith("광화문"))
    alight = next(s for s in official if s["line"] == "5호선" and s["name"] == "서대문")
    assert _nested_overlap_codes(board["lat"], board["lng"], catalog) == ("POI009", "POI088")
    route = {"candidate_id": "official", "legs": [leg(board, alight, "5호선")]}
    async def fetch(target):
        return reading("약간 붐빔" if target.code == "POI088" else "보통")
    item = asyncio.run(evaluate_station_population(
        [route], fetch, provider="tmap", catalog=catalog, stations=official, now=NOW))[0]
    point = item["points"][0]
    assert point["status"] == "available"
    assert point["mapping_resolution"] == "nested_overlap_conservative"
    assert point["area_ids"] == ["POI009", "POI088"]
    assert point["level"] == "약간 붐빔"
    assert point["level_range"] == ["보통", "약간 붐빔"]
    assert item["fresh_observation_count"] <= item["target_point_count"]
    same = asyncio.run(evaluate_station_population(
        [route], lambda target: asyncio.sleep(0, result=reading()), provider="tmap",
        catalog=catalog, stations=official, now=NOW))[0]
    assert same["points"][0]["level_range"] == ["보통"]
    async def stale_one(target):
        return reading(age=46) if target.code == "POI088" else reading()
    stale = asyncio.run(evaluate_station_population(
        [route], stale_one, provider="tmap", catalog=catalog, stations=official, now=NOW))[0]
    assert stale["points"][0]["loss_reason"] == "overlap"


def test_hypothetical_75_vs_100_percent_still_fails_existing_fairness_guard():
    from api.services.route_observation_comparison import _relation
    from api.services.route_walk_population import LEVEL_POINTS
    def signal(rate):
        return {"coverage": [rate], "access_missing": None, "observed": rate * 4,
                "level_amounts": {level: rate * 4 if level == "보통" else 0.0
                                  for level in LEVEL_POINTS}}
    assert _relation(signal(0.75), signal(1.0)) == "coverage_gap"


def test_step04_name_line_and_500m_limit_reject_wrong_station():
    station = (STATIONS[0],)
    assert match_station({"name": "가역", "lat": 37.5, "lng": 126.9945}, "1호선", station)["status"] == "matched"
    assert match_station({"name": "가역", "lat": 37.5, "lng": 126.996}, "1호선", station)["status"] == "unknown"
    assert match_station({"name": "나역", "lat": 37.5, "lng": 126.99}, "1호선", station)["status"] == "unknown"
    assert match_station({"name": "가역", "lat": 37.5, "lng": 126.99}, "2호선", station)["status"] == "unknown"
