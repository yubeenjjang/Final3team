"""Diagnostic STEP 07 bus-to-road geometry candidates; never a road score."""

import asyncio
from collections import Counter, defaultdict
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import datetime, timedelta, timezone
from math import acos, cos, hypot, isfinite, radians
from typing import Any

from api.services.seoul_areas import SeoulAreaCatalog, classify_areas, load_catalog, point_distance_m

MAX_AREA_LOOKUPS = 8
SAMPLE_STEP_M = 10.0
MAX_DISTANCE_M = 20.0
MAX_ANGLE_DEGREES = 30.0
WINDOW_M = 250.0
MIN_WINDOW_OVERLAP = 0.70
STALE_AFTER = timedelta(minutes=15)


def _point(value: object, *, geojson: bool = False) -> tuple[float, float] | None:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None
    first, second = value
    if (isinstance(first, bool) or isinstance(second, bool)
            or not isinstance(first, (int, float)) or not isinstance(second, (int, float))
            or not isfinite(first) or not isfinite(second)):
        return None
    lat, lng = (second, first) if geojson else (first, second)
    return (float(lat), float(lng)) if -90 <= lat <= 90 and -180 <= lng <= 180 else None


def _xy(point: tuple[float, float], latitude: float) -> tuple[float, float]:
    return point[1] * 111320 * cos(radians(latitude)), point[0] * 111120


def _near_segment(point, a, b, direction) -> tuple[float, float]:
    latitude = point[0]
    px, py = _xy(point, latitude)
    ax, ay = _xy(a, latitude)
    bx, by = _xy(b, latitude)
    dx, dy = bx - ax, by - ay
    norm = hypot(dx, dy)
    if norm == 0:
        return float("inf"), 180.0
    fraction = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / norm ** 2))
    distance = hypot(px - ax - fraction * dx, py - ay - fraction * dy)
    vx, vy = direction
    cosine = max(-1.0, min(1.0, (vx * dx + vy * dy) / (hypot(vx, vy) * norm)))
    return distance, acos(cosine) * 180 / 3.141592653589793


def _samples(path: list[tuple[float, float]]) -> list[dict[str, Any]]:
    result = []
    position = 0.0
    for a, b in zip(path, path[1:]):
        length = point_distance_m(*a, *b)
        if length <= 0:
            continue
        count = max(1, round(length / SAMPLE_STEP_M))
        ax, ay = _xy(a, (a[0] + b[0]) / 2)
        bx, by = _xy(b, (a[0] + b[0]) / 2)
        for index in range(count):
            fraction = (index + 0.5) / count
            result.append({"point": (a[0] + (b[0] - a[0]) * fraction,
                                     a[1] + (b[1] - a[1]) * fraction),
                           "direction": (bx - ax, by - ay), "length": length / count,
                           "position": position + length * fraction,
                           "segment": len(result)})
        position += length
    return result


def _features(readings: Mapping[str, Mapping[str, Any]], now: datetime):
    links: dict[str, dict[str, Any]] = {}
    states = {}
    for code, reading in readings.items():
        status = reading.get("status") if isinstance(reading, Mapping) else None
        raw_time = reading.get("observed_at") if isinstance(reading, Mapping) else None
        try:
            observed = datetime.fromisoformat(raw_time) if isinstance(raw_time, str) else None
            age = now - observed.astimezone(now.tzinfo) if observed and observed.tzinfo else None
        except (ValueError, TypeError):
            age = None
        state = ("stale" if status == "stale" or age is not None and (age < timedelta(0) or age > STALE_AFTER)
                 else "available" if status == "ok" and age is not None else "unknown")
        states[code] = state
        for feature in reading.get("features", []) if isinstance(reading, Mapping) else []:
            geometry = feature.get("geometry", {}) if isinstance(feature, Mapping) else {}
            props = feature.get("properties", {}) if isinstance(feature, Mapping) else {}
            points = [_point(value, geojson=True) for value in geometry.get("coordinates", [])]
            link_id = props.get("link_id")
            if (geometry.get("type") != "LineString" or not link_id or len(points) < 2
                    or any(point is None for point in points)):
                continue
            key = str(link_id)
            # A repeated LINK_ID across area responses is one physical candidate.
            if key not in links or states.get(links[key]["area_id"]) != "available" and state == "available":
                links[key] = {"link_id": key, "area_id": code, "path": points,
                              "level": props.get("congest_level"), "observed_at": raw_time,
                              "state": state, "source": props.get("source", "seoul_citydata")}
    return links, states


