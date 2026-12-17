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
    stop_names={"board": "승차", "via": "경유", "alight": "하차"},
)


def leg():
    return {"mode": "bus", "route_id": "100", "line": "3412", "distance_m": 300,
            "duration_min": 5, "path": [[37.5, 126.99], [37.5, 126.991], [37.5, 126.992]],
            "stops": [{"id": code, "lat": BUS.stop_locations[code][0], "lng": BUS.stop_locations[code][1]}
                      for code in ("board", "via", "alight")]}


def inferred_leg():
    source = leg()
    source.pop("route_id")
    source["line"] = "지선:3412번"
    source["stops"] = [{"name": BUS.stop_names[code]} for code in ("board", "via", "alight")]
    return source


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


def test_published_service_to_standard_alias_requires_unique_id_and_original_path():
    alias_bus = BusRouteLinkCatalog(BUS.names,
                                    {"100": [(1, "boundary-a"), (2, "901"), (3, "202"), (4, "boundary-b")]},
                                    BUS.stops, BUS.stop_locations, BUS.stop_names)
    alias_road = {"201": {**ROAD["201"], "service_link_id": "901"}, "202": ROAD["202"]}
    mapped = match_bus_leg(leg(), alias_bus, alias_road)
    assert mapped["status"] == "mapped"
    assert [link["standard_link_id"] for link in mapped["links"]] == ["201", "202"]
    assert mapped["links"][0]["id_match_basis"] == "service_link_id"
    reversed_path = {**leg(), "path": list(reversed(leg()["path"]))}
    assert match_bus_leg(reversed_path, alias_bus, alias_road)["reason"] == "route_geometry_or_grade_unverified"
    conflicting = {**alias_road, "901": {**ROAD["201"], "standard_link_id": "901",
                                         "service_link_id": "different"}}
    assert match_bus_leg(leg(), alias_bus, conflicting)["reason"] == "link_identifier_ambiguous"


def test_service_alias_collects_by_service_id_without_road_score():
    alias_bus = BusRouteLinkCatalog(BUS.names,
                                    {"100": [(1, "boundary-a"), (2, "901"), (3, "202"), (4, "boundary-b")]},
                                    BUS.stops, BUS.stop_locations, BUS.stop_names)
    roads = [{**ROAD["201"], "service_link_id": "901"}, ROAD["202"]]
    calls = []

    async def fetch(service_id):
        calls.append(service_id)
        return ("<TrafficInfo><RESULT><CODE>INFO-000</CODE></RESULT><row>"
                f"<link_id>{service_id}</link_id><prcs_spd>21.6</prcs_spd><prcs_trv_time>47</prcs_trv_time>"
                "</row></TrafficInfo>").encode()

    async def check():
        result = await TopisRoadCollector(roads, fetch, lambda: True).collect_boarded(
            [{"candidate_id": "a", "legs": [leg()]}], alias_bus,
            now=datetime(2026, 12, 10, tzinfo=timezone.utc))
        item = result["candidate_road_observations"][0]
        assert calls == ["901", "102"]
        assert item["legs"][0]["links"][0]["standard_link_id"] == "201"
        assert item["legs"][0]["links"][0]["id_match_basis"] == "service_link_id"
        assert item["distance_coverage"] is not None and item["time_coverage"] is None
        assert item["road_congestion_score"] is None and item["included_in_score"] is False

    asyncio.run(check())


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


def test_inferred_ids_use_independent_provider_path_and_keep_failures_unobserved():
    source = inferred_leg()
    mapped = match_bus_leg(source, BUS, ROAD, allow_inferred=True)
    assert mapped["identity_source"] == "bis_inferred"
    assert [link["standard_link_id"] for link in mapped["links"]] == ["201", "202"]
    assert "route_id" not in source and all("id" not in stop and "lat" not in stop for stop in source["stops"])
    wrong_path = {**source, "path": list(reversed(source["path"]))}
    assert match_bus_leg(wrong_path, BUS, ROAD, allow_inferred=True)["reason"] == "path_endpoint_stop_mismatch"
    wrong_grade = {**ROAD, "other": {**ROAD["201"], "standard_link_id": "other", "road_grade": "고가차도"}}
    assert match_bus_leg(source, BUS, wrong_grade, allow_inferred=True)["reason"] == "road_grade_ambiguous"


