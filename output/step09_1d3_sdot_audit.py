"""Offline S-DoT sensor location audit; proximity never means observation."""
from __future__ import annotations

import json
import sys
from collections import Counter
from dataclasses import dataclass
from math import cos, radians, sqrt
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from api.services.seoul_areas import classify_areas, load_catalog  # noqa: E402

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
SOURCE = ROOT / "output/sdot_source/seoul_sdot_sensor_locations_2025-11-13.xlsx"


@dataclass(frozen=True)
class Sensor:
    sensor_id: str
    latitude: float
    longitude: float


def read_sensors(path: Path) -> tuple[list[Sensor], dict[str, int]]:
    with ZipFile(path) as archive:
        strings = ["".join(item.itertext()) for item in ElementTree.fromstring(
            archive.read("xl/sharedStrings.xml")).findall("m:si", NS)]
        sheet = ElementTree.fromstring(archive.read("xl/worksheets/sheet1.xml"))
    sensors: list[Sensor] = []
    reasons: Counter[str] = Counter()
    seen: set[str] = set()
    for row in sheet.findall(".//m:row", NS)[1:]:
        cells: dict[str, str] = {}
        for cell in row.findall("m:c", NS):
            value = cell.find("m:v", NS)
            if value is not None:
                raw = value.text or ""
                cells[cell.attrib["r"].rstrip("0123456789")] = strings[int(raw)] if cell.get("t") == "s" else raw
        sensor_id = cells.get("C", "").strip()
        if not sensor_id:
            reasons["missing_id"] += 1
            continue
        try:
            latitude, longitude = float(cells["E"]), float(cells["F"])
        except (KeyError, ValueError):
            reasons["missing_coordinate"] += 1
            continue
        if not 37.0 <= latitude <= 38.0 or not 126.0 <= longitude <= 128.0:
            reasons["invalid_coordinate"] += 1
            continue
        if sensor_id in seen:
            reasons["duplicate_id"] += 1
            continue
        seen.add(sensor_id)
        sensors.append(Sensor(sensor_id, latitude, longitude))
    return sensors, dict(reasons)


def point_to_path_m(sensor: Sensor, path: list[tuple[float, float]]) -> float | None:
    """Shortest planar point-to-polyline distance, for reference only."""
    if len(path) < 2:
        return None
    lat_scale = 111_132.0
    lng_scale = 111_320.0 * cos(radians(sensor.latitude))
    closest = float("inf")
    for (a_lat, a_lng), (b_lat, b_lng) in zip(path, path[1:]):
        ax, ay = (a_lng - sensor.longitude) * lng_scale, (a_lat - sensor.latitude) * lat_scale
        bx, by = (b_lng - sensor.longitude) * lng_scale, (b_lat - sensor.latitude) * lat_scale
        dx, dy = bx - ax, by - ay
        t = max(0.0, min(1.0, -(ax * dx + ay * dy) / (dx * dx + dy * dy))) if dx or dy else 0.0
        closest = min(closest, sqrt((ax + t * dx) ** 2 + (ay + t * dy) ** 2))
    return closest


def proximity_counts(sensors: list[Sensor], path: list[tuple[float, float]]) -> dict[str, int]:
    distances = [point_to_path_m(sensor, path) for sensor in sensors]
    return {f"within_{radius}_m": sum(d is not None and d <= radius for d in distances)
            for radius in (50, 100, 200)}


def audit(path: Path = SOURCE) -> dict[str, object]:
    sensors, rejects = read_sensors(path)
    counts: Counter[str] = Counter()
    for sensor in sensors:
        c = classify_areas(sensor.latitude, sensor.longitude, load_catalog().areas)
        label = ("single_area_inside" if len(c.auto_areas) == 1 else
                 "overlapping_areas" if c.auto_areas else
                 "boundary_ambiguous" if c.near_boundary else "outside_121_areas")
        counts[label] += 1
    return {
        "source": "Seoul Open Data OA-15964, location XLSX 2025-11-13",
        "valid_unique_sensors": len(sensors),
        "rejected_rows": rejects,
        "sensor_area_counts": {k: counts[k] for k in (
            "single_area_inside", "overlapping_areas", "boundary_ambiguous", "outside_121_areas")},
        "real_route_proximity": "unavailable_no_provider_walk_polyline",
        "additional_observed_walk_m": None,
    }


if __name__ == "__main__":
    print(json.dumps(audit(), ensure_ascii=False, indent=2))
