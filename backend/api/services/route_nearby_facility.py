"""Offline festival-side discovery and verification on normalized transit legs."""

import re
from math import isfinite
from api.providers.bus_crowding import MATCH_DISTANCE_M
from api.services import metro_map, metro_station_access as metro
from api.services.route_step49_kakao_adapter import _identify_bus_leg_with_gapped_path_fallback
from api.services.bus_route_link_map import BusRouteLinkCatalog
from api.services.route_road_mapping import _point
from api.services.seoul_areas import point_distance_m

# Allow two roadside stops per metro marker slot, without assuming actual pairs.
BUS_LIMIT = 24
_TMAP_BUS_PREFIX = re.compile(
    r"^\s*(?:서울\s*)?(?:(?:일반|간선|지선|광역|마을|심야|순환|공항|직행좌석|좌석|급행)"
    r"(?:\s*버스)?|버스)(?:[\s:·-]+|(?=\d))"
)
# ~1.2km bounding box around Seoul (37.5N) to skip distant stops before haversine.
_LAT_DELTA = 0.011
_LNG_DELTA = 0.014
_STOP_LINES_CACHE: dict[tuple[int, int, int], dict[str, tuple[str, ...]]] = {}
_NEARBY_CACHE: dict[tuple[int, int, int], dict[tuple[float, float], list[dict]]] = {}


def _catalog_key(catalog: BusRouteLinkCatalog) -> tuple[int, int, int]:
    return (id(catalog), len(catalog.stop_locations), len(catalog.stops))


def _stop_lines_index(catalog: BusRouteLinkCatalog) -> dict[str, tuple[str, ...]]:
    ckey = _catalog_key(catalog)
    cached = _STOP_LINES_CACHE.get(ckey)
    if cached is not None:
        return cached
    lines: dict[str, set[str]] = {}
    for route, sequence in catalog.stops.items():
        name = catalog.names.get(route)
        if not name:
            continue
        for _, code, _ in sequence:
            if code:
                lines.setdefault(code, set()).add(name)
    built = {code: tuple(sorted(names)) for code, names in lines.items()}
    if len(_STOP_LINES_CACHE) >= 8:
        _STOP_LINES_CACHE.clear()
    _STOP_LINES_CACHE[ckey] = built
    return built


def _nearby_bus_stops(lat: float, lng: float, catalog: BusRouteLinkCatalog) -> list[dict]:
    ckey = _catalog_key(catalog)
    key = (round(lat, 5), round(lng, 5), id(point_distance_m))
    if len(_NEARBY_CACHE) >= 8 and ckey not in _NEARBY_CACHE:
        _NEARBY_CACHE.clear()
    per_catalog = _NEARBY_CACHE.setdefault(ckey, {})
    cached = per_catalog.get(key)
    if cached is not None:
        return [dict(item, lines=list(item["lines"])) for item in cached]
    nearby = []
    for code, position in catalog.stop_locations.items():
        if not code or not catalog.stop_names.get(code) or _point(position) is None:
            continue
        y, x = position
        if abs(y - lat) > _LAT_DELTA or abs(x - lng) > _LNG_DELTA:
            continue
        distance = point_distance_m(lat, lng, y, x)
        if distance <= metro_map.RADIUS_M:
            nearby.append((distance, code))
    buses = []
    if nearby:
        selected = sorted(nearby)[:BUS_LIMIT]
        stop_lines = _stop_lines_index(catalog)
        for distance, code in selected:
            y, x = catalog.stop_locations[code]
            buses.append({"facility_id": code, "name": catalog.stop_names[code],
                          "lat": y, "lng": x, "distance_m": round(distance, 1),
                          "lines": list(stop_lines.get(code, ()))})
    if len(per_catalog) < 128:
        per_catalog[key] = [dict(item, lines=tuple(item["lines"])) for item in buses]
    return buses


def nearby_facilities(lat: float, lng: float, catalog: BusRouteLinkCatalog | None = None) -> dict:
    """Discovery limits apply only to lists. A stop can serve multiple lines."""
    if _point((lat, lng)) is None:
        return _unknown("invalid_festival_coordinates")
    stations = [dict(row, facility_id=row["station_id"]) for row in metro_map._nearby(lat, lng)]
    buses = _nearby_bus_stops(lat, lng, catalog) if catalog is not None else []
    return {"subway": stations, "bus": buses, "bus_catalog_available": catalog is not None}


