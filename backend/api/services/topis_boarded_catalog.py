"""Conservative TOPIS 1:N service links for complete boarded bus intervals.

TrafficInfo measures a service link. A subset of its standard links is never
eligible to receive that service-level value.
"""

from collections import defaultdict
from pathlib import Path
from typing import Any

from api.services.topis_road_catalog import _rows


ROAD_GRADES = {"일반도로", "교량", "지하차도", "터널", "고가차도"}


def load_topis_boarded_groups(service_csv: Path, standard_csv: Path, vertex_csv: Path,
                              one_to_one: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Return complete 1:N groups and reasons for standards outside the safe catalog."""
    service_rows: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in _rows(service_csv):
        service_rows[row.get("링크ID", "")].append(row)
    services = {code: rows[0] for code, rows in service_rows.items() if len(rows) == 1}
    standards: dict[str, list[dict[str, str]]] = defaultdict(list)
    by_standard: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in _rows(standard_csv):
        standards[row.get("링크ID", "")].append(row)
        by_standard[row.get("표준링크ID", "")].append(row)
    vertices: dict[str, list[dict[str, str]]] = defaultdict(list)
    for row in _rows(vertex_csv):
        vertices[row.get("링크ID", "")].append(row)

    groups = []
    safe_ids = {link["standard_link_id"] for link in one_to_one}
    safe_group_ids: set[str] = set()
    rejected: dict[str, str] = {}
    for service_id, service in services.items():
        related = standards.get(service_id, [])
        if not related:
            if service_id and service_id not in safe_ids:
                rejected[service_id] = "service_relation_missing"
            continue
        ids = [row.get("표준링크ID", "") for row in related]
        if service.get("소통제공여부") != "Y":
            reason = "traffic_not_provided"
        else:
            try:
                declared = int(service.get("표준링크수", ""))
                ordered = sorted(related, key=lambda row: int(row["표준링크순서"]))
                order = [int(row["표준링크순서"]) for row in ordered]
            except (TypeError, ValueError, KeyError):
                declared, ordered, order = 0, [], []
            if declared < 2:
                reason = "service_relation_unverified"
            elif (len(related) != declared or order != list(range(1, declared + 1))
                  or len(set(ids)) != declared or not all(code and code.isdecimal() for code in ids)
                  or any(len(by_standard[code]) != 1 for code in ids)):
                reason = "service_standard_sequence_invalid"
            elif (service.get("시작노드ID") != ordered[0].get("시작노드ID")
                  or service.get("종료노드ID") != ordered[-1].get("종료노드ID")
                  or any(a.get("종료노드ID") != b.get("시작노드ID")
                         for a, b in zip(ordered, ordered[1:]))):
                reason = "service_node_direction_invalid"
            elif len({row.get("도로유형코드명") for row in ordered}) != 1 or ordered[0].get("도로유형코드명") not in ROAD_GRADES:
                reason = "service_road_grade_ambiguous"
            else:
                points = vertices.get(service_id, [])
                detailed = [row for row in points if row.get("Vertex사용구분코드명") == "상세"]
                selected = detailed or [row for row in points if row.get("Vertex사용구분코드명") == "기본"]
                try:
                    selected = sorted(selected, key=lambda row: int(row["Vertex순서"]))
                    sequences = [int(row["Vertex순서"]) for row in selected]
                    path = [[float(row["Y좌표"]), float(row["X좌표"])] for row in selected]
                except (ValueError, TypeError, KeyError):
                    sequences, path = [], []
                if (len(path) < 2 or len(set(sequences)) != len(sequences)
                        or any(not (37 <= lat <= 38 and 126 <= lng <= 128) for lat, lng in path)):
                    reason = "service_geometry_unverified"
                else:
                    reason = None
                    safe_group_ids.update(row["표준링크ID"] for row in ordered)
                    groups.append({"observation_key": f"service:{service_id}",
                                   "standard_link_id": None, "standard_link_ids": [row["표준링크ID"] for row in ordered],
                                   "service_link_id": service_id,
                                   "start_node_id": ordered[0]["시작노드ID"],
                                   "end_node_id": ordered[-1]["종료노드ID"],
                                   "road_grade": ordered[0]["도로유형코드명"],
                                   "traffic_class": service.get("소통등급구분코드명", ""),
                                   "road_name": service.get("도로명", ""), "path": path})
        if reason is not None:
            for code in ids:
                if code and code not in safe_ids:
                    rejected[code] = reason
            if service_id and service_id not in safe_ids:
                rejected[service_id] = reason

    for service_id, duplicate in service_rows.items():
        if len(duplicate) > 1:
            for row in standards.get(service_id, []):
                code = row.get("표준링크ID", "")
                if code and code not in safe_ids:
                    rejected[code] = "service_relation_unverified"

    for code, rows in by_standard.items():
        if code and code not in safe_ids and code not in safe_group_ids and code not in rejected:
            rejected[code] = "service_relation_missing" if all(
                row.get("링크ID") not in services for row in rows) else "service_relation_unverified"
    return groups, rejected
