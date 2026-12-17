"""Conservative public boarding points for a future offline walking graph.

The T-DATA exit X/Y CRS and its STNID namespace are unconfirmed. This module
therefore never converts an exit to WGS84 or treats STNID as a BIS stop ID.
"""

import csv
import os
from functools import lru_cache
from pathlib import Path
from typing import Any, Mapping

from api.providers.bus_crowding import MATCH_DISTANCE_M, stop_name
from api.services.bus_route_link_map import BusRouteLinkCatalog, load_bus_route_catalog
from api.services.metro_station_access import _line, _name, load_stations, match_station
from api.services.seoul_areas import point_distance_m

MAX_PROVIDER_STOP_OFFSET_M = 40


def _digits(value: object, length: int | None = None) -> str | None:
    text = str(value or "").lstrip("\ufeff").strip()
    return text if text.isdecimal() and (length is None or len(text) == length) else None


def _rows(path: Path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream)
        next(reader, None)
        for raw in reader:
            yield [value.lstrip("\ufeff").strip() for value in raw]


@lru_cache(maxsize=2)
def load_exit_candidates(folder: Path) -> dict[str, tuple[dict[str, Any], ...]]:
    """Index 10-digit station IDs. Projected X/Y are metadata, not route anchors."""
    exits: dict[str, list[dict[str, Any]]] = {}
    for row in _rows(folder / "metro_nearby_stop_exits.csv"):
        if len(row) < 8:
            continue
        station_id = _digits(row[1], 10)
        exit_no = _digits(row[2])
        if station_id is None or exit_no is None:
            continue
        try:
            x, y = float(row[6]), float(row[7])
        except ValueError:
            continue
        if not (100_000 < x < 400_000 and 300_000 < y < 700_000):
            continue
        exits.setdefault(station_id, []).append({
            "station_id_10": station_id, "exit_no": exit_no,
            "projected_x": x, "projected_y": y,
            "stnid": _digits(row[3]), "coordinate_status": "crs_unconfirmed",
        })
    return {key: tuple(value) for key, value in exits.items()}


@lru_cache(maxsize=2)
def load_official_crosswalk(folder: Path) -> dict[str, tuple[dict[str, str], ...]]:
    """T-DATA 10055: API station code -> 10-digit BIS subway station ID."""
    index: dict[str, list[dict[str, str]]] = {}
    for row in _rows(folder / "metro_official_id_crosswalk.csv"):
        if len(row) < 5:
            continue
        code, station_id = _digits(row[0], 4), _digits(row[1], 10)
        if code is None or station_id is None:
            continue
        index.setdefault(code, []).append({"station_id_10": station_id, "api_line": row[2],
                                           "name": row[4]})
    return {key: tuple(value) for key, value in index.items()}


def candidate_exits_for_master(master_station_id: str, folder: Path) -> dict[str, Any]:
    """Require official crosswalk plus master name/line; exit coordinates stay unconfirmed."""
    if _digits(master_station_id, 4) is None:
        return {"status": "unconfirmed", "reason": "invalid_master_id", "candidates": []}
    try:
        crosswalk = load_official_crosswalk(folder)
        index = load_exit_candidates(folder)
    except (OSError, UnicodeError):
        return {"status": "unavailable", "reason": "source_file_missing", "candidates": []}
    master = next((row for row in load_stations() if row["station_id"] == master_station_id), None)
    if master is None:
        return {"status": "unconfirmed", "reason": "master_station_missing", "candidates": []}
    matches = [row for row in crosswalk.get(master_station_id, ())
               if _name(row["name"]) == _name(master["name"])
               and row["api_line"].isdecimal()
               and _line(master["line"]) == row["api_line"] + "호선"]
    if len(matches) != 1:
        return {"status": "unconfirmed", "reason": "crosswalk_ambiguous_or_mismatch", "candidates": []}
    station_id = matches[0]["station_id_10"]
    return {"status": "id_verified_crs_unconfirmed", "station_id_10": station_id,
            "reason": "exit_crs_unconfirmed", "candidates": list(index.get(station_id, ()))}


