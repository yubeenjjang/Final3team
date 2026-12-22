import asyncio
import os
from collections.abc import Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from functools import cached_property, lru_cache
from math import isfinite
from time import monotonic

from api.errors import ApiError
from api.providers.quota import QuotaGuard
from api.providers.route_base import KST, as_kst
from api.providers.seoul_citydata import CityDataError, PopulationReading, SeoulCityData
from api.schemas.festival_info import (
    Coverage,
    CrowdArea,
    NearbyCrowdArea,
    RealCrowdResponse,
    SourceError,
    build_crowd_geometry,
)
from api.services.festival_lookup import find_festival
from api.services.seoul_areas import SeoulArea, area_geometry, classify_areas, load_catalog, nearby_areas
from api.services.seoul_crowd_mapping import approved_area_codes, needs_human_review
from .api_call_status import record_result

_TRIAL_CIRCUIT_SECONDS = 15
_CACHE_SECONDS = 60
_STALE_AFTER = timedelta(minutes=45)
_OBSERVED_LABEL = "주변 지역 혼잡(서울시 실시간 도시데이터)"
_VENUE_NOTICE = "행사장 안 혼잡과 다를 수 있어요"


def uses_real_crowd() -> bool:
    return os.environ.get("CROWD_PROVIDER", "mock") == "real"


@dataclass
class TrialCrowdCircuit:
    """Per-trial circuit state. The first open interval follows observed failures."""

    open_until: float | None = field(default_factory=lambda: monotonic() + _TRIAL_CIRCUIT_SECONDS)
    probing: bool = False