def _map_samples(samples: list[dict[str, Any]], links: Mapping[str, dict[str, Any]]):
    for sample in samples:
        if sample.get("area_id") is None:
            sample.update(near=False, link=None, distance_m=None, angle_degrees=None,
                          reason="outside_observation_areas")
            continue
        near = []
        directed = []
        for link in links.values():
            best = min((_near_segment(sample["point"], a, b, sample["direction"])
                        for a, b in zip(link["path"], link["path"][1:])), default=(float("inf"), 180.0))
            if best[0] <= MAX_DISTANCE_M:
                near.append((link, *best))
                if best[1] <= MAX_ANGLE_DEGREES and link["state"] == "available":
                    directed.append((link, *best))
        sample["near"] = bool(near)
        sample["link"] = directed[0][0]["link_id"] if len(directed) == 1 and len(near) == 1 else None
        sample["distance_m"] = directed[0][1] if sample["link"] else None
        sample["angle_degrees"] = directed[0][2] if sample["link"] else None
        sample["reason"] = (None if sample["link"] else "outside_observation_areas" if sample.get("area_id") is None
                            else "multiple_or_parallel_links" if len(near) > 1
                            else "opposite_direction" if near and all(item[2] > MAX_ANGLE_DEGREES for item in near)
                            else "stale_observation" if near and all(item[0]["state"] == "stale" for item in near)
                            else "no_nearby_link")
    for sample in samples:
        link_id = sample["link"]
        if link_id is None:
            sample["accepted"] = False
            continue
        nearby = [other for other in samples if abs(other["position"] - sample["position"]) <= WINDOW_M / 2]
        denominator = sum(other["length"] for other in nearby)
        overlap = sum(other["length"] for other in nearby if other["link"] == link_id)
        sample["window_overlap"] = overlap / denominator if denominator else 0.0
        sample["accepted"] = sample["window_overlap"] >= MIN_WINDOW_OVERLAP
        if not sample["accepted"]:
            sample["reason"] = "insufficient_continuous_overlap"


async def evaluate_bus_road_mapping(
    candidates: Sequence[Mapping[str, Any]],
    get_area: Callable[[str], Awaitable[Mapping[str, Any]]],
    *,
    catalog: SeoulAreaCatalog | None = None,
    related_area_ids: Sequence[str] = (),
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Find geometry candidates only; R is always null and excluded from scores."""
    catalog = catalog or load_catalog()
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    planned = []
    area_lengths: Counter[str] = Counter()
    for candidate in candidates:
        legs = []
        for index, leg in enumerate(candidate.get("legs") or []):
            if not isinstance(leg, Mapping) or leg.get("mode") != "bus":
                continue
            raw = leg.get("path")
            path = [_point(value) for value in raw] if isinstance(raw, list) else []
            if len(path) < 2 or any(point is None for point in path):
                legs.append((index, None, []))
                continue
            samples = _samples(path)
            for sample in samples:
                matched = classify_areas(*sample["point"], catalog.areas, boundary_margin_m=0).auto_areas
                if len(matched) == 1:
                    sample["area_id"] = matched[0].code
                    area_lengths[matched[0].code] += sample["length"]
            legs.append((index, path, samples))
        planned.append((candidate.get("candidate_id"), legs))
    ordered = [code for code, _ in area_lengths.most_common()]
    ordered += [code for code in related_area_ids if catalog.get(code) and code not in ordered]
    selected = ordered[:MAX_AREA_LOOKUPS]

    async def fetch(code):
        try:
            return code, await get_area(code)
        except Exception:
            return code, {"status": "unavailable", "features": []}

    readings = dict(await asyncio.gather(*(fetch(code) for code in selected)))
    links, states = _features(readings, now)
    results = []
    for candidate_id, legs in planned:
        diagnostics = []
        total = near_length = candidate_length = 0.0
        reasons: Counter[str] = Counter()
        for index, path, samples in legs:
            if path is None:
                diagnostics.append({"leg_index": index, "status": "unknown", "reason": "missing_bus_geometry"})
                reasons["missing_bus_geometry"] += 1
                continue
            _map_samples(samples, links)
            length = sum(sample["length"] for sample in samples)
            near = sum(sample["length"] for sample in samples if sample["near"])
            accepted = sum(sample["length"] for sample in samples if sample["accepted"])
            total += length
            near_length += near
            candidate_length += accepted
            reasons.update(sample["reason"] for sample in samples if sample["reason"])
            per_link = defaultdict(lambda: {"length_m": 0.0, "minimum_window_overlap": 1.0,
                                           "maximum_distance_m": 0.0, "maximum_angle_degrees": 0.0})
            for sample in samples:
                if not sample["accepted"]:
                    continue
                item = per_link[sample["link"]]
                item["length_m"] += sample["length"]
                item["minimum_window_overlap"] = min(item["minimum_window_overlap"], sample["window_overlap"])
                item["maximum_distance_m"] = max(item["maximum_distance_m"], sample["distance_m"])
                item["maximum_angle_degrees"] = max(item["maximum_angle_degrees"], sample["angle_degrees"])
            evidence = [{"link_id": code, "IDX": links[code]["level"], "area_id": links[code]["area_id"],
                         "source": links[code]["source"], "observed_at": links[code]["observed_at"],
                         **values} for code, values in per_link.items()]
            diagnostics.append({"leg_index": index, "status": "unknown", "bus_length_m": round(length, 2),
                                "nearby_length_m": round(near, 2), "geometry_candidate_length_m": round(accepted, 2),
                                "links": evidence, "reason": "geometry_only_grade_and_link_identity_unverified"})
        status = "not_applicable" if not legs else "unknown"
        results.append({"candidate_id": candidate_id, "status": status, "R": None,
                        "included_in_score": False, "mapping_uncertainty": "grade_and_link_identity_unverified",
                        "bus_length_m": round(total, 2), "nearby_link_length_m": round(near_length, 2),
                        "geometry_candidate_length_m": round(candidate_length, 2),
                        "geometry_candidate_ratio": round(candidate_length / total, 4) if total else None,
                        "unmapped_length_m": round(max(0.0, total - candidate_length), 2),
                        "selected_area_ids": selected, "area_reading_states": states,
                        "area_limit_reached": len(ordered) > MAX_AREA_LOOKUPS,
                        "unmapped_reasons": dict(reasons), "legs": diagnostics})
    return results
