"""Offline contract tests. BUS is the existing synthetic identity fixture."""

from copy import deepcopy

import pytest

from api.services.metro_station_access import load_stations
from api.services.route_nearby_facility import identify_facility, nearby_facilities
from .test_bus_route_identity import BUS, leg


def subway():
    stations = {s["station_id"]: s for s in load_stations()}
    stops = [stations[key] for key in ("0150", "0151")]
    return {"mode": "subway", "line": "1호선", "stops": deepcopy(stops),
            "path": [[s["lat"], s["lng"]] for s in stops]}


@pytest.mark.parametrize("trip,index,role", [("visit", -1, "alight"), ("return", 0, "board")])
@pytest.mark.parametrize("factory,ids", [(leg, ("a", "c")), (subway, ("0150", "0151"))])
def test_transfer_uses_festival_side_only(trip, index, role, factory, ids):
    target = factory()
    legs = [subway() if factory is leg else leg(), {"mode": "walk"}, target]
    if trip == "return":
        legs.reverse()
    candidate = {"legs": [{"mode": "walk"}, *legs, {"mode": "walk"}]}
    original = deepcopy(candidate)
    result = identify_facility(candidate, trip, *target["path"][index], BUS)
    assert candidate == original
    assert result["status"] == "identified" and result["facility_id"] == ids[index]
    assert result["direction"] == ids and result["role"] == role
    assert result["distance_m"] == 0 and result["line"] and result["name"]


@pytest.mark.parametrize("factory", [leg, subway])
@pytest.mark.parametrize("problem", ["reverse", "id", "coordinates", "line", "outside", "path"])
def test_no_guess_or_fallback(factory, problem):
    target = factory()
    center = target["path"][0]
    if problem == "reverse":
        target["path"].reverse()
    elif problem == "id":
        target["stops"][0]["id"] = "wrong"
    elif problem == "coordinates":
        target["stops"][0]["lat"] = None
    elif problem == "line":
        del target["line"]
    elif problem == "outside":
        center = (center[0] + 0.02, center[1])
    else:
        del target["path"]
    candidate = {"legs": [target, factory()]}
    assert identify_facility(candidate, "return", *center, BUS)["status"] == "facility_unverified"


def test_ambiguous_bus_and_missing_official_position():
    candidate = {"legs": [leg()]}
    catalog = deepcopy(BUS)
    catalog.names["duplicate"] = catalog.names["100"]
    catalog.stops["duplicate"] = catalog.stops["100"]
    center = BUS.stop_locations["a"]
    assert identify_facility(candidate, "return", *center, catalog)["reason"] == "ambiguous_route_or_stop_sequence"
    catalog = deepcopy(BUS)
    del catalog.stop_locations["a"]
    assert identify_facility(candidate, "return", *center, catalog)["reason"] == "official_stop_position_missing"
    assert identify_facility(candidate, "return", *center)["reason"] == "missing_bus_catalog"


def test_same_line_duplicate_station(monkeypatch):
    from api.services import metro_station_access
    target = subway()
    duplicate = dict(target["stops"][0], station_id="duplicate")
    monkeypatch.setattr(metro_station_access, "load_stations", lambda: (*target["stops"], duplicate))
    result = identify_facility({"legs": [target]}, "return", *target["path"][0])
    assert result["reason"] == "multiple_station_matches"


def test_discovery_limits_and_distance_order():
    catalog = deepcopy(BUS)
    for i in range(30):
        catalog.stop_locations[str(i)] = (37.5, 127.003 + i / 10000)
        catalog.stop_names[str(i)] = "동명"
    catalog.stop_locations["far"] = (37.52, 127)
    catalog.stop_names["far"] = "반경 밖"
    buses = nearby_facilities(37.5, 127, catalog)["bus"]
    assert len(buses) == 24 and buses[0]["lines"] == ["3412"]
    assert [b["facility_id"] for b in buses[:3]] == ["a", "b", "c"]
    assert nearby_facilities(37.5, 127, BUS)["bus"] == buses[:3]
    stations = nearby_facilities(*subway()["path"][0])["subway"]
    assert 0 < len(stations) <= 12 and stations[0]["facility_id"] == "0150"
    assert all(s["distance_m"] <= 1000 for s in stations)


def test_invalid_festival_and_walk_only():
    assert nearby_facilities(None, 127)["status"] == "facility_unverified"
    assert identify_facility({"legs": [{"mode": "walk"}]}, "visit", 37.5, 127)["reason"] == "no_transit"


