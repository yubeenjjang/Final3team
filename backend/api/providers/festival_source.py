import asyncio
import os
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from datetime import datetime
from email.utils import parsedate_to_datetime
from functools import cached_property
from time import monotonic
from typing import Any, Protocol, cast
from urllib.parse import quote, unquote
from xml.etree import ElementTree

import httpx2

from api.services.site_metrics import measure_provider

from api.providers.quota import QuotaGuard, QuotaProvider
from api.providers.route_base import KST, private_transport_logs
from api.schemas.festival_info import SourceError
from api.services.api_call_status import record_result

DATA_GO_KR = "https://apis.data.go.kr"
DATA_KEY = "DATA_GO_KR_SERVICE_KEY"
_TIMEOUT_S = 3
_RETRY_DELAY_S = 1
_CACHE_MAX_SIZE = 1024
_INTEGRATION_IDS: dict[QuotaProvider, str] = {
    "seoul_bus_station": "seoul_bus",
    "seoul_bus_arrival": "seoul_bus",
    "seoul_subway": "seoul_subway",
    "tago_stop": "tago",
    "tago_bus": "tago",
    "kma": "kma",
    "visit_forecast": "visit_forecast",
    "region_demand": "visit_forecast",
}


class FestivalSourceError(Exception):
    def __init__(
        self, message: str = "공급원 응답을 처리할 수 없어요.", *,
        http: bool = False, retryable: bool = True, retry_delay: float | None = None,
        timed_out: bool = False,
    ) -> None:
        self.error = SourceError(
            code="SOURCE_HTTP_ERROR" if http else "SOURCE_RESULT_ERROR",
            message=message,
            retryable=retryable,
        )
        self.retry_delay = retry_delay
        self.timed_out = timed_out
        super().__init__(message)


class SourceCache(Protocol):
    async def cached[T](
        self, source: str, target: str, ttl: float, load: Callable[[], Awaitable[T]],
    ) -> T: ...


class MemorySourceCache:
    def __init__(self, clock: Callable[[], float]) -> None:
        self._clock = clock
        self._cache: OrderedDict[tuple[str, str], tuple[float, Any]] = OrderedDict()
        self._inflight: dict[tuple[str, str], asyncio.Task[Any]] = {}

    async def cached[T](
        self, source: str, target: str, ttl: float, load: Callable[[], Awaitable[T]],
    ) -> T:
        key = (source, target)
        entry = self._cache.get(key)
        if entry is not None:
            if self._clock() < entry[0]:
                self._cache.move_to_end(key)
                return cast(T, entry[1])
            del self._cache[key]

        task = self._inflight.get(key)
        if task is None:
            task = asyncio.create_task(self._load(key, ttl, load))
            task.add_done_callback(self._retrieve_error)
            self._inflight[key] = task
        return cast(T, await asyncio.shield(task))

    @staticmethod
    def _retrieve_error(task: asyncio.Task[Any]) -> None:
        # 취소된 요청만 남았을 때도 asyncio가 공급원 실패를 별도 기록하지 않게 한다.
        if not task.cancelled():
            task.exception()

    async def _load[T](self, key: tuple[str, str], ttl: float, load: Callable[[], Awaitable[T]]) -> T:
        try:
            result = await load()
            self._cache[key] = (self._clock() + ttl, result)
            if len(self._cache) > _CACHE_MAX_SIZE:
                self._cache.popitem(last=False)
            return result
        finally:
            self._inflight.pop(key, None)


class _SourceXMLTreeBuilder(ElementTree.TreeBuilder):
    def doctype(self, name: str, pubid: str | None, system: str | None) -> None:
        raise ValueError("공급원 XML에 DTD가 포함되어 있습니다.")


