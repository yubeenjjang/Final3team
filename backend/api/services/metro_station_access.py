"""Match route subway boarding/alighting points to the official station master."""

import json
import re
import unicodedata
from functools import lru_cache
from math import isfinite
from pathlib import Path
from typing import Any

from api.services.seoul_areas import point_distance_m

_MASTER = Path(__file__).resolve().parents[1] / "data" / "seoul_metro_station_positions.json"
MAX_MATCH_DISTANCE_M = 500
_LINE_NUMBER = re.compile(r"^(?:(?:수도권|서울|지하철))*([1-9])호선$")


def _name(value: object) -> str:
    if not isinstance(value, str):
        return ""
    text = unicodedata.normalize("NFKC", value).strip()
    text = re.sub(r"\([^)]*\)$", "", text).removesuffix("역")
    return "".join(char for char in text.casefold() if char.isalnum())


def _line(value: object) -> str:
    if not isinstance(value, str):
        return ""
    text = "".join(unicodedata.normalize("NFKC", value).split())
    number = _LINE_NUMBER.search(text)
    if number:
        return number.group(1) + "호선"
    return "".join(char for char in text.casefold() if char.isalnum())


@lru_cache(maxsize=1)
def load_stations() -> tuple[dict[str, Any], ...]:
    document = json.loads(_MASTER.read_text(encoding="utf-8"))
    return tuple(document["stations"])


def match_station(stop: object, line: object, stations: tuple[dict[str, Any], ...] | None = None,
                  *, include_diagnostic: bool = False) -> dict[str, Any]:
    if not isinstance(stop, dict) or not _name(stop.get("name")):
        return {"status": "unknown", "reason": "missing_station_name"}
    lat, lng = stop.get("lat"), stop.get("lng")
    if not (isinstance(lat, (int, float)) and isinstance(lng, (int, float))
            and isfinite(lat) and isfinite(lng) and 33 <= lat <= 39 and 124 <= lng <= 132):
        return {"status": "unknown", "reason": "missing_station_coordinates"}
    route_line = _line(line)
    name = _name(stop["name"])
    station_rows = stations if stations is not None else load_stations()
    same_name = [station for station in station_rows if _name(station["name"]) == name]
    same_line = [station for station in same_name if not route_line or _line(station["line"]) == route_line]
    # T-DATA uses the infrastructure name for the Gyeongbu section of Line 1.
    # Prefer an explicit Line 1 record when both labels exist, as at Seoul Station.
    if not same_line and route_line == "1호선":
        same_line = [station for station in same_name if _line(station["line"]) == "경부선"]
    candidates = []
    nearest_distance = None
    for station in same_line:
        distance = point_distance_m(lat, lng, station["lat"], station["lng"])
        nearest_distance = distance if nearest_distance is None else min(nearest_distance, distance)
        if distance <= MAX_MATCH_DISTANCE_M:
            candidates.append((distance, station))
    if len(candidates) != 1:
        result = {"status": "ambiguous" if candidates else "unknown",
                  "reason": "multiple_station_matches" if candidates else "no_station_match"}
        if include_diagnostic:
            result["diagnostic"] = {
                "check": ("multiple_candidates" if candidates else "distance" if same_line
                          else "line" if same_name else "name"),
                "name_matches": len(same_name),
                "line_matches": len(same_line),
                "within_distance_matches": len(candidates),
                "nearest_distance_m": round(nearest_distance, 1) if nearest_distance is not None else None,
            }
        return result
    distance, station = candidates[0]
    return {"status": "matched", "station_id": station["station_id"], "name": station["name"],
            "line": station["line"], "lat": station["lat"], "lng": station["lng"],
            "distance_m": round(distance, 1)}


def access_points_for_candidate(
    candidate: dict[str, Any], stations: tuple[dict[str, Any], ...] | None = None,
) -> list[dict[str, Any]]:
    points = []
    for leg_index, leg in enumerate(candidate.get("legs") or []):
        if not isinstance(leg, dict) or leg.get("mode") != "subway":
            continue
        stops = leg.get("stops")
        if not isinstance(stops, list) or len(stops) < 2:
            points.append({"leg_index": leg_index, "role": "board", "status": "unknown",
                           "reason": "missing_stop_sequence"})
            continue
        for role, stop in (("board", stops[0]), ("alight", stops[-1])):
            points.append({"leg_index": leg_index, "role": role,
                           **match_station(stop, leg.get("line"), stations)})
    return points