def _unknown(reason: str) -> dict:
    return {"status": "facility_unverified", "reason": reason}


def _subway(leg: dict, index: int) -> dict:
    if not metro._line(leg.get("line")):
        return _unknown("missing_line")
    path = leg.get("path")
    if not isinstance(path, list) or len(path) < 2 or not all(map(_point, path)):
        return _unknown("invalid_route_path")
    endpoints = []
    for role, stop, point in (("board", leg["stops"][0], path[0]),
                              ("alight", leg["stops"][-1], path[-1])):
        if not isinstance(stop, dict):
            return _unknown("missing_station_name")
        probe = dict(stop)
        # STEP 49 already uses the provider's own path endpoint as a proxy.
        # A partial or conflicting supplied coordinate is never overwritten.
        uses_path = probe.get("lat") is None and probe.get("lng") is None
        if uses_path:
            probe["lat"], probe["lng"] = point
        station = metro.match_station(probe, leg["line"], include_diagnostic=True)
        if station["status"] != "matched":
            return {**_unknown(station["reason"]), "diagnostic": {
                "endpoint_role": role,
                "coordinate_source": "path_endpoint" if uses_path else "stop",
                **station.get("diagnostic", {}),
            }}
        # TMAP stationID belongs to the provider, not the official station catalog.
        if (leg.get("transit_id_source") != "tmap" and stop.get("id") is not None
                and str(stop["id"]) != station["station_id"]):
            return _unknown("station_id_mismatch")
        if stop.get("station_id_verified") is True and stop.get("station_id") != station["station_id"]:
            return _unknown("station_id_mismatch")
        endpoints.append(station)
    start, end = endpoints
    if start["station_id"] == end["station_id"]:
        return _unknown("ambiguous_direction")
    for point, expected, other in ((path[0], start, end), (path[-1], end, start)):
        distance = point_distance_m(*point, expected["lat"], expected["lng"])
        if (distance > metro.MAX_MATCH_DISTANCE_M
                or distance >= point_distance_m(*point, other["lat"], other["lng"])):
            return _unknown("path_direction_mismatch")
    target = endpoints[index]
    return {"facility_id": target["station_id"], "name": target["name"],
            "lat": target["lat"], "lng": target["lng"], "line": target["line"],
            "direction": (start["station_id"], end["station_id"])}


def _bus(leg: dict, index: int, catalog: BusRouteLinkCatalog | None) -> dict:
    if catalog is None:
        return _unknown("missing_bus_catalog")
    match_leg = leg
    if leg.get("transit_id_source") == "tmap":
        # Remove known bus category prefixes without inferring a route number.
        # BIS still requires a unique ordered sequence and matching geometry.
        line = leg.get("line")
        if isinstance(line, str):
            line = _TMAP_BUS_PREFIX.sub("", line)
        match_leg = {k: v for k, v in leg.items() if k != "route_id"}
        match_leg["line"] = line
        match_leg["stops"] = [
            {k: v for k, v in stop.items() if k != "id"} if isinstance(stop, dict) else stop
            for stop in leg["stops"]
        ]
    match = _identify_bus_leg_with_gapped_path_fallback(match_leg, catalog)
    if match["status"] != "identified":
        return {**_unknown(match["reason"]), "diagnostic": match.get("diagnostic")}
    ids = match["stop_ids"]
    for stop, code in zip(leg["stops"], ids, strict=True):
        if "lat" in stop or "lng" in stop:
            point = _point((stop.get("lat"), stop.get("lng")))
            if not point or point_distance_m(*point, *catalog.stop_locations[code]) > MATCH_DISTANCE_M:
                return _unknown("bus_coordinates_mismatch")
    target = ids[index]
    lat, lng = catalog.stop_locations[target]
    route = match["route_id"]
    return {"facility_id": target, "name": catalog.stop_names[target], "lat": lat, "lng": lng,
            "route_id": route, "line": catalog.names[route], "direction": (ids[0], ids[-1])}


