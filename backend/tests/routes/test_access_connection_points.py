"""No inferred exit coordinate or bus-stop identity enters a walking denominator."""
from pathlib import Path

from api.services.access_connection_points import (
    candidate_exits_for_master, load_exit_candidates, load_official_crosswalk,
    subway_entrance_points, verified_bus_points,
)
from api.services.bus_route_link_map import BusRouteLinkCatalog


def _sources(tmp_path: Path) -> Path:
    (tmp_path / "metro_official_id_crosswalk.csv").write_text(
        "code,id,line,line_id,name\n0150,1001000133,1,1001,서울역\n", encoding="utf-8")
    (tmp_path / "metro_nearby_stop_exits.csv").write_text(
        "line,id,exit,stnid,distance_a,distance_b,x,y\n"
        "1001,1001000133,1,13887,,111,203116.3,442613.6\n", encoding="utf-8")
    return tmp_path


def test_official_crosswalk_is_required_and_projected_exit_is_not_anchor(tmp_path):
    folder = _sources(tmp_path)
    load_exit_candidates.cache_clear()
    load_official_crosswalk.cache_clear()
    joined = candidate_exits_for_master("0150", folder)
    assert joined["status"] == "id_verified_crs_unconfirmed"
    assert joined["station_id_10"] == "1001000133"
    assert len(joined["candidates"]) == 1
    assert joined["candidates"][0]["coordinate_status"] == "crs_unconfirmed"
    result = subway_entrance_points({"name": "서울역", "lat": 37.556228, "lng": 126.972135},
                                    "1호선", folder)
    assert result["station_id"] == "0150"
    assert result["candidate_exit_count"] == 1
    assert result["points"] == []
    (folder / "metro_official_id_crosswalk.csv").write_text(
        "code,id,line,line_id,name\n0150,1001000133,2,1002,서울역\n", encoding="utf-8")
    load_official_crosswalk.cache_clear()
    assert candidate_exits_for_master("0150", folder)["reason"] == "crosswalk_ambiguous_or_mismatch"


def test_bus_points_require_verified_direction_name_and_provider_offset(tmp_path):
    catalog = BusRouteLinkCatalog(
        names={"100100118": "3412"}, links={}, stops={},
        stop_locations={"111000001": (37.5, 127.0), "111000002": (37.5, 127.001)},
        stop_names={"111000001": "첫 정류장", "111000002": "끝 정류장"},
    )
    leg = {"stops": [{"name": "첫 정류장", "lat": 37.5, "lng": 127.0},
                     {"name": "끝 정류장", "lat": 37.5, "lng": 127.001}],
           "path": [[37.5, 127.0], [37.5, 127.001]]}
    identity = {"status": "identified", "basis": "unique_bis_name_sequence_and_provider_path",
                "stop_ids": ["111000001", "111000002"]}
    good = verified_bus_points(leg, identity, tmp_path, catalog)
    assert good["status"] == "points_verified"
    assert [point["role"] for point in good["points"]] == ["board", "alight"]
    assert all(point["provider_coordinate_checked"] for point in good["points"])
    assert all(point["walk_graph_status"] == "not_checked" for point in good["points"])
    assert verified_bus_points(leg, {**identity, "status": "unobserved"}, tmp_path, catalog)["points"] == []
    bad = {**leg, "stops": [dict(leg["stops"][0]), dict(leg["stops"][1], lng=127.002)]}
    assert verified_bus_points(bad, identity, tmp_path, catalog)["reason"] == "provider_stop_offset"
    assert verified_bus_points({**leg, "stops": list(reversed(leg["stops"]))}, identity, tmp_path, catalog)["points"] == []
    assert verified_bus_points({**leg, "path": list(reversed(leg["path"]))}, identity, tmp_path, catalog)["points"] == []
