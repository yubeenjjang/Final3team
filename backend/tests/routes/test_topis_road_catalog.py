"""TOPIS catalog joins and documented TrafficInfo XML, with no live requests."""

import csv
import json
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree

from api.services.topis_road_catalog import load_topis_links, topis_traffic_records
from api.services.utic_road_flow import map_bus_candidates, normalize_records, resolve_standard_link_segments


def _csv(path, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, rows[0])
        writer.writeheader()
        writer.writerows(rows)


def test_real_field_names_join_and_traffic_info(tmp_path):
    service, standard, vertices = (tmp_path / name for name in ("service.csv", "standard.csv", "vertices.csv"))
    _csv(service, [{"링크ID": "101", "시작노드ID": "1", "종료노드ID": "2",
                    "표준링크수": "1", "소통제공여부": "Y", "도로명": "예시도로"}])
    _csv(standard, [{"링크ID": "101", "표준링크ID": "201", "시작노드ID": "1",
                     "종료노드ID": "2", "도로유형코드명": "일반도로"}])
    _csv(vertices, [{"링크ID": "101", "Vertex사용구분코드명": "상세", "Vertex순서": "1",
                     "X좌표": "126.99", "Y좌표": "37.5"},
                    {"링크ID": "101", "Vertex사용구분코드명": "상세", "Vertex순서": "2",
                     "X좌표": "127.0", "Y좌표": "37.5"}])
    links = load_topis_links(service, standard, vertices)
    assert links[0]["service_link_id"] == "101" and links[0]["standard_link_id"] == "201"
    route = [{"candidate_id": "a", "legs": [{"mode": "bus", "duration_min": 8,
              "verified_road_grade": "일반도로", "path": [[37.5, 126.99], [37.5, 127.0]]}]}]
    proof = resolve_standard_link_segments(route, links)
    assert proof["a"][0][0]["standard_link_id"] == "201"
    xml = b"<TrafficInfo><RESULT><CODE>INFO-000</CODE></RESULT><row><LINK_ID>101</LINK_ID><PRCS_SPD>22</PRCS_SPD><PRCS_TRV_TIME>180</PRCS_TRV_TIME></row></TrafficInfo>"
    now = datetime(2026, 12, 10, tzinfo=timezone.utc)
    rows = topis_traffic_records(xml, received_at=now.isoformat(), service_to_standard={"101": "201"})
    observations = normalize_records(rows, now=now)
    mapped = map_bus_candidates(route, observations, proof)[0]
    assert mapped["distance_coverage"] == mapped["time_coverage"] == 1
    assert mapped["observations"][0]["service_link_id"] == "101"
    assert mapped["observations"][0]["source_observed_at"] is None
    assert mapped["road_congestion_score"] is None


def test_nonunique_or_reversed_link_remains_unmapped(tmp_path):
    service, standard, vertices = (tmp_path / name for name in ("service.csv", "standard.csv", "vertices.csv"))
    _csv(service, [{"링크ID": "101", "시작노드ID": "1", "종료노드ID": "2",
                    "표준링크수": "1", "소통제공여부": "Y"}])
    _csv(standard, [{"링크ID": "101", "표준링크ID": "201", "시작노드ID": "2",
                     "종료노드ID": "1", "도로유형코드명": "일반도로"}])
    _csv(vertices, [{"링크ID": "101", "Vertex사용구분코드명": "상세", "Vertex순서": "1",
                     "X좌표": "126.99", "Y좌표": "37.5"},
                    {"링크ID": "101", "Vertex사용구분코드명": "상세", "Vertex순서": "2",
                     "X좌표": "127.0", "Y좌표": "37.5"}])
    assert load_topis_links(service, standard, vertices) == []


def test_sanitized_real_response_lowercase_fields():
    path = Path(__file__).parent / "fixtures/topis_traffic_real_sanitized.json"
    saved = json.loads(path.read_text(encoding="utf-8-sig"))
    assert saved["http_status"] == 200 and saved["result_code"] == "INFO-000"
    assert saved["sanitized_fields_only"] is True
    root = ElementTree.Element("TrafficInfo")
    result = ElementTree.SubElement(root, "RESULT")
    ElementTree.SubElement(result, "CODE").text = saved["result_code"]
    for item in saved["rows"]:
        row = ElementTree.SubElement(root, "row")
        for name, value in item["fields"].items():
            ElementTree.SubElement(row, name).text = value
    records = topis_traffic_records(ElementTree.tostring(root), received_at=saved["received_at"],
                                    service_to_standard={"1240021600": "1240021600"})
    assert records[0]["standard_link_id"] == "1240021600"
    assert records[0]["speed_kmh"] == 21.6
    assert records[0]["travel_time_s"] == 47
