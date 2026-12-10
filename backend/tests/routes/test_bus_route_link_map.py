"""Strict bus stop order, route ID, direction and grade checks without API calls."""

import asyncio
from datetime import datetime, timezone

from api.services.bus_route_link_map import BusRouteLinkCatalog, match_bus_leg
from api.services.topis_road_collection import TopisRoadCollector


ROAD = {
    "201": {"standard_link_id": "201", "service_link_id": "101", "start_node_id": "1", "end_node_id": "2",
            "road_grade": "일반도로", "traffic_class": "시내", "path": [[37.5, 126.99], [37.5, 126.991]]},
    "202": {"standard_link_id": "202", "service_link_id": "102", "start_node_id": "2", "end_node_id": "3",
            "road_grade": "일반도로", "traffic_class": "시내", "path": [[37.5, 126.991], [37.5, 126.992]]},
}
BUS = BusRouteLinkCatalog(
    names={"100": "3412"},
    links={"100": [(1, "boundary-a"), (2, "201"), (3, "202"), (4, "boundary-b")]},
    stops={"100": [(1, "board", 1), (2, "via", 2), (3, "alight", 4)]},
    stop_locations={"board": (37.5, 126.99), "via": (37.5, 126.991), "alight": (37.5, 126.992)},
)


def leg():
    return {"mode": "bus", "route_id": "100", "line": "3412", "distance_m": 300,
            "duration_min": 5, "path": [[37.5, 126.99], [37.5, 126.991], [37.5, 126.992]],
            "stops": [{"id": code, "lat": BUS.stop_locations[code][0], "lng": BUS.stop_locations[code][1]}
                      for code in ("board", "via", "alight")]}


def test_unique_boarding_interval_and_rejections():
    assert [item["standard_link_id"] for item in match_bus_leg(leg(), BUS, ROAD)["links"]] == ["201", "202"]
    for changes, reason in [({"route_id": "missing"}, "route_id_unmatched"),
                            ({"line": "999"}, "route_name_mismatch"),
                            ({"path": list(reversed(leg()["path"]))}, "route_geometry_or_grade_unverified")]:
        assert match_bus_leg({**leg(), **changes}, BUS, ROAD)["reason"] == reason
    duplicate = BusRouteLinkCatalog(BUS.names, BUS.links,
                                    {"100": BUS.stops["100"] + [(4, "board", 5), (5, "via", 6), (6, "alight", 7)]},
                                    BUS.stop_locations)
    assert match_bus_leg(leg(), duplicate, ROAD)["reason"] == "ambiguous_or_missing_stop_sequence"
    wrong_grade = {**ROAD, "other": {**ROAD["201"], "standard_link_id": "other", "road_grade": "고가차도"}}
    assert match_bus_leg(leg(), BUS, wrong_grade)["reason"] == "road_grade_ambiguous"


def test_boarded_collector_deduplicates_and_never_estimates_time():
    calls = []
    async def fetch(service_id):
        calls.append(service_id)
        return ("<TrafficInfo><RESULT><CODE>INFO-000</CODE></RESULT><row>"
                f"<link_id>{service_id}</link_id><prcs_spd>21.6</prcs_spd><prcs_trv_time>47</prcs_trv_time>"
                "</row></TrafficInfo>").encode()

    async def check():
        collector = TopisRoadCollector(list(ROAD.values()), fetch, lambda: True)
        candidates = [{"candidate_id": code, "legs": [leg()]} for code in ("a", "b")]
        result = await collector.collect_boarded(candidates, BUS, now=datetime(2026, 12, 10, tzinfo=timezone.utc))
        assert result["external_api_calls"] == 2 and calls == ["101", "102"]
        assert result["unique_verified_links"] == 2
        assert all(item["distance_coverage"] is not None and item["time_coverage"] is None
                   for item in result["candidate_road_observations"])
        assert result["candidate_road_observations"][0]["legs"][0]["links"][0]["road_level"] == "서행"
        second = await collector.collect_boarded(candidates, BUS, now=datetime(2026, 12, 10, tzinfo=timezone.utc))
        assert second["external_api_calls"] == 0
    asyncio.run(check())
