"""Read configured integration modes and existing collection records."""

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

from pydantic import BaseModel
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from api.providers.quota import QuotaGuard
from api.providers.traffic_incidents import utic_enabled
from shared.db.session import service_db_session

from . import api_call_status

Mode = Literal["live", "mock", "not_configured", "worker", "unused"]
Observation = Literal["unknown", "running", "success", "partial", "failed", "unavailable"]
ConfigState = Literal["enabled", "disabled_by_config", "missing_config", "excluded_from_scope"]
CallAvailability = Literal["callable", "quota_exhausted", "cooldown", "disabled"]
_KST = timezone(timedelta(hours=9))


class IntegrationStatus(BaseModel):
    id: str
    provider: str
    feature: str
    mode: Mode
    observation: Observation = "unknown"
    last_checked_at: datetime | None = None
    last_collection_success_at: datetime | None = None
    config_state: ConfigState = "enabled"
    call_availability: CallAvailability = "callable"
    last_success_at: datetime | None = None
    error_code: str | None = None
    error_summary: str | None = None
    cooldown_until: datetime | None = None


_COLLECTION_STATUS = text("""
    SELECT source.source_id, source.last_success_at, latest.status, COALESCE(latest.ended_at, latest.started_at)
    FROM public.data_sources AS source
    LEFT JOIN LATERAL (
        SELECT job.status, job.ended_at, job.started_at
        FROM public.ingestion_jobs AS job
        WHERE job.source_id = source.source_id
        ORDER BY job.started_at DESC, job.job_id DESC
        LIMIT 1
    ) AS latest ON true
    WHERE source.source_id IN ('tourapi', 'seoul_culture')
""")


def _has_key(key: str) -> bool:
    return bool(os.environ.get(key, "").strip())


def _mode(enabled: bool, key: str, *, disabled: Mode = "mock") -> Mode:
    if not enabled:
        return disabled
    return "live" if _has_key(key) else "not_configured"


def _configured_integrations() -> list[IntegrationStatus]:
    route = os.environ.get("ROUTE_PROVIDER")
    assistant = os.environ.get("ASSISTANT_PROVIDER")
    seoul_key = "SEOUL_OPEN_API_KEY"
    public_key = "DATA_GO_KR_SERVICE_KEY"
    kakao_key = "KAKAO_REST_API_KEY"
    public_transit = os.environ.get("TRANSIT_PROVIDER") == "real"
    traffic_incidents = os.environ.get("TRAFFIC_INCIDENT_PROVIDER") == "real"
    assistant_mode: Mode = (
        "worker" if assistant == "db" else _mode(assistant == "openai", "OPENAI_API_KEY")
    )
    bus_crowd = os.environ.get("BUS_CROWD_PROVIDER", "mock")
    bus_crowd_mode: Mode = "unused"
    if route != "kakao_car":
        if bus_crowd == "mock":
            bus_crowd_mode = "mock"
        elif bus_crowd == "real" and route == "real":
            bus_crowd_mode = _mode(True, public_key)

    integrations = (
        ("tmap", "TMAP", "대중교통 귀가 경로", _mode(route == "real", "TMAP_APP_KEY", disabled="unused" if route == "kakao_car" else "mock")),
        ("kakao_mobility", "카카오모빌리티", "차량 귀가 경로", _mode(route in {"real", "kakao_car"}, kakao_key)),
        ("kakao_places", "카카오 로컬", "주변 편의시설", _mode(
            os.environ.get("FACILITIES_PROVIDER") == "real", kakao_key,
        )),
        ("tourapi", "TourAPI", "전국 축제 수집", "worker"),
        ("seoul_culture", "서울시 문화행사", "서울 축제 수집", "worker"),
        ("seoul_crowd", "서울시 도시데이터", "실시간 혼잡도", _mode(
            os.environ.get("CROWD_PROVIDER") == "real", seoul_key,
        )),
        ("seoul_road", "서울시 TOPIS", "도로 소통", _mode(
            os.environ.get("ROAD_TRAFFIC_PROVIDER") == "real", seoul_key,
        )),
        ("seoul_incident", "서울시 TOPIS", "교통 돌발", _mode(traffic_incidents, seoul_key)),
        ("utic", "UTIC", "전국 교통 돌발", _mode(
            utic_enabled(), "UTIC_API_KEY", disabled="not_configured",
        )),
        ("seoul_bus", "서울시 버스", "서울 버스 도착", _mode(public_transit, public_key)),
        ("seoul_elevator", "서울교통공사", "지하철 승강기 가동현황", _mode(
            os.environ.get("METRO_ELEVATOR_LIVE", "").strip().lower() == "true",
            seoul_key,
            disabled="not_configured",
        )),
        ("seoul_subway", "서울시 지하철", "지하철 도착", _mode(public_transit, "SEOUL_SUBWAY_API_KEY")),
        ("tago", "TAGO", "지역 버스 도착", _mode(public_transit, public_key)),
        ("bus_crowd", "공공데이터포털", "버스 차내 혼잡도", bus_crowd_mode),
        ("kma", "기상청", "축제 날씨", _mode(os.environ.get("WEATHER_PROVIDER") == "real", public_key)),
        ("visit_forecast", "한국관광공사", "방문 예측", _mode(
            os.environ.get("VISIT_FORECAST_PROVIDER") == "real", public_key,
        )),
        ("openai", "OpenAI", "챗봇", assistant_mode),
    )
    return [
        IntegrationStatus(id=id_, provider=provider, feature=feature, mode=mode)
        for id_, provider, feature, mode in integrations
    ]