@lru_cache(maxsize=2)
def _bus_catalog(folder: Path) -> BusRouteLinkCatalog:
    return load_bus_route_catalog(folder)


def verified_bus_points(
    leg: Mapping[str, Any], identity: Mapping[str, Any], folder: Path,
    catalog: BusRouteLinkCatalog | None = None,
) -> dict[str, Any]:
    """Return BIS coordinates only after name/order/path identity and endpoint checks."""
    if identity.get("status") != "identified" or identity.get("basis") != "unique_bis_name_sequence_and_provider_path":
        return {"status": "unconfirmed", "reason": "bis_identity_unverified", "points": []}
    stop_ids = identity.get("stop_ids")
    stops = leg.get("stops")
    if not isinstance(stop_ids, list) or not isinstance(stops, list) or len(stop_ids) != len(stops) or len(stops) < 2:
        return {"status": "unconfirmed", "reason": "stop_sequence_missing", "points": []}
    if len(set(stop_ids)) != len(stop_ids) or any(_digits(code) is None for code in stop_ids):
        return {"status": "unconfirmed", "reason": "ambiguous_stop_ids", "points": []}
    try:
        source = catalog or _bus_catalog(folder)
    except (OSError, KeyError, ValueError, UnicodeError):
        return {"status": "unavailable", "reason": "bis_source_missing", "points": []}
    if any(not isinstance(stop, dict) or stop_name(stop.get("name")) != stop_name(source.stop_names.get(code))
           for stop, code in zip(stops, stop_ids, strict=True)):
        return {"status": "unconfirmed", "reason": "stop_sequence_name_mismatch", "points": []}
    path = leg.get("path")
    if not isinstance(path, list) or len(path) < 2:
        return {"status": "unconfirmed", "reason": "provider_path_missing", "points": []}
    try:
        endpoints = [(float(path[index][0]), float(path[index][1])) for index in (0, -1)]
        if any(point_distance_m(*endpoint, *source.stop_locations[code]) > MATCH_DISTANCE_M
               for endpoint, code in zip(endpoints, (stop_ids[0], stop_ids[-1]), strict=True)):
            return {"status": "unconfirmed", "reason": "provider_path_endpoint_mismatch", "points": []}
    except (KeyError, IndexError, TypeError, ValueError):
        return {"status": "unconfirmed", "reason": "provider_path_endpoint_invalid", "points": []}
    points = []
    for role, index in (("board", 0), ("alight", -1)):
        code, stop = stop_ids[index], stops[index]
        position = source.stop_locations.get(code)
        if (position is None or not isinstance(stop, dict)
                or stop_name(stop.get("name")) != stop_name(source.stop_names.get(code))):
            return {"status": "unconfirmed", "reason": "stop_name_or_position_mismatch", "points": []}
        lat, lng = stop.get("lat"), stop.get("lng")
        if lat is not None or lng is not None:
            if not (isinstance(lat, (int, float)) and isinstance(lng, (int, float))
                    and point_distance_m(float(lat), float(lng), *position) <= MAX_PROVIDER_STOP_OFFSET_M):
                return {"status": "unconfirmed", "reason": "provider_stop_offset", "points": []}
        points.append({"role": role, "source": "bis", "stop_id": code,
                       "lat": position[0], "lng": position[1],
                       "provider_coordinate_checked": lat is not None and lng is not None,
                       "walk_graph_status": "not_checked"})
    return {"status": "points_verified", "reason": None, "points": points}


def subway_entrance_points(stop: object, line: object, folder: Path) -> dict[str, Any]:
    """Match the station master but do not choose a specific exit without evidence."""
    station = match_station(stop, line)
    if station.get("status") != "matched":
        return {"status": "unconfirmed", "reason": station.get("reason"), "points": []}
    candidates = candidate_exits_for_master(station["station_id"], folder)
    return {"status": "unconfirmed", "reason": candidates["reason"],
            "station_id": station["station_id"], "candidate_exit_count": len(candidates["candidates"]),
            "points": []}


def default_data_folder() -> Path:
    configured = os.environ.get("ACCESS_CONNECTION_DATA_DIR")
    return Path(configured) if configured else Path(__file__).resolve().parents[3] / "output" / "open_data"
