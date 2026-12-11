"""Offline identification: synthetic paths, with a public BIS catalog fixture."""

from pathlib import Path

import pytest

from api.services.bus_route_identity import diagnose_unmatched_stop_sequence, identify_bus_leg
from api.services.bus_route_link_map import BusRouteLinkCatalog, load_bus_route_catalog


BUS = BusRouteLinkCatalog(
    names={"100": "3412"}, links={},
    stops={"100": [(1, "a", 1), (2, "b", 2), (3, "c", 3)]},
    stop_locations={"a": (37.5, 127.0), "b": (37.5, 127.001), "c": (37.5, 127.002)},
    stop_names={"a": "첫 정류장", "b": "중간 정류장", "c": "마지막 정류장"},
)


def leg():
    return {"mode": "bus", "line": "지선:3412번",
            "stops": [{"name": BUS.stop_names[code]} for code in ("a", "b", "c")],
            "path": [list(BUS.stop_locations[code]) for code in ("a", "b", "c")]}


def test_unique_route_names_stops_and_direction_identify_without_mutating_leg():
    source = leg()
    result = identify_bus_leg(source, BUS)
    assert result["status"] == "identified"
    assert result["route_id"] == "100" and result["stop_ids"] == ["a", "b", "c"]
    assert "route_id" not in source and all("id" not in stop for stop in source["stops"])


def test_same_name_route_is_rejected_when_both_sequences_match():
    duplicate = BusRouteLinkCatalog(
        {"100": "3412", "101": "3412"}, {}, {"100": BUS.stops["100"], "101": BUS.stops["100"]},
        BUS.stop_locations, BUS.stop_names,
    )
    assert identify_bus_leg(leg(), duplicate)["reason"] == "ambiguous_route_or_stop_sequence"


def test_looped_sequence_and_repeated_stop_names_are_not_assigned_ids():
    loop = BusRouteLinkCatalog(BUS.names, {},
                               {"100": BUS.stops["100"] + [(4, "a", 4), (5, "b", 5), (6, "c", 6)]},
                               BUS.stop_locations, BUS.stop_names)
    assert identify_bus_leg(leg(), loop)["reason"] == "ambiguous_route_or_stop_sequence"
    repeated = leg()
    repeated["stops"][1]["name"] = repeated["stops"][0]["name"]
    assert identify_bus_leg(repeated, BUS)["reason"] == "repeated_stop_name"


def test_reverse_order_wrong_path_and_missing_names_are_unobserved():
    reverse = leg()
    reverse["stops"].reverse()
    assert identify_bus_leg(reverse, BUS)["reason"] == "opposite_direction"
    wrong_path = leg()
    wrong_path["path"].reverse()
    assert identify_bus_leg(wrong_path, BUS)["reason"] == "path_endpoint_stop_mismatch"
    no_line = leg()
    no_line.pop("line")
    assert identify_bus_leg(no_line, BUS)["reason"] == "route_name_missing"
    no_path = leg()
    no_path.pop("path")
    assert identify_bus_leg(no_path, BUS)["reason"] == "route_path_missing"


def test_supplied_provider_ids_must_not_be_silently_replaced():
    wrong_route = {**leg(), "route_id": "other-namespace"}
    assert identify_bus_leg(wrong_route, BUS)["reason"] == "provider_route_id_disagrees_with_bis"
    wrong_stop = leg()
    wrong_stop["stops"][0]["id"] = "other-namespace"
    assert identify_bus_leg(wrong_stop, BUS)["reason"] == "provider_stop_id_disagrees_with_bis"


def test_public_bis_3412_names_and_locations_support_a_synthetic_leg():
    folder = Path(__file__).resolve().parents[3] / "output" / "road_source"
    if not (folder / "bus_routes.csv").exists():
        pytest.skip("Downloaded raw BIS data is intentionally outside Git")
    catalog = load_bus_route_catalog(folder)
    route_id = "100100224"
    ordered = catalog.stops[route_id]
    from api.providers.bus_crowding import stop_name
    interval = next(
        ordered[i:i + 3] for i in range(len(ordered) - 2)
        if ordered[i][2] < ordered[i + 1][2] < ordered[i + 2][2]
        and len({stop_name(catalog.stop_names.get(item[1])) for item in ordered[i:i + 3]}) == 3
    )
    sample = {"line": catalog.names[route_id],
              "stops": [{"name": catalog.stop_names[item[1]]} for item in interval],
              "path": [list(catalog.stop_locations[item[1]]) for item in interval]}
    result = identify_bus_leg(sample, catalog)
    assert result["status"] == "identified"
    assert result["route_id"] == route_id
    assert result["stop_ids"] == [item[1] for item in interval]


def test_unmatched_stop_diagnostics_do_not_assign_ids_or_relax_identification():
    omitted = leg()
    omitted["stops"] = [omitted["stops"][0], omitted["stops"][-1]]
    assert identify_bus_leg(omitted, BUS)["reason"] == "stop_sequence_unmatched"
    diagnostic = diagnose_unmatched_stop_sequence(omitted, BUS)
    assert diagnostic["category"] == "ordered_subsequence_with_gaps"
    assert "route_id" not in diagnostic and "stop_ids" not in diagnostic
    missing = leg()
    missing["stops"][1]["name"] = "다른 정류장"
    assert diagnose_unmatched_stop_sequence(missing, BUS)["category"] == "intermediate_names_or_version_unresolved"
    reverse = omitted.copy()
    reverse["stops"] = list(reversed(omitted["stops"]))
    assert diagnose_unmatched_stop_sequence(reverse, BUS)["category"] == "reverse_subsequence"