class SeoulCrowdService:
    def __init__(
        self,
        provider: SeoulCityData,
        *,
        now: Callable[[], datetime] = lambda: datetime.now(KST),
        clock: Callable[[], float] = monotonic,
    ) -> None:
        self._provider = provider
        self._now = now
        self._clock = clock
        self._cache: dict[str, tuple[float, PopulationReading]] = {}
        self._inflight: dict[str, asyncio.Task[PopulationReading | SourceError]] = {}
        self._waiters: dict[str, int] = {}
        self._failures: dict[str, tuple[int, float]] = {}
        self._failure_day = as_kst(self._now()).date()

    @cached_property
    def _quota(self) -> QuotaGuard:
        return QuotaGuard(now=self._now, crowd=True)

    async def get_crowd(self, festival_id: str, *, bypass_cache: bool = False,
                        cache_only: bool = False) -> RealCrowdResponse:
        """cache_only=True면 메모리 캐시에 있는 값만 쓰고 서울시 API는 부르지 않는다(없으면 unavailable)."""
        festival = await find_festival(festival_id)
        if festival is None:
            raise ApiError(404, "FESTIVAL_NOT_FOUND", "축제를 찾을 수 없습니다.")

        catalog = load_catalog()
        is_seoul = festival.region_code == "SEOUL"
        response = RealCrowdResponse(
            festival_id=festival_id,
            status="unsupported",
            coverage=Coverage(scope="seoul_only", region_code=festival.region_code, supported=is_seoul),
            source="seoul_citydata",
            source_url=catalog.source_url,
        )
        if not is_seoul:
            response.unsupported_reason = "outside_seoul"
            response.notices.append("이 지역은 아직 지원하지 않아요")
            return response
        lat, lng = festival.lat, festival.lng
        if lat is None or lng is None or not (
            isfinite(lat) and isfinite(lng) and abs(lat) <= 90 and abs(lng) <= 180
        ):
            response.unsupported_reason = "missing_coordinates"
            response.notices.append("축제 위치를 확인할 수 없어요.")
            return response
        approved_codes = approved_area_codes(festival)
        if approved_codes:
            approved_areas = tuple(area for area in catalog.areas if area.code in approved_codes)
            primary_matches = nearby_areas(lat, lng, approved_areas)
            if not primary_matches:
                response.unsupported_reason = "no_nearby_areas"
                response.notices.append("축제에서 2km 이내에 승인된 주변 지역 혼잡 구역이 없어요.")
                return response
        elif needs_human_review(festival):
            response.unsupported_reason = "no_approved_mapping"
            response.notices.append("여러 장소에서 열리거나 장소 확인이 필요한 축제라 확인 후 주변 지역 혼잡을 연결할 예정이에요.")
            return response
        else:
            classification = classify_areas(lat, lng, catalog.areas)
            if classification.auto_areas:
                primary_matches = [(area, 0.0) for area in classification.auto_areas]
            elif classification.near_boundary:
                response.unsupported_reason = "no_approved_mapping"
                response.notices.append("관측 구역 경계 근처 축제라 확인 후 주변 지역 혼잡을 연결할 예정이에요.")
                return response
            else:
                response.unsupported_reason = "no_nearby_areas"
                response.notices.append("이 축제는 서울시 실시간 혼잡 관측 구역(121곳) 범위 밖이에요.")
                return response

        # 축제에 연결된 구역을 먼저 두고, 지도에는 가까운 공식 관측 구역도 함께 표시한다.
        # 주변 구역은 행사장 자체의 혼잡도가 아니라 각 구역의 관측값이다.
        matches = list(primary_matches)
        selected_codes = {area.code for area, _ in matches}
        for area, distance in nearby_areas(lat, lng, catalog.areas):
            if len(matches) >= 5:
                break
            if area.code not in selected_codes:
                matches.append((area, distance))
                selected_codes.add(area.code)

        response.nearby_areas = await asyncio.gather(
            *(self.get_area(area, distance, bypass_cache=bypass_cache, cache_only=cache_only)
              for area, distance in matches)
        )
        successful = [area for area in response.nearby_areas if area.data is not None]
        if not successful:
            errors = [area.error for area in response.nearby_areas if area.error is not None]
            response.status = "unavailable"
            response.error = errors[0] if all(error == errors[0] for error in errors) else SourceError(
                code="SOURCE_RESULT_ERROR",
                message="서울시 혼잡 정보를 가져오지 못했어요.",
                retryable=any(error.retryable for error in errors),
            )
            return response

        primary = successful[0]
        assert primary.data is not None
        response.status = primary.status
        response.areas = [primary.data]
        response.observed_at = primary.data.observed_at
        response.is_estimate = primary.is_estimate
        response.notices = [
            _VENUE_NOTICE,
            "출처 서울특별시 · 2026년 서울시 인구데이터 (OA-21778)",
        ]
        for area in successful:
            assert area.data is not None
            timestamp = area.data.observed_at.strftime("%Y-%m-%d %H:%M KST")
            notice = f"{_OBSERVED_LABEL} · {area.area_name} · {area.distance_m:g}m · 기준 {timestamp}"
            if area.status == "stale":
                notice += " · 정보가 오래됐어요"
            response.notices.append(notice)
        return response

    async def get_area(self, area: SeoulArea, distance: float = 0.0, *, bypass_cache: bool = False,
                       cache_only: bool = False, cancel_orphaned_on_cancel: bool = False,
                       metrics: dict[str, object] | None = None) -> NearbyCrowdArea:
        """Return a bounded, status-bearing reading for an official Seoul area."""
        try:
            return await self._area_result(area, distance, bypass_cache=bypass_cache, cache_only=cache_only,
                                           cancel_orphaned_on_cancel=cancel_orphaned_on_cancel, metrics=metrics)
        except Exception:
            return NearbyCrowdArea(
                area_code=area.code, area_name=area.name, distance_m=max(0.0, round(distance, 1)),
                status="unavailable",
                error=SourceError(code="SOURCE_RESULT_ERROR", message="서울시 혼잡 정보를 가져오지 못했어요.", retryable=True),
            )

    async def get_trial_area(self, area: SeoulArea, *, fallback: NearbyCrowdArea | None = None,
                             retry_once: bool = False, circuit: TrialCrowdCircuit | None = None,
                             action_counts: dict[str, int] | None = None) -> NearbyCrowdArea:
        """Run a scoped recovery action against the normal provider and freshness checks."""
        counts = action_counts if action_counts is not None else {}
        if circuit is not None and (circuit.probing or (circuit.open_until is not None and monotonic() < circuit.open_until)):
            counts["blocked_calls"] = counts.get("blocked_calls", 0) + 1
            current = NearbyCrowdArea(area_code=area.code, area_name=area.name, distance_m=0, status="unavailable",
                                     error=SourceError(code="SOURCE_RETRY_DELAYED", message="혼잡 공급원 호출 대기 중", retryable=False))
        else:
            probing = circuit is not None and circuit.open_until is not None
            if probing:
                circuit.probing = True
                counts["half_open_probes"] = counts.get("half_open_probes", 0) + 1
            try:
                current = await self.get_area(area, bypass_cache=True)
                if retry_once and current.status == "unavailable" and current.error and current.error.retryable:
                    counts["retry_calls"] = counts.get("retry_calls", 0) + 1
                    current = await self.get_area(area, bypass_cache=True)
                if circuit is not None and current.status != "ok":
                    circuit.open_until = monotonic() + _TRIAL_CIRCUIT_SECONDS
                    if probing:
                        counts["half_open_failures"] = counts.get("half_open_failures", 0) + 1
                elif probing:
                    circuit.open_until = None
            finally:
                if probing:
                    circuit.probing = False
        if current.status == "ok" or fallback is None or fallback.status != "ok" or fallback.data is None:
            return current
        if fallback.area_code != area.code or not timedelta(0) <= as_kst(self._now()) - fallback.data.observed_at <= _STALE_AFTER:
            return current
        return fallback.model_copy(update={"last_success_used": True, "latest_fetch_failed": True})

    async def _area_result(self, area: SeoulArea, distance: float, *, bypass_cache: bool = False,
                           cache_only: bool = False, cancel_orphaned_on_cancel: bool = False,
                           metrics: dict[str, object] | None = None) -> NearbyCrowdArea:
        distance_m = max(0.1, round(distance, 1)) if distance > 0 else 0.0
        center, boundary = build_crowd_geometry(*area_geometry(area))
        reading, fallback = await self._reading(area.code, bypass_cache=bypass_cache, cache_only=cache_only,
                                                cancel_orphaned_on_cancel=cancel_orphaned_on_cancel,
                                                metrics=metrics)
        if isinstance(reading, SourceError):
            return NearbyCrowdArea(
                area_code=area.code, area_name=area.name, distance_m=distance_m,
                status="unavailable", error=reading,
                center=center, boundary=boundary,
            )
        return NearbyCrowdArea(
            area_code=area.code,
            area_name=area.name,
            distance_m=distance_m,
            status="stale" if as_kst(self._now()) - reading.observed_at > _STALE_AFTER else "ok",
            last_success_used=fallback,
            latest_fetch_failed=fallback,
            is_estimate=reading.is_estimate,
            center=center,
            boundary=boundary,
            data=CrowdArea(
                area_code=area.code,
                area_name=area.name,
                relation_type="contains" if distance == 0 else "adjacent",
                congest_level=reading.congest_level,
                congest_color=reading.congest_color,
                congest_message=reading.congest_message,
                population_min=reading.population_min,
                population_max=reading.population_max,
                observed_at=reading.observed_at,
                forecast=[],
                center=center,
                boundary=boundary,
            ),
        )

    async def _reading(self, area_code: str, *, bypass_cache: bool = False,
                       cache_only: bool = False, cancel_orphaned_on_cancel: bool = False,
                       metrics: dict[str, object] | None = None) -> tuple[PopulationReading | SourceError, bool]:
        today = as_kst(self._now()).date()
        if today != self._failure_day:
            self._failures.clear()
            self._failure_day = today

        cached = self._cache.get(area_code)
        if not bypass_cache and cached is not None and self._clock() < cached[0]:
            if metrics is not None:
                metrics["cache_hit_count"] = int(metrics.get("cache_hit_count", 0)) + 1
            return cached[1], False
        if cache_only:  # 외부 호출 없이 끝낸다: 지난 값이 45분 안이면 쓰고, 아니면 모름
            if cached is not None and timedelta(0) <= as_kst(self._now()) - cached[1].observed_at <= _STALE_AFTER:
                return cached[1], True
            return SourceError(code="SOURCE_STALE", message="저장된 혼잡 정보가 없어요.", retryable=True), False
        cooldown = self._failures.get(area_code)
        if not bypass_cache and cooldown and self._clock() < cooldown[1]:
            if cached is not None and timedelta(0) <= as_kst(self._now()) - cached[1].observed_at <= _STALE_AFTER:
                if metrics is not None:
                    metrics["cache_hit_count"] = int(metrics.get("cache_hit_count", 0)) + 1
                return cached[1], True
            return SourceError(code="SOURCE_RETRY_DELAYED", message="서울시 혼잡 정보 재조회 대기 중이에요.", retryable=True), False
        task = self._inflight.get(area_code)
        if task is None:
            task = asyncio.create_task(self._fetch(area_code, metrics=metrics))
            self._inflight[area_code] = task
        elif metrics is not None:
            metrics["shared_inflight_count"] = int(metrics.get("shared_inflight_count", 0)) + 1
            metrics["external_api_call_count"] = None
        # v1 취소 동작은 유지한다. v2 타임아웃은 다른 대기자가 없는 경우만 공급원 작업을 중단한다.
        self._waiters[area_code] = self._waiters.get(area_code, 0) + 1
        try:
            result = await asyncio.shield(task)
        except asyncio.CancelledError:
            if cancel_orphaned_on_cancel and self._waiters[area_code] == 1 and not task.done():
                task.cancel()
            raise
        finally:
            remaining = self._waiters[area_code] - 1
            if remaining:
                self._waiters[area_code] = remaining
            else:
                self._waiters.pop(area_code, None)
        if isinstance(result, SourceError) and not bypass_cache and cached is not None:
            age = as_kst(self._now()) - cached[1].observed_at
            if timedelta(0) <= age <= _STALE_AFTER:
                return cached[1], True
        return result, False

    async def _fetch(self, area_code: str, *, metrics: dict[str, object] | None = None) -> PopulationReading | SourceError:
        observe = isinstance(self._provider, SeoulCityData) and not self._provider._isolated_trial
        status = None
        try:
            try:
                quota = self._quota
            except ValueError:
                raise CityDataError("서울시 혼잡 조회 한도 설정을 확인해 주세요.", retryable=False) from None
            if metrics is not None and isinstance(self._provider, SeoulCityData):
                def count_request() -> None:
                    count = metrics.get("external_api_call_count")
                    if isinstance(count, int):
                        metrics["external_api_call_count"] = count + 1
                reading = await self._provider.fetch(area_code, quota, on_request=count_request)
            else:
                reading = await self._provider.fetch(area_code, quota)
            if reading.is_estimate:
                raise CityDataError("서울시 주변 지역 혼잡 관측 자료를 가져오지 못했어요.", retryable=True)
            if reading.observed_at > as_kst(self._now()):
                raise CityDataError("서울시 혼잡 기준 시각을 확인할 수 없어요.", retryable=True)
            self._cache[area_code] = (self._clock() + _CACHE_SECONDS, reading)
            self._failures.pop(area_code, None)
            status = "success" if as_kst(self._now()) - reading.observed_at <= _STALE_AFTER else "failed"
            return reading
        except CityDataError as exc:
            status = "failed"
            failures = self._failures.get(area_code, (0, 0))[0] + 1
            self._failures[area_code] = (failures, self._clock() + min(300 * (2 ** (failures - 1)), 1200))
            return exc.error
        except Exception:
            status = "failed"
            failures = self._failures.get(area_code, (0, 0))[0] + 1
            self._failures[area_code] = (failures, self._clock() + min(300 * (2 ** (failures - 1)), 1200))
            return SourceError(code="SOURCE_RESULT_ERROR", message="서울시 혼잡 정보를 가져오지 못했어요.", retryable=True)
        finally:
            self._inflight.pop(area_code, None)
            if observe and status is not None:
                cached = self._cache.get(area_code)
                if status == "failed" and cached is not None and self._failures.get(area_code):
                    if timedelta(0) <= as_kst(self._now()) - cached[1].observed_at <= _STALE_AFTER:
                        status = "partial"
                await record_result("seoul_crowd", status)


@lru_cache(maxsize=1)
def get_service() -> SeoulCrowdService:
    return SeoulCrowdService(SeoulCityData())


@asynccontextmanager
async def citydata_lifespan():
    service = get_service() if uses_real_crowd() else None
    if not isinstance(service, SeoulCrowdService) or not isinstance(service._provider, SeoulCityData):
        yield
        return
    async with service._provider.prepared():
        try:
            yield
        finally:
            loop = asyncio.get_running_loop()
            pending = [task for task in service._inflight.values() if task.get_loop() is loop]
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