class FestivalSource:
    def __init__(
        self, *, transport: httpx2.AsyncBaseTransport | None = None,
        now: Callable[[], datetime] = lambda: datetime.now(KST),
        clock: Callable[[], float] = monotonic, cache: SourceCache | None = None,
    ) -> None:
        self._transport = transport
        self.now = now
        self._cache = cache if cache is not None else MemorySourceCache(clock)

    @cached_property
    def _quota(self) -> QuotaGuard:
        return QuotaGuard(now=self.now, info=True)

    async def cached[T](
        self, source: str, target: str, ttl: float, load: Callable[[], Awaitable[T]],
    ) -> T:
        return await self._cache.cached(source, target, ttl, load)

    async def request[T](
        self, source: QuotaProvider, endpoint: str, parse: Callable[[dict[str, Any]], T] | None = None, *,
        params: dict[str, str | int | float] | None = None, key_env: str = DATA_KEY,
        key_param: str = "serviceKey", parse_xml: Callable[[ElementTree.Element], T] | None = None,
        timeout_s: float = _TIMEOUT_S, retry: bool = True,
    ) -> T:
        raw_key = os.environ.get(key_env, "").strip()
        if not raw_key:
            raise FestivalSourceError("공급원 API 키 설정을 확인해 주세요.", retryable=False)
        key = unquote(raw_key)
        if "{key}" in endpoint:
            url = endpoint.replace("{key}", quote(key, safe=""))
        else:
            url = endpoint
            params = {**(params or {}), key_param: key}

        integration = _INTEGRATION_IDS.get(source)
        attempted_request = False
        for attempt in range(2):
            try:
                response = await self._send(source, url, params, timeout_s)
                attempted_request = True
                result = self._parse(response, parse, parse_xml)
            except FestivalSourceError as exc:
                attempted_request |= exc.error.code == "SOURCE_HTTP_ERROR"
                delay = exc.retry_delay if exc.retry_delay is not None else _RETRY_DELAY_S
                # 긴 Retry-After는 요청을 붙들지 않고 호출자에게 일시 오류를 반환한다.
                if not retry or attempt or not exc.error.retryable or delay > timeout_s:
                    if integration and attempted_request:
                        await record_result(integration, "failed")
                    raise
            else:
                if integration:
                    await record_result(integration, "success")
                return result
            await asyncio.sleep(delay)
        raise AssertionError("외부 조회 시도가 끝났습니다.")

    async def _send(
        self, source: QuotaProvider, url: str, params: dict[str, str | int | float] | None,
        timeout_s: float,
    ) -> httpx2.Response:
        try:
            acquired = await asyncio.to_thread(lambda: self._quota.try_acquire(source))
        except (OSError, ValueError, TypeError, KeyError):
            raise FestivalSourceError("공급원 조회 한도를 확인할 수 없어요.", retryable=False) from None
        if not acquired:
            raise FestivalSourceError("오늘 공급원 조회 한도를 다 썼어요.", retryable=False)
        with private_transport_logs():
            try:
                async with asyncio.timeout(timeout_s):
                    async with httpx2.AsyncClient(
                        transport=self._transport, trust_env=False, timeout=timeout_s,
                    ) as client:
                        with measure_provider(_INTEGRATION_IDS.get(source) or source):
                            return await client.get(url, params=params, follow_redirects=False)
            except (TimeoutError, httpx2.TimeoutException):
                raise FestivalSourceError("공급원 응답 시간이 초과됐어요.", http=True, timed_out=True) from None
            except (httpx2.RequestError, httpx2.InvalidURL, UnicodeError):
                raise FestivalSourceError("공급원 요청에 실패했어요.", http=True) from None

    def _parse[T](
        self, response: httpx2.Response, parse: Callable[[dict[str, Any]], T] | None,
        parse_xml: Callable[[ElementTree.Element], T] | None,
    ) -> T:
        status = response.status_code
        if status != 200:
            raise FestivalSourceError(
                "공급원 요청에 실패했어요.", http=True,
                retryable=status in (408, 429) or status >= 500,
                retry_delay=self._retry_after(response) if status == 429 else None,
            )
        try:
            try:
                body = response.json()
            except ValueError:
                parser = ElementTree.XMLParser(target=_SourceXMLTreeBuilder())
                root = ElementTree.fromstring(response.content, parser=parser)
                for node in root.iter():
                    node.tag = node.tag.rsplit("}", 1)[-1]
                code = root.findtext(".//returnReasonCode")
                if code is not None:
                    raise _result_error(code)
                if parse_xml is None:
                    raise ValueError
                return parse_xml(root)
            if not isinstance(body, dict) or parse is None:
                raise ValueError
            common_error = body.get("OpenAPI_ServiceResponse")
            if isinstance(common_error, dict):
                raise _result_error(str(common_error["cmmMsgHeader"]["returnReasonCode"]))
            return parse(body)
        except (ValueError, TypeError, KeyError, OverflowError, ElementTree.ParseError):
            raise FestivalSourceError(retryable=False) from None

    def _retry_after(self, response: httpx2.Response) -> float | None:
        value = response.headers.get("Retry-After")
        if value is None:
            return None
        try:
            if value.isascii() and value.isdecimal():
                return float(value)
            return max(0, (parsedate_to_datetime(value) - self.now()).total_seconds())
        except (ValueError, TypeError, OverflowError):
            return None


def _result_error(code: str) -> FestivalSourceError:
    if code in {"22", "LIMITED_NUMBER_OF_SERVICE_REQUESTS_EXCEEDS_ERROR"}:
        return FestivalSourceError("공급원 조회 한도를 다 썼어요.", retryable=False)
    return FestivalSourceError(
        retryable=code in {"01", "02", "04", "05", "99", "1", "2", "4", "5"},
    )


def item_list(value: Any) -> list[dict[str, Any]]:
    if value in (None, "", [], {}):
        return []
    if isinstance(value, dict):
        return [value]
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise ValueError
    return value


def public_items(body: dict[str, Any]) -> tuple[list[dict[str, Any]], int]:
    response = body["response"]
    code = str(response["header"]["resultCode"])
    if code in ("03", "3"):
        return [], 0
    if code not in ("00", "0", "0000"):
        raise _result_error(code)
    data = response["body"]
    container = data.get("items")
    # TAGO/TourAPI의 빈 결과는 items가 빈 문자열로 온다.
    rows = item_list(container.get("item") if isinstance(container, dict) else container)
    total = int(data.get("totalCount", len(rows)))
    if total < len(rows) or (total > 0 and not rows):
        raise ValueError
    return rows, total