def identify_facility(candidate: dict, trip: str, lat: float, lng: float,
                      catalog: BusRouteLinkCatalog | None = None) -> dict:
    """Direction is the ordered pair of boarding and alighting IDs on one leg."""
    if trip not in ("visit", "return"):
        return _unknown("invalid_trip")
    if _point((lat, lng)) is None:
        return _unknown("invalid_festival_coordinates")
    legs = candidate.get("legs")
    if not isinstance(legs, list):
        return _unknown("missing_legs")
    index = -1 if trip == "visit" else 0
    for leg in reversed(legs) if index == -1 else legs:
        if not isinstance(leg, dict) or leg.get("mode") not in ("walk", "subway", "bus"):
            return _unknown("unsupported_leg")
        mode = leg["mode"]
        if mode == "walk":
            continue
        stops = leg.get("stops")
        if not isinstance(stops, list) or len(stops) < 2:
            return _unknown("missing_stop_sequence")
        facility = _subway(leg, index) if mode == "subway" else _bus(leg, index, catalog)
        if "reason" in facility:
            return facility
        distance = point_distance_m(lat, lng, facility["lat"], facility["lng"])
        if distance > metro_map.RADIUS_M:
            return _unknown("outside_radius")
        return {**facility, "status": "identified", "mode": mode,
                "role": "alight" if index == -1 else "board", "distance_m": round(distance, 1)}
    return _unknown("no_transit")

FESTIVAL_WALK_ENDPOINT_M = 100


def festival_walk_failure(candidate: dict, trip: str, festival_lat: float,
                               festival_lng: float, facility: dict,
                               other_endpoint: tuple[float, float] | None = None) -> dict | None:
    """Return the failed connection check, or None for a verified route."""
    legs = candidate.get("legs")
    if not isinstance(legs, list) or len(legs) < 2:
        return {"check": "missing_legs"}
    walk = legs[-1] if trip == "visit" else legs[0] if trip == "return" else None
    if not isinstance(walk, dict) or walk.get("mode") != "walk":
        return {"check": "missing_festival_walk"}
    path = walk.get("path")
    if not isinstance(path, list) or len(path) < 2 or not all(map(_point, path)):
        return {"check": "invalid_walk_path"}
    duration = walk.get("duration_min")
    if isinstance(duration, bool) or not isinstance(duration, (int, float)) or duration <= 0:
        return {"check": "invalid_walk_duration"}
    for index, leg in enumerate(legs):
        if not isinstance(leg, dict) or not isinstance(leg.get("path"), list):
            return {"check": "invalid_leg_path", "leg_index": index}
        segment = leg["path"]
        if len(segment) < 2 or not all(map(_point, segment)):
            return {"check": "invalid_leg_path", "leg_index": index}
        minutes = leg.get("duration_min")
        if isinstance(minutes, bool) or not isinstance(minutes, (int, float)) or not isfinite(minutes) or minutes <= 0:
            return {"check": "invalid_leg_duration", "leg_index": index}
    for index, (before, after) in enumerate(zip(legs, legs[1:])):
        distance = point_distance_m(*before["path"][-1], *after["path"][0])
        if distance > FESTIVAL_WALK_ENDPOINT_M:
            return {"check": "leg_join", "leg_index": index, "distance_m": round(distance, 1)}
    if other_endpoint is not None:
        other = legs[0]["path"][0] if trip == "visit" else legs[-1]["path"][-1]
        distance = point_distance_m(*other, *other_endpoint)
        if distance > FESTIVAL_WALK_ENDPOINT_M:
            return {"check": "other_endpoint", "distance_m": round(distance, 1)}
    start, end = (path[0], path[-1]) if trip == "visit" else (path[-1], path[0])
    for check, distance in (
        ("facility_endpoint", point_distance_m(*start, facility["lat"], facility["lng"])),
        ("festival_endpoint", point_distance_m(*end, festival_lat, festival_lng)),
    ):
        if distance > FESTIVAL_WALK_ENDPOINT_M:
            return {"check": check, "distance_m": round(distance, 1)}
    return None


def has_verified_festival_walk(candidate: dict, trip: str, festival_lat: float,
                               festival_lng: float, facility: dict,
                               other_endpoint: tuple[float, float] | None = None) -> bool:
    return festival_walk_failure(candidate, trip, festival_lat, festival_lng,
                                 facility, other_endpoint) is None
