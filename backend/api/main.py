import asyncio
import logging
import re
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress

from dotenv import find_dotenv, load_dotenv

# Load project-root feature flags before importing modules that select providers.
# The backend is commonly started from ./backend, so find_dotenv walks up to the root.
load_dotenv(find_dotenv(usecwd=True), override=False)

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.exc import TimeoutError as DBPoolTimeout
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException

from api.errors import (
    ApiError,
    error_response,
    handle_api_error,
    handle_db_pool_timeout,
    handle_http_error,
    handle_unexpected_error,
    handle_validation_error,
)
from api.auth.state import enforce_login_limit
from api.auth.tokens import uses_auth_db
from api.providers import traffic_incidents
from api.request_logs import (
    ADMIN_REVIEW_PATH, RECOMMENDED_FESTIVALS_PATH, REPORT_PATHS, admin_festival_endpoint, admin_notice_endpoint, admin_operation_endpoint, admin_rag_document_endpoint, assistant_endpoint, auth_endpoint, chat_endpoint, companion_endpoint, friends_endpoint,
    me_endpoint, private_endpoint, request_logger,
)
from api.realtime import chat_socket, job_events
from api.routers import health
from api.routers.accounts import auth, favorites, users
from api.routers.admin import festival_review, festivals as admin_festivals, notices, rag_documents as admin_rag_documents, reports as admin_reports
from api.routers.assistant import agent_jobs, chatbot
from api.routers.community import chat, companions, friends, notifications, reports
from api.routers.festivals import catalog, info, onsite, recommendations
from api.routers.festivals.catalog import uses_festival_db
from api.routers.routes import routes
from api.services.assistant import uses_assistant_db
from api.services import real_festival_info
from api.services.real_routes import set_public_crowd_preload_ready, uses_real_routes
from api.healing import metrics as route_metrics
from api.services.route_step47_multisource_selection import SDOT_LOAD_ERRORS, prewarm_sdot
from api.services.seoul_crowd import citydata_lifespan, uses_real_crowd
from ulid import ULID

_logger = logging.getLogger(__name__)

@asynccontextmanager
async def _api_lifespan(_app: FastAPI) -> AsyncIterator[dict[str, traffic_incidents.UticSnapshotStore] | None]:
    # 첫 요청 전에 앱 계정 연결을 준비한다. 실패 시에도 health에서 상태를 확인할 수 있다.
    if health.uses_health_db():
        for attempt in range(3):
            if await health.db_is_ready():
                break
            if attempt < 2:
                await asyncio.sleep(0.5)

    if uses_real_routes():
        public_crowd_preload_ready = True
        try:
            await run_in_threadpool(prewarm_sdot)
            from api.services.route_nearby_crowd import _cached_sdot_audit
            from api.services.route_step46_open_data import resolve_sdot_locations_path, resolve_step45_dir
            await run_in_threadpool(_cached_sdot_audit, resolve_step45_dir(), resolve_sdot_locations_path())
        except SDOT_LOAD_ERRORS as error:
            public_crowd_preload_ready = False
            _logger.warning("S-DoT startup preload unavailable (%s)", type(error).__name__)
        try:
            from api.services.route_step49_kakao_adapter import resolve_bis_catalog
            from api.services.route_nearby_facility import _stop_lines_index
            from api.services import metro_map
            bis_catalog = await run_in_threadpool(resolve_bis_catalog)
            if bis_catalog is None:
                public_crowd_preload_ready = False
                _logger.warning("BIS startup preload unavailable")
            else:
                await run_in_threadpool(_stop_lines_index, bis_catalog)
                await run_in_threadpool(metro_map.load_catalog)
                from api.services.metro_station_access import load_stations
                from api.services.route_nearby_crowd import _map_facilities
                stations = await run_in_threadpool(load_stations)
                station_items = stations.values() if isinstance(stations, dict) else stations
                station_points = [
                    {"lat": item["lat"], "lng": item["lng"]}
                    if isinstance(item, dict)
                    else {"lat": getattr(item, "lat", None), "lng": getattr(item, "lng", None)}
                    for item in station_items
                ]
                station_points = [p for p in station_points if isinstance(p["lat"], (int, float)) and isinstance(p["lng"], (int, float))]
                if station_points:
                    await run_in_threadpool(_map_facilities, station_points)
        except (OSError, ValueError, KeyError) as error:
            public_crowd_preload_ready = False
            _logger.warning("BIS startup preload unavailable (%s)", type(error).__name__)
        try:
            from api.services.subway_onboard_reference import prewarm_subway_reference
            await run_in_threadpool(prewarm_subway_reference)
        except (OSError, ValueError, KeyError, UnicodeError) as error:
            public_crowd_preload_ready = False
            _logger.warning("Subway reference startup preload unavailable (%s)", type(error).__name__)
        try:
            from api.services.route_step46_open_data import (
                LINE9_PRIORITY_FILENAME, load_line9_2026, resolve_step45_dir,
            )
            line9_path = resolve_step45_dir() / LINE9_PRIORITY_FILENAME
            if line9_path.is_file():
                await run_in_threadpool(load_line9_2026, str(line9_path))
            else:
                public_crowd_preload_ready = False
                _logger.warning("Line 9 startup preload unavailable")
        except (OSError, ValueError, KeyError) as error:
            public_crowd_preload_ready = False
            _logger.warning("Line 9 startup preload unavailable (%s)", type(error).__name__)
        set_public_crowd_preload_ready(public_crowd_preload_ready)

    async with citydata_lifespan():
        if not traffic_incidents.utic_enabled():
            yield
            return

        store = traffic_incidents.MemoryUticSnapshotStore()
        worker = asyncio.create_task(
            traffic_incidents.refresh_utic(real_festival_info.get_service().source, store), name="utic-refresh",
        )
        try:
            yield {"utic_store": store}
        finally:
            worker.cancel()
            with suppress(asyncio.CancelledError):
                await worker


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with route_metrics.lifespan(), _api_lifespan(app) as state:
        yield state


