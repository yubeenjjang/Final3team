"""서울 열린데이터 ``SeoulMetroFaciInfo``(서울교통공사 승강기 가동현황) 실시간 조회 어댑터.

API 키는 ``_KeyRedactor``로 로그와 예외 메시지에서 마스킹한다.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

import httpx2

from api.services.site_metrics import measure_provider

from api.data.build_seoul_metro_elevators import summarize_rows
from api.providers.tourapi import _KeyRedactor
from api.services.api_call_status import observe_sync_call

_BASE_URL = httpx2.URL(scheme="http", host="openapi.seoul.go.kr", port=8088)
_PAGE_SIZE = 1000
_MAX_PAGES = 10
_REQUEST_TIMEOUT_S = 5.0


def fetch_live_elevator_summary(
    api_key: str,
    *,
    transport: httpx2.BaseTransport | None = None,
    timeout: float = _REQUEST_TIMEOUT_S,
) -> dict[str, Any]:
    """서울 열린데이터 ``SeoulMetroFaciInfo``를 1,000건씩 호출해 역별 요약 사전을 만든다."""
    encoded_key = quote(api_key, safe="")
    redactor = _KeyRedactor(api_key, encoded_key)
    all_rows: list[dict[str, Any]] = []

    with observe_sync_call("seoul_elevator"), redactor.protect_logs():
        try:
            with httpx2.Client(transport=transport, trust_env=False, timeout=timeout) as client:
                start = 1
                for _ in range(_MAX_PAGES):
                    end = start + _PAGE_SIZE - 1
                    path = f"/{encoded_key}/json/SeoulMetroFaciInfo/{start}/{end}/"
                    url = _BASE_URL.copy_with(path=path)
                    with measure_provider("seoul_elevator"):
                        response = client.get(url, follow_redirects=False)
                    if response.status_code != 200:
                        raise RuntimeError(f"SeoulMetroFaciInfo HTTP {response.status_code}")
                    payload = response.json()
                    body = payload.get("SeoulMetroFaciInfo") if isinstance(payload, dict) else None
                    if not isinstance(body, dict):
                        raise ValueError("SeoulMetroFaciInfo 응답 형식이 올바르지 않습니다.")
                    result = body.get("RESULT")
                    if isinstance(result, dict) and result.get("CODE") not in (None, "INFO-000"):
                        raise RuntimeError(f"SeoulMetroFaciInfo 오류 코드: {result.get('CODE')}")
                    rows = body.get("row")
                    if not isinstance(rows, list):
                        raise ValueError("SeoulMetroFaciInfo.row가 목록이 아닙니다.")
                    all_rows.extend(rows)
                    total_count = int(body.get("list_total_count") or 0)
                    if end >= total_count or len(rows) < _PAGE_SIZE:
                        break
                    start += _PAGE_SIZE
        except Exception as error:
            safe_message = redactor.redact(str(error))
            raise RuntimeError(f"서울교통공사 승강기 실시간 조회 실패: {safe_message}") from None

        if not all_rows:
            raise RuntimeError("서울교통공사 승강기 실시간 조회 결과가 비어 있습니다.")
        return summarize_rows(all_rows)