def test_inferred_boarding_is_connected_to_collection_and_keeps_source_time_unknown():
    async def fetch(service_id):
        return ("<TrafficInfo><RESULT><CODE>INFO-000</CODE></RESULT><row>"
                f"<link_id>{service_id}</link_id><prcs_spd>21.6</prcs_spd><prcs_trv_time>47</prcs_trv_time>"
                "</row></TrafficInfo>").encode()

    async def check():
        collector = TopisRoadCollector(list(ROAD.values()), fetch, lambda: True)
        result = await collector.collect_boarded([{"candidate_id": "a", "legs": [inferred_leg()]}], BUS,
                                                 now=datetime(2026, 12, 10, tzinfo=timezone.utc))
        item = result["candidate_road_observations"][0]
        assert result["external_api_calls"] == 2
        assert item["legs"][0]["identity_source"] == "bis_inferred"
        assert item["bus_distance_m"] == 300
        assert item["distance_coverage"] is not None
        assert item["time_coverage"] is None
        assert item["source_freshness"] == "unverified" and item["fresh_distance_coverage"] is None
        assert all(link["source_observed_at"] is None for link in item["legs"][0]["links"])

    asyncio.run(check())


def test_route_road_context_uses_inferred_boarding_without_changing_score(monkeypatch):
    from api.services import route_road_context

    async def fetch(service_id):
        return ("<TrafficInfo><RESULT><CODE>INFO-000</CODE></RESULT><row>"
                f"<link_id>{service_id}</link_id><prcs_spd>21.6</prcs_spd><prcs_trv_time>47</prcs_trv_time>"
                "</row></TrafficInfo>").encode()

    collector = TopisRoadCollector(list(ROAD.values()), fetch, lambda: True)
    monkeypatch.setenv("ROUTE_TOPIS_ROAD_ENABLED", "true")
    monkeypatch.setenv("SEOUL_OPEN_API_KEY", "MOCK_KEY")
    monkeypatch.setenv("ROUTE_TOPIS_ROAD_DATA_DIR", "mock-folder")
    monkeypatch.setattr(route_road_context, "_services", lambda folder, key: (collector, BUS))
    result = asyncio.run(route_road_context.route_road_observations(
        [{"candidate_id": "a", "legs": [inferred_leg()]}]))
    assert result["status"] == "available"
    assert result["candidate_road_observations"][0]["legs"][0]["identity_source"] == "bis_inferred"
    assert result["candidate_road_observations"][0]["included_in_score"] is False


def test_summary_without_geometry_skips_topis_catalog_and_external_io(monkeypatch):
    from api.services import route_road_context
    monkeypatch.setenv("ROUTE_TOPIS_ROAD_ENABLED", "true")
    monkeypatch.setenv("SEOUL_OPEN_API_KEY", "mock")
    monkeypatch.setenv("ROUTE_TOPIS_ROAD_DATA_DIR", "mock-folder")

    def unexpected(*args):
        raise AssertionError("catalog must not load")

    monkeypatch.setattr(route_road_context, "_services", unexpected)
    for leg, reason in [({"mode": "subway"}, "no_bus_leg"),
                        ({"mode": "bus"}, "missing_bus_geometry"),
                        ({"mode": "bus", "path": [[37.5, 127]]}, "missing_bus_geometry")]:
        result = asyncio.run(route_road_context.route_road_observations(
            [{"candidate_id": "a", "legs": [leg]}]))
        assert result["status"] == "unsupported" and result["reason"] == reason
        assert result["external_api_calls"] == 0
