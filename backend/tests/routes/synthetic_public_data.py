"""Small synthetic datasets for exercising the real public-data parsers offline."""

import csv
from datetime import date, timedelta
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pytest

from api.services import route_step46_open_data as open_data
from api.services import route_step47_multisource_selection as selection
from api.services import route_step49_kakao_adapter as kakao_adapter

_SHEET_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_DOCUMENT_REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PACKAGE_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"


def _write_synthetic_xlsx(path, sheets):
    """Write the workbook, relationships and inline-string cells used by the parser."""
    workbook = ET.Element("workbook", {"xmlns": _SHEET_NS, "xmlns:r": _DOCUMENT_REL_NS})
    sheet_list = ET.SubElement(workbook, "sheets")
    relationships = ET.Element("Relationships", {"xmlns": _PACKAGE_REL_NS})
    with ZipFile(path, "w") as archive:
        for index, (name, rows) in enumerate(sheets.items(), 1):
            relation_id = f"rId{index}"
            sheet_path = f"worksheets/sheet{index}.xml"
            ET.SubElement(sheet_list, "sheet", name=name, sheetId=str(index), attrib={"r:id": relation_id})
            ET.SubElement(relationships, "Relationship", Id=relation_id, Target=sheet_path,
                          Type=f"{_DOCUMENT_REL_NS}/worksheet")
            sheet = ET.Element("worksheet", {"xmlns": _SHEET_NS})
            sheet_data = ET.SubElement(sheet, "sheetData")
            for row_number, values in enumerate(rows, 1):
                row = ET.SubElement(sheet_data, "row", r=str(row_number))
                for column, value in zip("ABCDEFGHIJKLMNOPQRSTUVWXYZ", values):
                    if value is not None:
                        cell = ET.SubElement(row, "c", r=f"{column}{row_number}", t="inlineStr")
                        ET.SubElement(ET.SubElement(cell, "is"), "t").text = str(value)
            archive.writestr(f"xl/{sheet_path}", ET.tostring(sheet))
        archive.writestr("xl/workbook.xml", ET.tostring(workbook))
        archive.writestr("xl/_rels/workbook.xml.rels", ET.tostring(relationships))


