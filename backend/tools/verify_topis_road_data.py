"""Verify locally installed public TOPIS link CSVs without network calls."""

import argparse
import csv
import hashlib
import json
from pathlib import Path

from api.services.topis_road_catalog import load_topis_links
from api.services.bus_route_link_map import load_bus_route_catalog


REQUIRED = {
    "service_links.csv": {"링크ID", "시작노드ID", "종료노드ID", "표준링크수", "소통제공여부"},
    "standard_links.csv": {"표준링크ID", "링크ID", "시작노드ID", "종료노드ID", "도로유형코드명"},
    "service_link_vertices.csv": {"링크ID", "Vertex순서", "X좌표", "Y좌표", "Vertex사용구분코드명"},
    "bus_routes.csv": {"노선ID", "노선명"},
    "bus_route_links.csv": {"노선ID", "링크순번", "링크ID"},
    "bus_route_nodes.csv": {"노선ID", "노드순번", "노드ID", "링크순번"},
    "bus_stops.csv": {"정류장ID", "좌표X", "좌표Y"},
}


def verify(folder: Path) -> dict:
    files = {}
    for name, required in REQUIRED.items():
        path = folder / name
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            fields = {field.lstrip("\ufeff") for field in (reader.fieldnames or ())}
            if not required <= fields:
                raise ValueError(f"{name}: missing required fields {sorted(required - fields)}")
            count = sum(1 for _ in reader)
        if not count:
            raise ValueError(f"{name}: empty file")
        files[name] = {"rows": count, "sha256": digest.hexdigest()}
    eligible = len(load_topis_links(folder / "service_links.csv", folder / "standard_links.csv",
                                    folder / "service_link_vertices.csv"))
    if not eligible:
        raise ValueError("no eligible one-to-one directed links")
    bus = load_bus_route_catalog(folder)
    if not bus.names or not bus.links or not bus.stops or not bus.stop_locations:
        raise ValueError("no eligible bus route links, stops or locations")
    return {"files": files, "eligible_links": eligible,
            "bus_routes": len(bus.names), "bus_routes_with_links": len(bus.links),
            "bus_routes_with_stops": len(bus.stops)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    print(json.dumps(verify(parser.parse_args().folder), ensure_ascii=False, indent=2))
