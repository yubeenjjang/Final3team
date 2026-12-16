"""AT-10 / 부록 B-6: 외부 공급원 호출 실패 때 API 키가 로그·예외·오류 추적에 남지 않는지 전수 확인.

세 가지 실패를 일으킨다.
- connect: 연결 실패(httpx 예외에 요청 주소가 붙어 있음)
- status500: 500 응답
- echo: 서버가 받은 주소와 헤더를 응답 본문에 그대로 돌려줌(최악의 경우)
"""
from __future__ import annotations

import asyncio
import gc
import json
import logging
import traceback
from datetime import date
from urllib.parse import quote, quote_plus

import httpx2
import pytest

KEY = "AT10canary+Key/xyz=="
FORMS = {KEY, quote(KEY, safe=""), quote_plus(KEY), quote(KEY)}
ENV_KEYS = [
    "DATA_GO_KR_SERVICE_KEY", "KAKAO_REST_API_KEY", "OPENAI_API_KEY", "SEOUL_OPEN_API_KEY",
    "SEOUL_SUBWAY_API_KEY", "TMAP_APP_KEY", "UTIC_API_KEY",
]
MODES = ["connect", "status500", "echo"]
SENT: list[str] = []


def _handler(mode: str):
    def handle(request: httpx2.Request) -> httpx2.Response:
        SENT.append(str(request.url))
        if mode == "connect":
            raise httpx2.ConnectError("connection refused", request=request)
        if mode == "status500":
            return httpx2.Response(500, text="server error", request=request)
        echoed = f"{request.url} {dict(request.headers)}"
        body = {"error": echoed, "response": {"header": {"resultCode": "99", "resultMsg": echoed}},
                "RESULT": {"CODE": "ERROR-500", "MESSAGE": echoed}}
        return httpx2.Response(400, json=body, request=request)
    return handle


def _leaks(text: str) -> list[str]:
    return [form for form in FORMS if form and form in text]


@pytest.fixture
def env(monkeypatch, tmp_path):
    for name in ENV_KEYS:
        monkeypatch.setenv(name, KEY)
    for name in ("FESTIVAL_INFO_QUOTA_FILE", "CROWD_QUOTA_FILE", "ROUTE_QUOTA_FILE"):
        monkeypatch.setenv(name, str(tmp_path / f"{name}.json"))
    monkeypatch.setenv("FESTIVAL_INFO_PROVIDER", "real")
    SENT.clear()
    yield
    # 요청까지 가지 못하고 앞에서 멈춘 시험은 아무것도 확인하지 못한 것이다.
    assert SENT, "가짜 공급원으로 요청이 한 건도 나가지 않았다"


def _check(caplog, exc: BaseException | None, result: object = None) -> None:
    texts = [record.getMessage() for record in caplog.records]
    texts += [logging.Formatter().format(record) for record in caplog.records]
    if exc is not None:
        texts.append(str(exc))
        texts.append(repr(exc))
        texts.append("".join(traceback.format_exception(exc)))
        # 오류 추적에 보이지 않더라도 연결된 원인 예외의 문장까지 확인한다.
        seen, current = set(), exc
        while current is not None and id(current) not in seen:
            seen.add(id(current))
            texts.append(str(current))
            texts.append(repr(current))
            current = current.__cause__ or (None if current.__suppress_context__ else current.__context__)
    if result is not None:
        texts.append(json.dumps(result, default=str, ensure_ascii=False))
    leaked = {form for text in texts for form in _leaks(text)}
    assert not leaked, f"키 노출: {leaked}"


def _run(fn):
    try:
        return fn(), None
    except BaseException as exc:  # noqa: BLE001 - 시험: 모든 예외를 검사한다
        return None, exc


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("quota,endpoint,key_env,key_param", [
    ("kma", "https://apis.data.go.kr/test/get", "DATA_GO_KR_SERVICE_KEY", "serviceKey"),
    ("seoul_topis", "http://openapi.seoul.go.kr:8088/{key}/json/Test/1/5/", "SEOUL_OPEN_API_KEY", "serviceKey"),
    ("seoul_subway", "http://swopenapi.seoul.go.kr/api/subway/{key}/json/realtimeStationArrival/0/5/x",
     "SEOUL_SUBWAY_API_KEY", "serviceKey"),
    ("police_utic", "https://www.utic.go.kr/guide/test.do", "UTIC_API_KEY", "key"),
])
def test_festival_source_request(env, caplog, mode, quota, endpoint, key_env, key_param):
    from api.providers.festival_source import FestivalSource
    caplog.set_level(logging.DEBUG)
    source = FestivalSource(transport=httpx2.MockTransport(_handler(mode)))
    result, exc = _run(lambda: asyncio.run(source.request(
        quota, endpoint, lambda body: body, key_env=key_env, key_param=key_param, retry=False)))
    _check(caplog, exc, result)