app = FastAPI(title="놀다가 API (mock)", version="0.1.0-mock", lifespan=lifespan)
app.add_middleware(route_metrics.RouteMetricsMiddleware)
app.add_exception_handler(ApiError, handle_api_error)
app.add_exception_handler(DBPoolTimeout, handle_db_pool_timeout)
app.add_exception_handler(RequestValidationError, handle_validation_error)
app.add_exception_handler(HTTPException, handle_http_error)
app.add_exception_handler(Exception, handle_unexpected_error)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000", "http://localhost:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=[
        "X-Request-ID",
        "X-Route-Access-Token",
        "X-Run-Access-Token",
        "X-Mock-Scenario",
        "Authorization",
    ],
    expose_headers=["X-Request-ID"],
)


@app.middleware("http")
async def add_response_headers(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    request_id = request.headers.get("X-Request-ID", "")
    if not 1 <= len(request_id) <= 64:
        request_id = "req_" + str(ULID())
    request.state.request_id = request_id
    endpoint = private_endpoint(request.url.path)
    is_assistant = assistant_endpoint(request.url.path) is not None
    private_response = (
        is_assistant or companion_endpoint(request.url.path) is not None
        or endpoint in REPORT_PATHS or endpoint == RECOMMENDED_FESTIVALS_PATH
        or request.url.path.startswith("/api/v1/admin/")
    )
    try:
        if endpoint == "/api/v1/auth/login" and request.method == "POST" and uses_auth_db():
            await run_in_threadpool(enforce_login_limit, request.client.host if request.client else "unknown")
        response = await call_next(request)
    except ApiError as error:
        response = await handle_api_error(request, error)
    except Exception as error:
        if endpoint is None:
            raise
        # The server traceback can contain input values from an unexpected error.
        response = await handle_unexpected_error(request, error)
        if (uses_auth_db() and _auth_data_endpoint(request.url.path)) or (is_assistant and uses_assistant_db()):
            del response.headers["X-Mock"]
        if private_response:
            response.headers["Cache-Control"] = "private, no-store"
        request_logger.error(
            "endpoint=%s request_id=%r http_status=500 error=INTERNAL_SERVER_ERROR",
            endpoint, '-' if is_assistant else request_id,
        )
        return response
    if (
        response.status_code == 400
        and request.method == "OPTIONS"
        and "origin" in request.headers
        and "access-control-request-method" in request.headers
    ):
        response = error_response(
            request,
            ApiError(400, "HTTP_ERROR", "허용되지 않은 교차 출처 요청입니다."),
            {
                name: value
                for name, value in response.headers.items()
                if name.startswith("access-control-") or name == "vary"
            },
        )
    response.headers["X-Request-ID"] = request_id
    if "Access-Control-Expose-Headers" in response.headers:
        for header in ("Retry-After", "X-Route-Access-Token"):
            if header in response.headers:
                response.headers["Access-Control-Expose-Headers"] += f", {header}"
    if not _serves_real_data(request):
        response.headers["X-Mock"] = "true"
    elif "X-Mock" in response.headers and (
        _REAL_ROUTE_PATHS.match(request.url.path) or _REAL_CROWD_PATH.match(request.url.path)
        or _CROWD_MAP_PATH.match(request.url.path)
        or _auth_data_endpoint(request.url.path)
        or _REAL_FESTIVAL_PATHS.match(request.url.path) or _FESTIVAL_INFO_PATH.match(request.url.path) or is_assistant
    ):
        del response.headers["X-Mock"]
    if private_response:
        response.headers["Cache-Control"] = "private, no-store"
    if endpoint is not None:
        request_logger.info(
            "endpoint=%s request_id=%r http_status=%d result_status=%s route_request_id=%s",
            endpoint, '-' if is_assistant else request_id, response.status_code, getattr(request.state, "result_status", "-"),
            getattr(request.state, "route_request_id", "-"),
        )
    return response


_REAL_FESTIVAL_PATHS = re.compile(r"^/api/v1/festivals(/(?:popular|recent|discover|fst_[0-9A-Za-z]{6,26}))?/?$")
_HEALTH_PATH = re.compile(r"^/api/v1/health/?$")
_REAL_ROUTE_PATHS = re.compile(r"^/api/v1/routes/(return|visit)(/[^/]+)?/?$")
_REAL_CROWD_PATH = re.compile(r"^/api/v1/festivals/[^/]+/crowd/?$")
_CROWD_MAP_PATH = re.compile(r"^/api/v1/festivals/[^/]+/crowd-map/?$")
_FESTIVAL_INFO_PATH = re.compile(
    r"^/api/v1/festivals/[^/]+/(facilities|notices|weather|transit|traffic-incidents|visit-forecast)/?$"
)


def _auth_data_endpoint(path: str) -> str | None:
    normalized = path.rstrip("/")
    if normalized in REPORT_PATHS or normalized in (ADMIN_REVIEW_PATH, RECOMMENDED_FESTIVALS_PATH):
        return normalized
    return admin_festival_endpoint(path) or admin_notice_endpoint(path) or admin_rag_document_endpoint(path) or admin_operation_endpoint(path) or auth_endpoint(path) or me_endpoint(path) or friends_endpoint(path) or companion_endpoint(path) or chat_endpoint(path)


def _serves_real_data(request: Request) -> bool:
    path = request.url.path
    info_path = _FESTIVAL_INFO_PATH.match(path)
    return (
        (bool(_HEALTH_PATH.match(path)) and health.uses_health_db())
        or (uses_assistant_db() and assistant_endpoint(path) is not None)
        or (uses_festival_db() and bool(_REAL_FESTIVAL_PATHS.match(path)))
        or (bool(_REAL_ROUTE_PATHS.match(path)) and routes.uses_real_route_request(request))
        or (uses_real_crowd() and bool(_REAL_CROWD_PATH.match(path)))
        or bool(_CROWD_MAP_PATH.match(path))
        or (uses_auth_db() and _auth_data_endpoint(path) is not None)
        or (info_path is not None and real_festival_info.uses_real_info(info_path[1]))
    )


from api.routers.admin import healing as admin_healing, management as admin_management, operations as admin_operations
app.include_router(admin_operations.router, prefix="/api/v1")

for module in (health, recommendations, catalog, routes, chatbot, agent_jobs, job_events, auth):
    app.include_router(module.router, prefix="/api/v1")
for module in (
    info, onsite, favorites, users, friends, companions, chat, notifications, chat_socket, festival_review, reports,
    admin_reports, notices, admin_festivals, admin_rag_documents, admin_healing, admin_management,
):
    app.include_router(module.router, prefix="/api/v1")
