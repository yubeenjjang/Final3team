import hmac
import os
from typing import Annotated

from fastapi import APIRouter, Header, Path, Query, Request
from api.errors import ApiError

from api.providers.traffic_incidents import DEFAULT_RADIUS_M, MAX_RADIUS_M, MIN_RADIUS_M
from api.schemas.festival_info import (
    CrowdResponse, FacilitiesResponse, NoticeResponse, NoticeType, RealCrowdResponse, TrafficIncidentResponse,
    TrafficIncidentType, TransitMode, TransitResponse, VisitForecastResponse, WeatherResponse,
)
from api.schemas.festivals import FESTIVAL_ID_PATTERN
from api.services import crowd_map, facilities, metro_map, mock_festival_info, real_festival_info, seoul_crowd

router = APIRouter(prefix="/festivals")
FestivalId = Annotated[str, Path(pattern=FESTIVAL_ID_PATTERN)]
Scenario = Annotated[str | None, Header(alias="X-Mock-Scenario")]


@router.get("/{festival_id}/crowd-map")
async def get_crowd_map(request: Request, festival_id: FestivalId,
                        include_population: bool = True, include_roads: bool = True,
                        include_metro_access: bool = True,
                        south: Annotated[float | None, Query(ge=-90, le=90)] = None,
                        west: Annotated[float | None, Query(ge=-180, le=180)] = None,
                        north: Annotated[float | None, Query(ge=-90, le=90)] = None,
                        east: Annotated[float | None, Query(ge=-180, le=180)] = None) -> dict[str, object]:
    viewport = None
    if any(value is not None for value in (south, west, north, east)):
        if south is None or west is None or north is None or east is None or south >= north or west >= east:
            raise ApiError(422, "INVALID_ROAD_VIEWPORT", "지도 범위를 확인해 주세요.")
        viewport = (south, west, north, east)
    result = await crowd_map.get_crowd_map(festival_id, include_population=include_population,
                                            include_roads=include_roads, include_metro_access=include_metro_access,
                                            road_viewport=viewport)
    request.state.result_status = result["layers"]["population"]["status"]
    return result


@router.get("/{festival_id}/metro-stations")
async def get_metro_stations(request: Request, festival_id: FestivalId) -> dict[str, object]:
    result = await metro_map.list_stations(festival_id)
    request.state.result_status = result["status"]
    return result


@router.get("/{festival_id}/facilities")
async def get_facilities(
    request: Request, festival_id: FestivalId,
    categories: str | None = None,
    radius_m: Annotated[int, Query(ge=100, le=3000)] = 1000,
    limit_per_category: Annotated[int, Query(ge=1, le=50)] = 20,
) -> FacilitiesResponse:
    result = await facilities.get_facilities(
        festival_id, facilities.parse_categories(categories), radius_m, limit_per_category,
    )
    request.state.result_status = result.status
    return result


@router.get("/{festival_id}/notices")
async def get_notices(
    request: Request,
    festival_id: FestivalId,
    notice_type: Annotated[NoticeType | None, Query(alias="type")] = None,
    active_only: bool = True,
    scenario: Scenario = None,
) -> NoticeResponse:
    if real_festival_info.uses_real_info("notices"):
        result = await real_festival_info.get_service().notices(festival_id, notice_type, active_only)
    else:
        result = await mock_festival_info.get_notices(festival_id, notice_type, active_only, scenario)
    request.state.result_status = result.status
    return result


@router.get("/{festival_id}/weather")
async def get_weather(request: Request, festival_id: FestivalId, scenario: Scenario = None) -> WeatherResponse:
    if real_festival_info.uses_real_info("weather"):
        result = await real_festival_info.get_service().weather(festival_id)
    else:
        result = await mock_festival_info.get_weather(festival_id, scenario)
    request.state.result_status = result.status
    return result


