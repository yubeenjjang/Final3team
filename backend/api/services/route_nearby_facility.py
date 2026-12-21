"""Offline festival-side discovery and verification on normalized transit legs."""

from math import isfinite
from api.providers.bus_crowding import MATCH_DISTANCE_M
from api.services import metro_map, metro_station_access as metro
from api.services.route_step49_kakao_adapter import _identify_bus_leg_with_gapped_path_fallback
from api.services.bus_route_link_map import BusRouteLinkCatalog
from api.services.route_road_mapping import _point
from api.services.seoul_areas import point_distance_m

# Allow two roadside stops per metro marker slot, without assuming actual pairs.
BUS_LIMIT = 24


def nearby_facilities(lat: float, lng: float, catalog: BusRouteLinkCatalog | None = None) -> dict:
    """Discovery limits apply only to lists. A stop can serve multiple lines."""
    if _point((lat, lng)) is None:
        return _unknown("invalid_festival_coordinates")
    stations = [dict(row, facility_id=row["station_id"]) for row in metro_map._nearby(lat, lng)]
    nearby = []
    if catalog is not None:
        for code, position in catalog.stop_locations.items():
            if not code or not catalog.stop_names.get(code) or _point(position) is None:
                continue
            distance = point_distance_m(lat, lng, *position)
            if distance <= metro_map.RADIUS_M:
                nearby.append((distance, code))
    buses = []
    if catalog is not None and nearby:
        selected = sorted(nearby)[:BUS_LIMIT]
        lines = {code: set() for _, code in selected}
        for route, sequence in catalog.stops.items():
            if catalog.names.get(route):
                for _, code, _ in sequence:
                    if code in lines:
                        lines[code].add(catalog.names[route])
        for distance, code in selected:
            y, x = catalog.stop_locations[code]
            buses.append({"facility_id": code, "name": catalog.stop_names[code],
                          "lat": y, "lng": x, "distance_m": round(distance, 1),
                          "lines": sorted(lines[code])})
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
    for stop, point in ((leg["stops"][0], path[0]), (leg["stops"][-1], path[-1])):
        if not isinstance(stop, dict):
            return _unknown("missing_station_name")
        probe = dict(stop)
        # STEP 49 already uses the provider's own path endpoint as a proxy.
        # A partial or conflicting supplied coordinate is never overwritten.
        if probe.get("lat") is None and probe.get("lng") is None:
            probe["lat"], probe["lng"] = point
        station = metro.match_station(probe, leg["line"])
        if station["status"] != "matched":
            return _unknown(station["reason"])
        if stop.get("id") is not None and str(stop["id"]) != station["station_id"]:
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
    match = _identify_bus_leg_with_gapped_path_fallback(leg, catalog)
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


def has_verified_festival_walk(candidate: dict, trip: str, festival_lat: float,
                               festival_lng: float, facility: dict,
                               other_endpoint: tuple[float, float] | None = None) -> bool:
    """Require a provider-supplied walking leg joining the festival and stop."""
    legs = candidate.get("legs")
    if not isinstance(legs, list) or len(legs) < 2:
        return False
    walk = legs[-1] if trip == "visit" else legs[0] if trip == "return" else None
    if not isinstance(walk, dict) or walk.get("mode") != "walk":
        return False
    path = walk.get("path")
    if not isinstance(path, list) or len(path) < 2 or not all(map(_point, path)):
        return False
    duration = walk.get("duration_min")
    if isinstance(duration, bool) or not isinstance(duration, (int, float)) or duration <= 0:
        return False
    for leg in legs:
        if not isinstance(leg, dict) or not isinstance(leg.get("path"), list):
            return False
        segment = leg["path"]
        if len(segment) < 2 or not all(map(_point, segment)):
            return False
        minutes = leg.get("duration_min")
        if isinstance(minutes, bool) or not isinstance(minutes, (int, float)) or not isfinite(minutes) or minutes <= 0:
            return False
    for before, after in zip(legs, legs[1:]):
        if point_distance_m(*before["path"][-1], *after["path"][0]) > FESTIVAL_WALK_ENDPOINT_M:
            return False
    if other_endpoint is not None:
        other = legs[0]["path"][0] if trip == "visit" else legs[-1]["path"][-1]
        if point_distance_m(*other, *other_endpoint) > FESTIVAL_WALK_ENDPOINT_M:
            return False
    start, end = (path[0], path[-1]) if trip == "visit" else (path[-1], path[0])
    return (point_distance_m(*start, facility["lat"], facility["lng"]) <= FESTIVAL_WALK_ENDPOINT_M
            and point_distance_m(*end, festival_lat, festival_lng) <= FESTIVAL_WALK_ENDPOINT_M)
