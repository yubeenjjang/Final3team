"""1:N TOPIS service links require complete official standards and provider geometry."""

import asyncio
import csv
from datetime import datetime, timezone

import pytest

from api.services.bus_route_link_map import BusRouteLinkCatalog, match_bus_leg
from api.services.topis_boarded_catalog import load_topis_boarded_groups
from api.services.topis_road_collection import TopisRoadCollector


def _csv(path, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, rows[0])
        writer.writeheader()
        writer.writerows(rows)


def _files(tmp_path, *, traffic="Y", reverse_nodes=False, grade="일반도로", order=(2, 1)):
    service, standard, vertices = (tmp_path / name for name in ("service.csv", "standard.csv", "vertices.csv"))
    _csv(service, [{"링크ID": "101", "표준링크수": "2", "소통제공여부": traffic,
                    "시작노드ID": "1", "종료노드ID": "3", "소통등급구분코드명": "시내"}])
    _csv(standard, [
        {"링크ID": "101", "표준링크ID": "202", "표준링크순서": str(order[0]),
         "시작노드ID": "3" if reverse_nodes else "2", "종료노드ID": "2" if reverse_nodes else "3",
         "도로유형코드명": grade},
        {"링크ID": "101", "표준링크ID": "201", "표준링크순서": str(order[1]),
         "시작노드ID": "1", "종료노드ID": "2", "도로유형코드명": "일반도로"},
    ])
    _csv(vertices, [{"링크ID": "101", "Vertex사용구분코드명": "상세", "Vertex순서": str(i),
                     "X좌표": str(lng), "Y좌표": "37.5"}
                    for i, lng in enumerate((126.99, 126.991, 126.992), 1)])
    return service, standard, vertices


BUS = BusRouteLinkCatalog(
    names={"100": "3412"},
    links={"100": [(1, "boundary-a"), (2, "201"), (3, "202"), (4, "boundary-b")]},
    stops={"100": [(1, "board", 1), (2, "late", 2), (3, "alight", 4)]},
    stop_locations={"board": (37.5, 126.99), "late": (37.5, 126.991), "alight": (37.5, 126.992)},
    stop_names={"board": "승차", "late": "중간", "alight": "하차"},
)


def leg(*, late=False):
    stop_ids = ("late", "alight") if late else ("board", "late", "alight")
    return {"mode": "bus", "route_id": "100", "line": "3412", "distance_m": 300,
            "duration_min": 5, "path": [[37.5, 126.991], [37.5, 126.992]] if late else
            [[37.5, 126.99], [37.5, 126.991], [37.5, 126.992]],
            "stops": [{"id": code, "lat": BUS.stop_locations[code][0], "lng": BUS.stop_locations[code][1]}
                      for code in stop_ids]}


def test_full_group_maps_once_and_partial_boarding_remains_unobserved(tmp_path):
    group, rejected = load_topis_boarded_groups(*_files(tmp_path), [])
    assert rejected == {}
    assert len(group) == 1 and group[0]["standard_link_ids"] == ["201", "202"]
    roads = {group[0]["observation_key"]: group[0]}
    mapped = match_bus_leg(leg(), BUS, roads)
    assert mapped["status"] == "mapped" and len(mapped["links"]) == 1
    assert mapped["links"][0]["id_match_basis"] == "standard_link_group"
    assert match_bus_leg(leg(late=True), BUS, roads)["reason"] == "partial_service_link"
    reversed_leg = {**leg(), "path": list(reversed(leg()["path"]))}
    assert match_bus_leg(reversed_leg, BUS, roads)["reason"] == "route_geometry_or_grade_unverified"


def test_group_sequence_and_conflicting_grade_are_rejected(tmp_path):
    group, _ = load_topis_boarded_groups(*_files(tmp_path), [])
    roads = {group[0]["observation_key"]: group[0]}
    wrong_bus = BusRouteLinkCatalog(BUS.names,
                                    {"100": [(1, "boundary-a"), (2, "202"), (3, "201"), (4, "boundary-b")]},
                                    BUS.stops, BUS.stop_locations, BUS.stop_names)
    assert match_bus_leg(leg(), wrong_bus, roads)["reason"] == "partial_service_link"
    wrong_sequence = BusRouteLinkCatalog(BUS.names,
                                         {"100": [(1, "boundary-a"), (2, "201"), (3, "999"), (4, "boundary-b")]},
                                         BUS.stops, BUS.stop_locations, BUS.stop_names)
    assert match_bus_leg(leg(), wrong_sequence, roads)["reason"] == "service_standard_sequence_mismatch"
    grade_conflict = {**roads, "other": {**group[0], "observation_key": "other",
                                         "service_link_id": "999", "road_grade": "고가차도",
                                         "standard_link_ids": ["301", "302"]}}
    assert match_bus_leg(leg(), BUS, grade_conflict)["reason"] == "road_grade_ambiguous"