def _write_synthetic_csv(path, header, rows, *, encoding="utf-8"):
    with path.open("w", encoding=encoding, newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(header)
        writer.writerows(rows)


@pytest.fixture
def synthetic_line9_dir(tmp_path, monkeypatch):
    # Station names and their order are real; onboard percentages are invented.
    stations = {
        "일반": ["개화", "여의도", "샛강", "노량진", "노들", "동작", "고속터미널", "중앙보훈병원"],
        "급행": ["여의도", "노량진", "동작", "고속터미널", "중앙보훈병원"],
    }
    sheets = {}
    for direction in ("상선", "하선"):
        for train, order in stations.items():
            for day in ("평일", "휴일"):
                terminal = order[-1] if direction == "상선" else order[0]
                percentage = 175 if train == "급행" else 82
                if direction == "하선":
                    percentage -= 5
                sheets[f"{direction}{train}({day})"] = [
                    ["합성 시험 자료"],
                    ["구분", "08:00~08:29", "08:30~08:59"],
                    *([station, 0, 0] if station == terminal else [station, percentage, percentage]
                      for station in order),
                ]
    _write_synthetic_xlsx(tmp_path / open_data.LINE9_PRIORITY_FILENAME, sheets)
    monkeypatch.setenv("ROUTE_STEP45_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("ROUTE_SDOT_LOCATIONS_FILE", str(tmp_path / "unused_synthetic_sdot.xlsx"))
    monkeypatch.setenv("ROUTE_ROAD_SOURCE_DIR", str(tmp_path))
    yield tmp_path
    open_data.load_line9_2026.cache_clear()
    kakao_adapter._cached_bis_catalog.cache_clear()


@pytest.fixture
def synthetic_sdot_data(tmp_path, monkeypatch):
    locations = tmp_path / "synthetic_sdot_locations.xlsx"
    # Sensor identifiers are labels only; positions and visitor counts are invented.
    _write_synthetic_xlsx(locations, {"합성센서": [
        ["번호", "센서코드", "시리얼", "주소", "위도", "경도"],
        [1, "4041", "4041", "합성 지점 A", 37.51, 126.92],
        [2, "4048", "4048", "합성 지점 B", 37.55, 127.01],
    ]})
    rows = []
    for day_index in range(21):
        day = date(2026, 11, 2) + timedelta(days=day_index)
        for hour in range(24):
            stamp = f"{day}_{hour:02d}:00:00"
            for code, count in (("4041", 100), ("4048", 600 if hour == 19 else 100)):
                rows.append((count, "SDOT_SYNTHETIC", code, stamp, "합성", "", "", stamp))
    _write_synthetic_csv(tmp_path / "S_DOT_PEOPLE_synthetic.csv", open_data.SDOT_EXPECTED_HEADER,
                         rows, encoding="cp949")
    monkeypatch.setenv("ROUTE_SDOT_LOCATIONS_FILE", str(locations))
    yield tmp_path, locations
    open_data.load_sdot_locations.cache_clear()
    open_data._build_sdot_bundle.cache_clear()
    selection._build_sdot_reliability.cache_clear()


@pytest.fixture
def synthetic_bus_data(tmp_path):
    # Minimal synthetic BIS catalog using the Kakao examples' stop labels and geometry.
    stops = [
        ("100000021", "경복궁역3번출구", "01116", 126.972283, 37.577671),
        ("100000022", "통인시장종로구보건소", "01117", 126.971385, 37.580513),
        ("100000023", "효자동", "01118", 126.970621, 37.583091),
        ("113900017", "코오롱아파트106동앞", "14512", 126.923101, 37.560909),
        ("113900018", "코오롱아파트104동앞", "14513", 126.921975, 37.562293),
        ("113900019", "코오롱아파트사거리", "14514", 126.921394, 37.563035),
    ]
    routes = [("100100185", "1711"), ("113900011", "마포05")]
    _write_synthetic_csv(tmp_path / "bus_routes.csv", ("노선ID", "노선명"), routes)
    _write_synthetic_csv(tmp_path / "bus_stops.csv", ("정류장ID", "정류장명", "정류장번호", "좌표X", "좌표Y"), stops)
    nodes = [(route, index, stop[0], index) for (route, _), route_stops in zip(routes, (stops[:3], stops[3:]))
             for index, stop in enumerate(route_stops, 1)]
    _write_synthetic_csv(tmp_path / "bus_route_nodes.csv", ("노선ID", "노드순번", "노드ID", "링크순번"), nodes)
    _write_synthetic_csv(tmp_path / "bus_route_links.csv", ("노선ID", "링크순번", "링크ID"),
                         [(route, index, f"SYN-{route}-{index}") for route, _ in routes for index in (1, 2)])

    # The totals are invented monthly boardings, including the conflicting ratios.
    boardings = tmp_path / "synthetic_bus_boardings.csv"
    _write_synthetic_csv(boardings,
                         ("사용년월", "노선번호", "표준버스정류장ID", "버스정류장ARS번호", "역명", "19시승차총승객수", "8시승차총승객수"),
                         [
                             ("202611", "1711", "100000021", "01116", "경복궁역3번출구", 800, 1000),
                             ("202611", "마포05", "113900017", "14512", "코오롱아파트106동앞", 200, 1000),
                             ("202611", "100", "S1", "A1", "정류장A", 2000, 10000),
                             ("202611", "200", "S2", "A2", "정류장B", 160, 200),
                         ], encoding="cp949")
    yield tmp_path, boardings
    kakao_adapter._cached_bis_catalog.cache_clear()