def test_radius_checked_before_rounding(monkeypatch):
    from api.services import route_nearby_facility as service
    candidate = {"legs": [leg()]}
    for distance, status in [(1000, "identified"), (1000.01, "facility_unverified")]:
        monkeypatch.setattr(service, "point_distance_m", lambda *args: distance)
        result = identify_facility(candidate, "visit", 37.5, 127, BUS)
        assert result["status"] == status
        assert bool(nearby_facilities(37.5, 127, BUS)["bus"]) == (distance == 1000)


def test_discovery_limit_does_not_hide_verified_endpoint():
    catalog = deepcopy(BUS)
    for i in range(24):
        catalog.stop_locations[str(i)] = (37.5, 127.0005)
        catalog.stop_names[str(i)] = "동명"
    assert "c" not in {s["facility_id"] for s in nearby_facilities(37.5, 127, catalog)["bus"]}
    result = identify_facility({"legs": [leg()]}, "visit", 37.5, 127, catalog)
    assert result["facility_id"] == "c"

def test_kakao_name_only_stops_use_provider_path_and_official_master():
    target = subway()
    for stop in target["stops"]:
        stop.pop("lat")
        stop.pop("lng")
    candidate = {"legs": [target]}
    original = deepcopy(candidate)
    result = identify_facility(candidate, "return", *target["path"][0])
    assert result["status"] == "identified" and result["facility_id"] == "0150"
    assert result["direction"] == ("0150", "0151")
    assert candidate == original


def test_path_proxy_never_repairs_partial_or_conflicting_station_evidence():
    target = subway()
    for stop in target["stops"]:
        stop.pop("lat")
        stop.pop("lng")
    target["stops"][0]["lat"] = 37.556228
    assert identify_facility({"legs": [target]}, "return", *target["path"][0])["reason"] == "missing_station_coordinates"
    target["stops"][0].pop("lat")
    target["path"].reverse()
    assert identify_facility({"legs": [target]}, "return", *target["path"][0])["status"] == "facility_unverified"
@pytest.mark.parametrize("role,check", [("board", "name"), ("board", "line"), ("alight", "distance")])
def test_subway_match_diagnostic_identifies_endpoint_and_failed_check(role, check):
    target = subway()
    target["stops"] = [{"name": stop["name"]} for stop in target["stops"]]
    center = target["path"][0][:]
    if check == "name":
        target["stops"][0]["name"] = "없는역"
    elif check == "line":
        target["line"] = "9호선"
    else:
        target["path"][-1][0] += 0.01

    result = identify_facility({"legs": [target]}, "return", *center)

    assert result["reason"] == "no_station_match"
    diagnostic = result["diagnostic"]
    assert diagnostic["endpoint_role"] == role
    assert diagnostic["coordinate_source"] == "path_endpoint"
    assert diagnostic["check"] == check
    assert diagnostic["within_distance_matches"] == 0


def test_kakao_line_one_trip_can_alight_on_the_gyeongbu_section():
    stations = {station["station_id"]: station for station in load_stations()}
    endpoints = [stations[station_id] for station_id in ("0151", "1004")]
    path = [[station["lat"], station["lng"]] for station in endpoints]
    candidate = {"legs": [{"mode": "subway", "line": "1호선", "path": path,
                            "stops": [{"name": station["name"]} for station in endpoints]}]}

    result = identify_facility(candidate, "return", *path[0])

    assert result["status"] == "identified"
    assert result["direction"] == ("0151", "1004")


@pytest.mark.parametrize("factory,official_id", [(leg, "a"), (subway, "0150")])
def test_tmap_provider_ids_require_independent_official_match(factory, official_id):
    target = factory()
    target["transit_id_source"] = "tmap"
    for index, stop in enumerate(target["stops"]):
        stop["id"] = f"tmap-stop-{index}"
    if target["mode"] == "bus":
        target["route_id"] = "tmap-route"
        target["line"] = "서울 지선버스: 3412"
    candidate = {"legs": [target]}
    center = target["path"][0]
    original = deepcopy(candidate)
    assert identify_facility(candidate, "return", *center, BUS)["facility_id"] == official_id
    assert candidate == original
    target["path"].reverse()
    assert identify_facility(candidate, "return", *center, BUS)["status"] == "facility_unverified"