def _tmap_quota_exhausted() -> bool:
    try:
        limit = int(os.environ.get("ROUTE_TMAP_DAILY_LIMIT", "10"))
    except ValueError:
        return False
    if limit <= 0:
        return True
    quota_path = os.environ.get("ROUTE_QUOTA_FILE", "").strip()
    if not quota_path:
        return False
    try:
        data = json.loads(Path(quota_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    today = datetime.now(_KST).date().isoformat()
    if data.get("date") != today:
        return False
    used = data.get("counts", {}).get("tmap", 0)
    return isinstance(used, int) and used >= limit


def _flag_enabled(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def _apply_config_metadata(item: IntegrationStatus) -> IntegrationStatus:
    if item.id == "seoul_culture":
        if not _flag_enabled("SEOUL_CULTURE_ENABLED"):
            item.config_state = "excluded_from_scope"
            item.call_availability = "disabled"
        return item
    if item.id == "visit_forecast":
        item.config_state = "excluded_from_scope"
        if item.mode not in ("live", "worker"):
            item.call_availability = "disabled"
        return item
    if item.id == "utic":
        if not utic_enabled():
            item.config_state = "disabled_by_config"
            item.call_availability = "disabled"
        elif not _has_key("UTIC_API_KEY"):
            item.config_state = "missing_config"
            item.call_availability = "disabled"
        return item
    if item.id == "seoul_elevator":
        if not _flag_enabled("METRO_ELEVATOR_LIVE"):
            item.config_state = "disabled_by_config"
            item.call_availability = "disabled"
        elif not _has_key("SEOUL_OPEN_API_KEY"):
            item.config_state = "missing_config"
            item.call_availability = "disabled"
        return item
    if item.mode == "not_configured":
        item.config_state = "missing_config"
        item.call_availability = "disabled"
    elif item.mode in ("mock", "unused"):
        item.config_state = "disabled_by_config"
        item.call_availability = "disabled"
    elif item.id == "tmap" and item.mode == "live" and _tmap_quota_exhausted():
        item.call_availability = "quota_exhausted"
    elif item.id == "kakao_places" and item.mode == "live":
        try:
            quota = QuotaGuard().status()["kakao_local"]
        except (OSError, ValueError, KeyError, TypeError):
            item.call_availability = "disabled"
            item.error_code = "QUOTA_UNAVAILABLE"
            item.error_summary = "카카오 장소 조회 한도를 확인할 수 없어요."
        else:
            if quota["used"] >= quota["limit"]:
                item.call_availability = "quota_exhausted"
                item.error_code = "QUOTA_EXHAUSTED"
                item.error_summary = "카카오 장소 일일 조회 한도를 다 썼어요."
    return item


def list_integrations() -> list[IntegrationStatus]:
    integrations = [_apply_config_metadata(item) for item in _configured_integrations()]
    collections = {item.id: item for item in integrations if item.id in {"tourapi", "seoul_culture"}}
    try:
        with service_db_session() as db:
            db.execute(text("SET LOCAL statement_timeout = '1000ms'"))
            rows = db.execute(_COLLECTION_STATUS).all()
    except (SQLAlchemyError, OSError, RuntimeError, ValueError):
        for item in collections.values():
            item.observation = "unavailable"
    else:
        for source_id, last_success_at, status, checked_at in rows:
            item = collections[source_id]
            item.observation = status or "unknown"
            item.last_collection_success_at = last_success_at
            item.last_success_at = last_success_at
            item.last_checked_at = checked_at
    tracked = {
        item.id: item for item in integrations
        if item.id in api_call_status.TRACKED and item.mode in ("live", "worker")
    }
    if tracked:
        try:
            if api_call_status.read_results is api_call_status._DEFAULT_READ_RESULTS:
                recent = api_call_status.read_detailed_results()
            else:
                recent = {
                    provider: {
                        "status": status,
                        "checked_at": checked_at,
                        "last_success_at": checked_at if status == "success" else None,
                    }
                    for provider, (status, checked_at) in api_call_status.read_results().items()
                }
        except (RedisError, OSError, ValueError):
            for item in tracked.values():
                item.observation = "unavailable"
        else:
            now_utc = datetime.now(timezone.utc)
            for provider, entry in recent.items():
                if provider in tracked:
                    target = tracked[provider]
                    target.observation = entry["status"]
                    target.last_checked_at = entry["checked_at"]
                    target.last_success_at = entry.get("last_success_at")
                    if target.error_code is None:
                        target.error_code = entry.get("error_code")
                        target.error_summary = entry.get("error_summary")
                    cooldown_until = entry.get("cooldown_until")
                    if cooldown_until is not None and cooldown_until > now_utc:
                        target.cooldown_until = cooldown_until
                        if target.call_availability == "callable":
                            target.call_availability = "cooldown"
    return integrations
