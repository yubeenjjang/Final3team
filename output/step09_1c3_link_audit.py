"""Offline BIS/TOPIS public CSV identity audit; no route or API requests."""

import csv
import hashlib
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from api.services.bus_route_link_map import load_bus_route_catalog
from api.services.topis_road_catalog import load_topis_links


ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / "output" / "road_source"


def rows(name):
    with (FOLDER / name).open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def fingerprint(name):
    path = FOLDER / name
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return {"sha256": digest.hexdigest(),
            "local_file_mtime_utc": datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat()}


bus = load_bus_route_catalog(FOLDER)
service_rows = rows("service_links.csv")
standard_rows = rows("standard_links.csv")
services = {row["링크ID"]: row for row in service_rows}
standards = defaultdict(list)
for row in standard_rows:
    standards[row["표준링크ID"]].append(row)
eligible = load_topis_links(FOLDER / "service_links.csv", FOLDER / "standard_links.csv",
                            FOLDER / "service_link_vertices.csv")
eligible_standard = {row["standard_link_id"] for row in eligible}
eligible_service = {row["service_link_id"] for row in eligible}
bus_ids = {link_id for links in bus.links.values() for _, link_id in links}


def excluded_reason(code):
    matches = standards.get(code, [])
    if len(matches) != 1:
        return "ambiguous_standard_rows" if matches else "no_standard_row"
    service_id = matches[0]["링크ID"]
    service = services.get(service_id)
    if service is None:
        return "no_service_relation"
    if service.get("소통제공여부") != "Y":
        return "traffic_not_provided"
    if service.get("표준링크수") != "1":
        return "service_contains_multiple_standards"
    if (service.get("시작노드ID"), service.get("종료노드ID")) != (
            matches[0].get("시작노드ID"), matches[0].get("종료노드ID")):
        return "directed_nodes_disagree"
    return "grade_or_geometry_unverified"


routes = {}
for route_id in ("100100075", "100900003", "100100021"):
    ids = {link_id for _, link_id in bus.links[route_id]}
    reasons = Counter(excluded_reason(code) for code in ids if code in standards and code not in eligible_standard)
    routes[route_id] = {"unique_bus_link_ids": len(ids),
                        "eligible_standard_ids": len(ids & eligible_standard),
                        "eligible_service_alias_only": len((ids & eligible_service) - eligible_standard),
                        "raw_standard_but_not_eligible": len((ids & set(standards)) - eligible_standard),
                        "absent_from_raw_standard_and_service": len(ids - (set(standards) | set(services))),
                        "excluded_standard_reasons": dict(reasons)}

report = {"basis": "public CSV identity audit; full bus routes, not the four saved boarding intervals",
          "external_api_calls": 0,
          "files": {name: fingerprint(name) for name in (
              "bus_route_links.csv", "service_links.csv", "standard_links.csv", "service_link_vertices.csv")},
          "global": {"unique_bus_link_ids": len(bus_ids),
                     "bus_ids_in_raw_service": len(bus_ids & set(services)),
                     "bus_ids_in_raw_standard": len(bus_ids & set(standards)),
                     "bus_ids_in_eligible_standard": len(bus_ids & eligible_standard),
                     "bus_ids_in_eligible_service_alias_only": len((bus_ids & eligible_service) - eligible_standard),
                     "eligible_topis_links": len(eligible)},
          "identified_route_catalog_counts": routes}
target = ROOT / "output" / "step09_1c3_link_audit_result.json"
target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps({"global": report["global"], "routes": routes}, ensure_ascii=False))