@pytest.mark.parametrize("mode", MODES)
def test_seoul_citydata(env, caplog, mode):
    from api.providers.quota import QuotaGuard
    from api.providers.seoul_citydata import SeoulCityData
    caplog.set_level(logging.DEBUG)
    client = SeoulCityData(transport=httpx2.MockTransport(_handler(mode)))
    result, exc = _run(lambda: asyncio.run(client.fetch("POI001", QuotaGuard(crowd=True))))
    _check(caplog, exc, result)


@pytest.mark.parametrize("mode", MODES)
def test_seoul_road_traffic(env, caplog, mode):
    from api.providers.quota import QuotaGuard
    from api.providers.seoul_road_traffic import SeoulRoadTraffic
    caplog.set_level(logging.DEBUG)
    client = SeoulRoadTraffic(transport=httpx2.MockTransport(_handler(mode)))
    result, exc = _run(lambda: asyncio.run(client.fetch("POI001", QuotaGuard(crowd=True))))
    gc.collect()  # 회수되지 않은 작업 예외가 로그로 나오는 경우까지 확인
    _check(caplog, exc, result)


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("name", ["tmap", "kakao"])
def test_route_providers(env, caplog, mode, name):
    from api.providers.kakao import KakaoClient
    from api.providers.route_base import RouteQuery
    from api.providers.tmap import TmapClient
    caplog.set_level(logging.DEBUG)
    cls = TmapClient if name == "tmap" else KakaoClient
    query = RouteQuery((37.5668, 126.9905), (37.5456, 126.9844))
    with httpx2.Client(transport=httpx2.MockTransport(_handler(mode))) as http:
        result, exc = _run(lambda: cls(http).query(query))
    _check(caplog, exc, result)


@pytest.mark.parametrize("mode", MODES)
def test_kakao_places_search(env, caplog, mode):
    from api.providers.kakao_places import _KEYWORD_URL, _search
    from api.providers.quota import QuotaGuard

    async def go():
        async with httpx2.AsyncClient(transport=httpx2.MockTransport(_handler(mode))) as client:
            return await _search(client, _KEYWORD_URL, KEY, QuotaGuard(), {"query": "역"})

    caplog.set_level(logging.DEBUG)
    result, exc = _run(lambda: asyncio.run(go()))
    _check(caplog, exc, result)


@pytest.mark.parametrize("mode", MODES)
def test_openai_five_types(env, caplog, mode):
    from api.recommend.five_types.llm import OpenAIChatLLMClient
    caplog.set_level(logging.DEBUG)
    with httpx2.Client(transport=httpx2.MockTransport(_handler(mode))) as http:
        client = OpenAIChatLLMClient(http_client=http)
        result, exc = _run(lambda: client.judge(system_prompt="s", user_prompt="u"))
    if exc is not None:
        _check(caplog, exc, getattr(exc, "raw_response", None))
    _check(caplog, exc, result)


@pytest.mark.parametrize("mode", MODES)
def test_metro_elevators(env, caplog, mode):
    from api.providers.seoul_metro_elevators import fetch_live_elevator_summary
    caplog.set_level(logging.DEBUG)
    result, exc = _run(lambda: fetch_live_elevator_summary(KEY, transport=httpx2.MockTransport(_handler(mode))))
    _check(caplog, exc, result)


@pytest.mark.parametrize("mode", MODES)
def test_seoul_culture_and_facilities(env, caplog, mode):
    from api.ingestion.facilities.client import fetch_rows
    from api.ingestion.seoul_culture.client import fetch_events
    caplog.set_level(logging.DEBUG)
    with httpx2.Client(transport=httpx2.MockTransport(_handler(mode))) as http:
        for fn in (lambda: fetch_events(http), lambda: fetch_rows("SearchParkingInfo", http)):
            result, exc = _run(fn)
            _check(caplog, exc, result)


@pytest.mark.parametrize("mode", MODES)
def test_tourapi(env, caplog, mode):
    from api.providers.tourapi import TourApiClient
    caplog.set_level(logging.DEBUG)
    with httpx2.Client(transport=httpx2.MockTransport(_handler(mode))) as http:
        client = TourApiClient(http)
        for fn in (lambda: client.search_festivals(date(2026, 12, 1)), lambda: client.get_common("1")):
            result, exc = _run(fn)
            _check(caplog, exc, result)