@pytest.mark.parametrize("changes,reason", [
    ({"traffic": "N"}, "traffic_not_provided"),
    ({"reverse_nodes": True}, "service_node_direction_invalid"),
    ({"grade": "고가차도"}, "service_road_grade_ambiguous"),
    ({"order": (1, 2)}, "service_node_direction_invalid"),
])
def test_invalid_official_group_has_specific_reason(tmp_path, changes, reason):
    groups, rejected = load_topis_boarded_groups(*_files(tmp_path, **changes), [])
    assert groups == [] and rejected["201"] == rejected["202"] == reason
    assert match_bus_leg(leg(), BUS, {}, unmatched_reasons=rejected)["reason"] == reason


def test_missing_service_relation_and_absent_link_have_distinct_reasons(tmp_path):
    service, standard, vertices = _files(tmp_path)
    with standard.open("a", encoding="utf-8", newline="") as stream:
        csv.DictWriter(stream, ["링크ID", "표준링크ID", "표준링크순서", "시작노드ID", "종료노드ID",
                                "도로유형코드명"]).writerow({"링크ID": "999", "표준링크ID": "301",
                                                       "표준링크순서": "1", "시작노드ID": "1",
                                                       "종료노드ID": "2", "도로유형코드명": "일반도로"})
    _, rejected = load_topis_boarded_groups(service, standard, vertices, [])
    missing_bus = BusRouteLinkCatalog(BUS.names,
                                      {"100": [(1, "boundary-a"), (2, "301"), (3, "202"), (4, "boundary-b")]},
                                      BUS.stops, BUS.stop_locations, BUS.stop_names)
    assert match_bus_leg(leg(), missing_bus, {}, unmatched_reasons=rejected)["reason"] == "service_relation_missing"
    absent_bus = BusRouteLinkCatalog(BUS.names,
                                     {"100": [(1, "boundary-a"), (2, "9999"), (3, "202"), (4, "boundary-b")]},
                                     BUS.stops, BUS.stop_locations, BUS.stop_names)
    assert match_bus_leg(leg(), absent_bus, {}, unmatched_reasons=rejected)["reason"] == "link_absent_from_topis_source"


def test_group_collection_fetches_once_for_candidates_and_cache(tmp_path):
    groups, _ = load_topis_boarded_groups(*_files(tmp_path), [])
    calls = []

    async def fetch(service_id):
        calls.append(service_id)
        return ("<TrafficInfo><RESULT><CODE>INFO-000</CODE></RESULT><row>"
                f"<link_id>{service_id}</link_id><prcs_spd>21.6</prcs_spd><prcs_trv_time>47</prcs_trv_time>"
                "</row></TrafficInfo>").encode()

    async def check():
        collector = TopisRoadCollector([], fetch, lambda: True, boarded_groups=groups)
        candidates = [{"candidate_id": code, "legs": [leg()]} for code in ("a", "b")]
        first = await collector.collect_boarded(candidates, BUS, now=datetime(2026, 12, 10, tzinfo=timezone.utc))
        assert calls == ["101"] and first["external_api_calls"] == 1
        assert first["unique_verified_links"] == first["selected_links"] == 1
        for item in first["candidate_road_observations"]:
            assert item["legs"][0]["interior_link_count"] == 1
            assert item["legs"][0]["links"][0]["standard_link_ids"] == ["201", "202"]
            assert item["observed_distance_m"] > 0 and item["observed_distance_m"] < item["bus_distance_m"]
            assert item["time_coverage"] is None and item["included_in_score"] is False
        second = await collector.collect_boarded(candidates, BUS, now=datetime(2026, 12, 10, tzinfo=timezone.utc))
        assert second["external_api_calls"] == 0 and calls == ["101"]

    asyncio.run(check())


def test_partial_service_link_never_requests_traffic(tmp_path):
    groups, _ = load_topis_boarded_groups(*_files(tmp_path), [])
    calls = []

    async def fetch(service_id):
        calls.append(service_id)
        raise AssertionError("partial group must not be fetched")

    result = asyncio.run(TopisRoadCollector([], fetch, lambda: True, boarded_groups=groups).collect_boarded(
        [{"candidate_id": "partial", "legs": [leg(late=True)]}], BUS,
        now=datetime(2026, 12, 10, tzinfo=timezone.utc)))
    assert result["external_api_calls"] == result["unique_verified_links"] == 0
    assert result["candidate_road_observations"][0]["legs"][0]["reason"] == "partial_service_link"
    assert calls == []


def test_group_requests_keep_eight_service_link_budget(tmp_path):
    groups, _ = load_topis_boarded_groups(*_files(tmp_path), [])
    nine = [{**groups[0], "observation_key": f"service:{i}", "service_link_id": str(i)}
            for i in range(101, 110)]
    calls = []

    async def fetch(service_id):
        calls.append(service_id)
        return ("<TrafficInfo><RESULT><CODE>INFO-000</CODE></RESULT><row>"
                f"<link_id>{service_id}</link_id><prcs_spd>20</prcs_spd><prcs_trv_time>40</prcs_trv_time>"
                "</row></TrafficInfo>").encode()

    async def check():
        collector = TopisRoadCollector([], fetch, lambda: True, boarded_groups=nine)
        observations, count, failures, selected = await collector._read_links(
            [link["observation_key"] for link in nine], datetime(2026, 12, 10, tzinfo=timezone.utc))
        assert count == selected == len(observations) == 8
        assert failures == 0 and calls == [str(i) for i in range(101, 109)]

    asyncio.run(check())
