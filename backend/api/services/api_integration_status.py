"""Read configured integration modes and existing collection records."""

import os
from datetime import datetime
from typing import Literal

from pydantic import BaseModel
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from api.providers.traffic_incidents import utic_enabled
from shared.db.session import service_db_session

from . import api_call_status

Mode = Literal["live", "mock", "not_configured", "worker", "unused"]
Observation = Literal["unknown", "running", "success", "partial", "failed", "unavailable"]


class IntegrationStatus(BaseModel):
    id: str
    provider: str
    feature: str
    mode: Mode
    observation: Observation = "unknown"
    last_checked_at: datetime | None = None
    last_collection_success_at: datetime | None = None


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


def list_integrations() -> list[IntegrationStatus]:
    integrations = _configured_integrations()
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
            item.last_checked_at = checked_at
    tracked = {
        item.id: item for item in integrations
        if item.id in api_call_status.TRACKED and item.mode in ("live", "worker")
    }
    if tracked:
        try:
            recent = api_call_status.read_results()
        except (RedisError, OSError, ValueError):
            for item in tracked.values():
                item.observation = "unavailable"
        else:
            for provider, (status, checked_at) in recent.items():
                if provider in tracked:
                    tracked[provider].observation = status
                    tracked[provider].last_checked_at = checked_at
    return integrations