@router.get("/{festival_id}/transit")
async def get_transit(
    request: Request, festival_id: FestivalId, mode: TransitMode = "all",
    radius_m: Annotated[int, Query(ge=100, le=1000)] = 500,
    limit: Annotated[int, Query(ge=1, le=10)] = 10,
    scenario: Scenario = None,
) -> TransitResponse:
    if real_festival_info.uses_real_info("transit"):
        result = await real_festival_info.get_service().transit(festival_id, mode, radius_m, limit)
    else:
        result = await mock_festival_info.get_transit(festival_id, mode, radius_m, limit, scenario)
    request.state.result_status = result.status
    return result


@router.get("/{festival_id}/traffic-incidents")
async def get_traffic_incidents(
    request: Request, festival_id: FestivalId,
    radius_m: Annotated[int, Query(ge=MIN_RADIUS_M, le=MAX_RADIUS_M)] = DEFAULT_RADIUS_M,
    kind: Annotated[TrafficIncidentType | None, Query(alias="type")] = None,
    scenario: Scenario = None,
) -> TrafficIncidentResponse:
    if real_festival_info.uses_real_info("traffic-incidents"):
        result = await real_festival_info.get_service().traffic(
            festival_id, radius_m, kind, utic_store=getattr(request.state, "utic_store", None),
        )
    else:
        result = await mock_festival_info.get_traffic_incidents(festival_id, radius_m, kind, scenario)
    request.state.result_status = result.status
    return result


@router.get("/{festival_id}/visit-forecast")
async def get_visit_forecast(
    request: Request, festival_id: FestivalId,
    days: Annotated[int, Query(ge=1, le=30)] = 7, scenario: Scenario = None,
) -> VisitForecastResponse:
    if real_festival_info.uses_real_info("visit-forecast"):
        result = await real_festival_info.get_service().forecast(festival_id, days)
    else:
        result = await mock_festival_info.get_visit_forecast(festival_id, days, scenario)
    request.state.result_status = result.status
    return result


@router.get("/{festival_id}/crowd")
async def get_crowd(
    request: Request, festival_id: FestivalId, scenario: Scenario = None,
    recheck: bool = False,
    recheck_token: Annotated[str | None, Header(alias="X-Crowd-Recheck-Token")] = None,
) -> RealCrowdResponse | CrowdResponse:
    if scenario is not None and scenario.startswith("demo_"):
        expected_token = os.environ.get("CROWD_RECHECK_TOKEN", "")
        expected_request = os.environ.get("ASSISTANT_CROWD_DEMO_REQUEST_ID", "")
        received_request = request.headers.get("X-Crowd-Demo-Request-ID", "")
        if not (
            os.environ.get("ASSISTANT_CROWD_DEMO_ENABLED") == "true"
            and os.environ.get("APP_ENV") == "local"
            and not seoul_crowd.uses_real_crowd()
            and expected_token and recheck_token
            and hmac.compare_digest(recheck_token, expected_token)
            and expected_request and received_request
            and hmac.compare_digest(received_request, expected_request)
            and festival_id == os.environ.get("ASSISTANT_CROWD_DEMO_FESTIVAL_ID")
            and scenario in {"demo_stale", "demo_fresh", "demo_source_error"}
            and (recheck or scenario == "demo_stale")
        ):
            raise ApiError(403, "CROWD_DEMO_FORBIDDEN", "혼잡 시연 요청이 허용되지 않습니다.")
    if recheck:
        expected = os.environ.get("CROWD_RECHECK_TOKEN", "")
        if not expected or not recheck_token or not hmac.compare_digest(recheck_token, expected):
            raise ApiError(403, "CROWD_RECHECK_FORBIDDEN", "혼잡 원본 재조회 권한이 없습니다.")
    if seoul_crowd.uses_real_crowd():
        result = await seoul_crowd.get_service().get_crowd(festival_id, bypass_cache=recheck)
    else:
        result = await mock_festival_info.get_crowd(festival_id, scenario)
    request.state.result_status = result.status
    return result
