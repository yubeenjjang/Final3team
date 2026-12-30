"""서울시 실시간 도착의 지하철 노선 코드와 표시 이름."""

SUBWAY_LINE_NAMES = {
    **{str(1000 + n): f"{n}호선" for n in range(1, 10)},
    "1061": "중앙선",
    "1063": "경의중앙선",
    "1065": "공항철도",
    "1067": "경춘선",
    "1075": "수인분당선",
    "1077": "신분당선",
    "1081": "경강선",
    "1092": "우이신설선",
    "1093": "서해선",
    "1032": "GTX-A",
}
SUBWAY_LINE_IDS = {name.casefold(): line_id for line_id, name in SUBWAY_LINE_NAMES.items()}
