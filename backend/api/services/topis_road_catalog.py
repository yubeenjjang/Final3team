"""Read the public Seoul TOPIS service-link, standard-link and vertex CSVs.

Only one-to-one service/standard links with identical directed node pairs are
eligible for road-flow diagnostics. Files are supplied explicitly by the caller.
"""

import csv
from collections import defaultdict
from collections.abc import Mapping
from pathlib import Path
from typing import Any


def _rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def load_topis_links(service_csv: Path, standard_csv: Path, vertex_csv: Path) -> list[dict[str, Any]]:
    service = _rows(service_csv)
    standard = defaultdict(list)
    for row in _rows(standard_csv):
        standard[row.get("링크ID", "")].append(row)
    vertices = defaultdict(list)
    for row in _rows(vertex_csv):
        vertices[row.get("링크ID", "")].append(row)

    links = []
    for row in service:
        code = row.get("링크ID", "")
        matching = standard.get(code, ())
        if (row.get("소통제공여부") != "Y" or len(matching) != 1 or
                row.get("표준링크수") != "1" or not code or not code.isdecimal()):
            continue
        base = matching[0]
        if (row.get("시작노드ID"), row.get("종료노드ID")) != (base.get("시작노드ID"), base.get("종료노드ID")):
            continue
        grade = base.get("도로유형코드명")
        if grade not in {"일반도로", "교량", "지하차도", "터널", "고가차도"}:
            continue
        points = vertices.get(code, ())
        detailed = [point for point in points if point.get("Vertex사용구분코드명") == "상세"]
        selected = detailed or [point for point in points if point.get("Vertex사용구분코드명") == "기본"]
        try:
            ordered = sorted(selected, key=lambda point: int(point["Vertex순서"]))
            sequences = [int(point["Vertex순서"]) for point in ordered]
            path = [[float(point["Y좌표"]), float(point["X좌표"])] for point in ordered]
        except (ValueError, KeyError, TypeError):
            continue
        if (len(path) < 2 or len(sequences) != len(set(sequences)) or
                any(not (37 <= lat <= 38 and 126 <= lng <= 128) for lat, lng in path)):
            continue
        links.append({"standard_link_id": base["표준링크ID"], "service_link_id": code,
                      "start_node_id": base["시작노드ID"], "end_node_id": base["종료노드ID"],
                      "road_grade": grade, "traffic_class": row.get("소통등급구분코드명", ""),
                      "road_name": row.get("도로명", ""), "path": path})
    return links


def topis_traffic_records(body: bytes, *, received_at: str,
                          service_to_standard: Mapping[str, str]) -> list[dict[str, Any]]:
    """Parse documented TrafficInfo XML; time is receipt time, not source time."""
    from datetime import datetime
    from math import isfinite
    from xml.etree import ElementTree

    timestamp = datetime.fromisoformat(received_at)
    if timestamp.tzinfo is None:
        raise ValueError("received_at must include timezone")
    root = ElementTree.fromstring(body)
    if root.tag != "TrafficInfo" or root.findtext("./RESULT/CODE") != "INFO-000":
        raise ValueError("invalid TOPIS TrafficInfo response")
    records = []
    for row in root.findall("row"):
        fields = {child.tag.lower(): child.text for child in row}
        link_id = fields.get("link_id")
        speed_text = fields.get("prcs_spd")
        travel_text = fields.get("prcs_trv_time")
        try:
            speed = float(speed_text)
            travel = float(travel_text)
        except (ValueError, TypeError):
            continue
        if (not link_id or link_id not in service_to_standard or not isfinite(speed) or speed < 0 or speed > 200
                or not isfinite(travel) or travel < 0):
            continue
        records.append({"standard_link_id": service_to_standard[link_id], "service_link_id": link_id,
                        "speed_kmh": speed, "travel_time_s": travel,
                        "observed_at": received_at, "time_basis": "response_received_at",
                        "source_observed_at": None})
    return records
