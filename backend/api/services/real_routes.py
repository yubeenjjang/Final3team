import asyncio
import hashlib
import hmac
import json
import logging
import os
import secrets
from base64 import b32encode
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace
from copy import deepcopy
from datetime import datetime, timedelta
from functools import lru_cache
from math import inf
from pathlib import Path
from typing import Protocol

from sqlalchemy import RowMapping
from sqlalchemy.exc import TimeoutError as DBPoolTimeout

from api.errors import SERVICE_BUSY_CODE, SERVICE_BUSY_MESSAGE, ApiError
from api.providers.kakao import KakaoClient
from api.providers.quota import QuotaGuard, QuotaProvider
from api.providers.route_base import (
    KST,
    Coordinates,
    ErrorKind,
    ProviderError,
    ProviderName,
    ProviderResult,
    RouteQuery,
    as_kst,
)
from api.providers.tmap import SERVICE_ENDED_NOTICE, TmapClient
from api.repositories.route_store import TOKEN_TTL, RouteStore, stored_candidates, token_hash
from api.schemas.festivals import FestivalDetail
from api.healing import metrics as route_metrics
from api.healing.r2_runtime import (
    R2DistributedGate,
    R2QueueTimeoutError,
    ROUTE_OVERLOADED_CODE,
    ROUTE_OVERLOADED_MESSAGE,
    ROUTE_QUEUE_TIMEOUT_CODE,
    ROUTE_QUEUE_TIMEOUT_MESSAGE,
)
from api.schemas.routes import Endpoint, FestivalEndpoint, RouteDirection, RoutePreference, RouteRequest, RouteStatus
from api.services.api_call_status import CallResult, record_sync_result
from api.services.festival_lookup import find_festival
from api.services.metro_accessibility import (
    accessibility_notices,
    attach_accessibility,
    rank_accessible_candidates,
)
from api.services.notice_lookup import control_reader
from api.services.notices import (
    CONTROL_CHANGED_CODE, CONTROL_CHANGED_MESSAGE, NO_CONTROL_VERSION, ControlReader, ControlSnapshot,
)
from api.services.mock_routes import (
    _CONTROL_NOTICE,
    _FAILURES,
    _RETRY_AFTER_S,
    _format_endpoint,
    _new_id, _random_id,
)

_SYNC_WAIT_S = 3
_KAKAO_SYNC_WAIT_S = 8
_REQUEST_LIMIT_S = 10
_FLIGHT_LIMIT_S = 12
_CACHE_TTL_S = 60
_STARTUP_SECRET = secrets.token_bytes(32)
_FASTEST_FIELDS = ("duration_min", "transfers", "walk_m")
_PREFERENCE_FIELDS = {
    "fewest_transfers": ("transfers", "duration_min", "walk_m"),
    "min_walk": ("walk_m", "duration_min", "transfers"),
}
_logger = logging.getLogger(__name__)


def _record_route_call(integration: str, status: CallResult) -> None:
    try:
        record_sync_result(integration, status)
    except Exception:
        _logger.warning("경로 공급원 호출 상태 기록에 실패했습니다.")


def _rank_candidates(
    candidates: list[dict[str, object]], preference: RoutePreference, *, walk_estimated: bool = False,
) -> list[dict[str, object]]:
    # 카카오는 첫·끝 도보를 직선 거리로 추정하므로 이유 문장의 도보 거리에 "약"을 붙인다.
    enriched = attach_accessibility(candidates, walk_estimated=walk_estimated)
    for candidate in enriched:
        legs = candidate.get("legs", [])
        if any("transit_id_source" in leg for leg in legs):
            candidate["legs"] = [
                {key: value for key, value in leg.items() if key != "transit_id_source"}
                for leg in legs
            ]
    if preference == "accessible":
        return rank_accessible_candidates(enriched)

    # less_crowded 등 다른 선호 정렬은 기존 규칙을 유지한다.
    fields = _PREFERENCE_FIELDS.get(preference, _FASTEST_FIELDS)

    def key(candidate: dict[str, object]) -> tuple[float, ...]:
        values = (candidate.get(field) for field in fields)
        return tuple(value if isinstance(value, (int, float)) else inf for value in values)

    return sorted(enriched, key=key)


@dataclass(frozen=True)
class _Failure:
    code: str
    message: str
    retryable: bool = False
    status: RouteStatus = "unavailable"
    http_status: int = 200
    notices: tuple[str, ...] = ()


_UPSTREAM_ERROR = _Failure(*_FAILURES["async_unavailable"])
_TIMEOUT = _Failure(*_FAILURES["async_timeout"], status="timed_out")
_QUEUE_TIMEOUT = _Failure(
    ROUTE_QUEUE_TIMEOUT_CODE, ROUTE_QUEUE_TIMEOUT_MESSAGE, True, status="timed_out", http_status=504,
)
_ROUTE_OVERLOADED = _Failure(
    ROUTE_OVERLOADED_CODE, ROUTE_OVERLOADED_MESSAGE, True, status="rejected", http_status=503,
)
_SECONDARY_ONLY = _Failure(*_FAILURES["async_secondary_sync_only"])
_QUOTA_EXCEEDED = _Failure(*_FAILURES["async_quota_exceeded"])
_RESULT_EXPIRED = _Failure("ROUTE_RESULT_EXPIRED", "경로가 만료됐어요. 다시 조회해 주세요.", True)
_DB_RESULT_EXPIRED = replace(
    _RESULT_EXPIRED, message="경로 보관 시간이 지났어요. 새 경로를 다시 요청해 주세요.", retryable=False,
)
_ACCESS_EXPIRED = _Failure("ROUTE_ACCESS_EXPIRED", "경로 조회 시간이 지났어요. 새 요청 ID로 다시 요청해 주세요.")
_DB_UNAVAILABLE = _Failure(
    "ROUTE_STORE_UNAVAILABLE", "귀가 요청 저장소에 연결할 수 없어요.", True, http_status=503,
)
_CONTROL_CHANGED = _Failure(CONTROL_CHANGED_CODE, CONTROL_CHANGED_MESSAGE, True)
_DB_BUSY = _Failure(SERVICE_BUSY_CODE, SERVICE_BUSY_MESSAGE, True, http_status=503)
_PROVIDER_FAILURES: dict[ErrorKind, _Failure] = {
    "too_close": _Failure("ROUTE_NO_RESULT", "걸어서 갈 수 있는 거리예요"),
    "no_result": _Failure(*_FAILURES["async_no_result"]),
    "service_ended": _Failure(
        "ROUTE_NO_RESULT", "지금은 대중교통으로 갈 수 없어요",
        notices=(SERVICE_ENDED_NOTICE,),
    ),
    "bad_request": _Failure("ROUTE_INVALID", "출발지와 도착지를 확인해 주세요."),
    "timeout": _TIMEOUT,
}


class _TransitProvider(Protocol):
    def query(self, query: RouteQuery) -> ProviderResult: ...


class _KakaoProvider(_TransitProvider, Protocol):
    def search_place(self, query: str) -> tuple[float, float, str]: ...
    def search_address(self, address: str) -> tuple[float, float]: ...
    def query_car(self, query: RouteQuery) -> ProviderResult: ...


class _Quota(Protocol):
    def try_acquire(self, provider: QuotaProvider) -> bool: ...


@dataclass
class _CachedRoute:
    key: str
    valid_until: datetime
    result: ProviderResult | None = field(repr=False)
    request_keys: set[str] = field(default_factory=set, repr=False)
    nearby_by_id: dict[str, dict] = field(default_factory=dict, repr=False)
    db_route_ids: set[str] = field(default_factory=set, repr=False)
    original_result: ProviderResult | None = field(default=None, repr=False)
    incidents: dict | None = field(default=None, repr=False)
    incident_lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False, compare=False)


@dataclass
class _SecondarySelection:
    token: str = field(repr=False)
    valid_until: datetime
    control_version: str
    festival_id: str
    candidates: list[dict[str, object]] = field(repr=False)
    bus_legs: dict[str, list[dict[str, object]]] = field(repr=False)
    subway_legs: dict[str, list[dict[str, object]]] = field(default_factory=dict, repr=False)
    crowd_summary: dict[str, object] | None = field(default=None, repr=False)
    crowd_status: str = "pending"
    identification_task: asyncio.Task[None] | None = field(default=None, repr=False)
    station_task: asyncio.Task[None] | None = field(default=None, repr=False)
    expiry_task: asyncio.Task[None] | None = field(default=None, repr=False)
    incidents: dict | None = field(default=None, repr=False)
    incident_lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False, compare=False)


@dataclass
class _RouteRecord:
    route_id: str
    access_token: str = field(repr=False)
    direction: RouteDirection
    request: RouteRequest | None = field(repr=False)
    request_key: str = field(repr=False)
    festival_id: str
    body_hash: str = field(repr=False)
    depart_at: datetime
    updated_at: datetime
    sync_deadline: float
    deadline: float
    accepted: bool = False
    task: asyncio.Task[ProviderResult | None] | None = field(default=None, repr=False)
    festival: FestivalDetail | None = None
    cached: _CachedRoute | None = None
    failure: _Failure | None = None
    route_key: str | None = None
    source_type: str = "fresh"
    control: ControlSnapshot = field(default_factory=ControlSnapshot)
    nearby_crowd_decision: dict | None = field(default=None, repr=False)
    crowd_v2: dict[str, object] | None = field(default=None, repr=False)
    crowd_status: str = "pending"
    run_id: str | None = None
    kakao_sync: bool = False
    secondary_selection_expired: bool = False


_RouteOutcome = _CachedRoute | ProviderResult | _Failure
_PrimaryResult = _CachedRoute | _Failure | ErrorKind


def uses_real_routes() -> bool:
    return os.environ.get("ROUTE_PROVIDER") in {"real", "kakao_car"}


# Each worker sets this after loading the official live area mapping.
_PUBLIC_CROWD_PRELOAD_READY = True


def set_public_crowd_preload_ready(ready: bool) -> None:
    global _PUBLIC_CROWD_PRELOAD_READY
    _PUBLIC_CROWD_PRELOAD_READY = ready


def _secondary_bus_catalog(folder: str):
    # Reuse STEP 49's startup BIS catalog. A separate cache reparsed the same
    # four CSVs on the first nearby request, consuming the Kakao sync window.
    from api.services.route_step49_kakao_adapter import resolve_bis_catalog
    return resolve_bis_catalog(folder)


def _bus_catalog_folder() -> str | None:
    folder = os.environ.get("ROUTE_ROAD_SOURCE_DIR") or os.environ.get("ROUTE_TOPIS_ROAD_DATA_DIR")
    local = Path(__file__).resolve().parents[3] / "output" / "road_source"
    if not folder and (local / "bus_routes.csv").exists():
        folder = str(local)
    return folder


def _bus_catalog_if_available(folder: str | None = None):
    folder = folder or _bus_catalog_folder()
    try:
        return _secondary_bus_catalog(folder) if folder else None
    except (OSError, KeyError, ValueError):
        return None


def _uses_kakao_walk(result: ProviderResult) -> bool:
    return any(leg.get("source") in ("kakao_walk", "kakao_affiliate_walk")
               for candidate in result.candidates for leg in candidate.get("legs", []))


def _diverse_supplement_targets(selected: dict, observed: dict, connected: set) -> list:
    """Keep crowd-grade priority; use both modes when a grade offers them."""
    from api.services.route_nearby_crowd import LEVELS

    ranked = sorted(
        ((key, value[0]) for key, value in selected.items()
         if key in observed and key not in connected),
        key=lambda item: (LEVELS.index(observed[item[0]][1]["level"]),
                          item[1].get("distance_m", float("inf"))))
    if not ranked:
        return []
    first = ranked[0]
    first_level = observed[first[0]][1]["level"]
    same_level = [item for item in ranked[1:]
                  if observed[item[0]][1]["level"] == first_level]
    second = next((item for item in same_level if item[0][0] != first[0][0]), None)
    if second is None:
        remaining = same_level or [item for item in ranked[1:]
                                   if observed[item[0]][1]["level"] != first_level]
        if remaining:
            next_level = observed[remaining[0][0]][1]["level"]
            second = next((item for item in remaining
                           if observed[item[0]][1]["level"] == next_level
                           and item[0][0] != first[0][0]), remaining[0])
    return [first, second] if second is not None else [first]


async def _nearby_decision(record: _RouteRecord, source: ProviderResult,
                           semaphore: asyncio.Semaphore, query: RouteQuery | None = None,
                           service: "RealRouteService | None" = None) -> dict | None:
    from api.services import route_nearby_crowd, seoul_crowd
    from api.services.route_decision_budget import decision_budget, checkpoint
    from api.services.route_station_population import DEFAULT_COLLECTION_TIMEOUT_S

    if record.run_id is not None:
        return None

    loop = asyncio.get_running_loop()
    started = loop.time()
    progress: dict = {"stage": "preflight", "candidate_count": len(getattr(source, "candidates", ())),
                      "timing_ms": {}, "preflight_timing_ms": {}, "evaluations": []}

    def withheld(reason):
        rows = []
        reasons = {}
        for evaluation in progress.get("evaluations", []):
            row = evaluation.copy()
            row.pop("unmapped_candidate", None)
            rows.append(row)
            code = row.get("reason") or "in_progress"
            reasons[code] = reasons.get(code, 0) + 1
        return {"status": "insufficient", "reason": reason, "recommended_candidate_id": None,
                "crowd_advantage": False, "evaluations": rows, "source": "서울시 실시간 도시데이터",
                "evidence_kind": "partial" if any(row.get("level") for row in rows) else "unavailable",
                "timing_ms": {**progress["preflight_timing_ms"], **progress.get("timing_ms", {}),
                              "total": round((loop.time() - started) * 1000, 1)},
                "diagnostics": {"stage": progress.get("stage"),
                                "candidate_count": progress.get("candidate_count"),
                                "facility_count": progress.get("facility_count", 0),
                                "mapped_count": progress.get("mapped_count", 0),
                                "observed_count": progress.get("observed_count", 0),
                                "area_count": progress.get("area_count", 0),
                                "citydata_error_count": progress.get("citydata_error_count", 0),
                                "evaluated_count": len(rows), "failure_counts": reasons,
                                "walk_targets": progress.get("walk_targets", []),
                                "walk_api_calls": progress.get("walk_api_calls", 0),
                                "transit_api_calls": progress.get("transit_api_calls", 0),
                                "supplement_attempts": progress.get("supplement_attempts", []),
                                "internal_error_code": reason.upper()}}

    festival = record.festival
    if festival is None or festival.region_code != "SEOUL":
        return withheld("unsupported_region")
    kakao = source.provider == "kakao"
    if kakao and record.accepted:
        progress["stage"] = "route_already_accepted"
        return withheld("insufficient_sync_time")
    if kakao and not _PUBLIC_CROWD_PRELOAD_READY:
        progress["stage"] = "live_area_preload"
        return withheld("insufficient_sync_time")
    limit = record.deadline if record.accepted and not kakao else record.sync_deadline
    deadline = min(limit - (0.80 if kakao else 0.45), loop.time() + DEFAULT_COLLECTION_TIMEOUT_S)
    if loop.time() >= deadline:
        progress["stage"] = "route_budget"
        return withheld("insufficient_sync_time")
    try:
        progress["stage"] = "semaphore"
        async with asyncio.timeout_at(deadline), semaphore:
            progress["preflight_timing_ms"]["semaphore"] = round((loop.time() - started) * 1000, 1)
            with decision_budget(deadline):
                enabled = service is not None and query is not None and query.defer_festival_walk
                catalog = None
                if enabled or any(leg.get("mode") == "bus" for item in source.candidates
                                  for leg in item.get("legs", [])):
                    progress["stage"] = "bis_catalog"
                    bis_started = loop.time()
                    try:
                        catalog = await asyncio.to_thread(_bus_catalog_if_available)
                    finally:
                        progress["preflight_timing_ms"]["bis_catalog"] = round((loop.time() - bis_started) * 1000, 1)
                from api.providers.kakao_walk import enrich_access_walks, _walk_leg_result
                from api.services.route_nearby_facility import (
                    festival_walk_failure, identify_facility,
                )
                from api.services.seoul_areas import point_distance_m
                walk_enabled = kakao or os.environ.get("KAKAO_ACCESS_WALK_ENABLED", "").lower() == "true"
                provider = service._kakao() if enabled and walk_enabled else None
                walker = isinstance(provider, KakaoClient)
                # Preserve the Kakao fallback's existing eligibility contract.
                enabled = enabled and (not kakao or walker)
                walk_used = 0
                verified_walks: dict[tuple, dict] = {}

                async def prepare_walks(rows):
                    nonlocal walk_used
                    if not walker or not rows:
                        return
                    def enrich():
                        return enrich_access_walks(
                            rows, query.origin, query.destination, provider._get, service._quota,
                            festival_side=query.festival_side,
                            max_lookups=min(2 - walk_used, len(rows)))
                    walk_used += await asyncio.to_thread(enrich)
                    progress["walk_api_calls"] = walk_used

                async def supplement(selected, observed, fastest):
                    nonlocal walk_used
                    if not enabled:
                        return []
                    origin, destination = query.origin, query.destination
                    other = origin if record.direction == "visit" else destination
                    connected = {
                        (row["facility"]["mode"], row["facility"]["facility_id"])
                        for row in progress["evaluations"] if row.get("level") is not None}
                    targets = _diverse_supplement_targets(selected, observed, connected)
                    attempts = progress.setdefault("supplement_attempts", [])
                    accepted = []
                    accepted_keys = set()
                    for key, target in targets:
                        checkpoint()
                        attempt = {"facility_mode": key[0], "facility_id": key[1],
                                   "reason": None, "transit_candidates": 0,
                                   "facility_match_count": 0, "walk_attempts": 0,
                                   "candidate_diagnostics": []}
                        attempts.append(attempt)
                        if loop.time() + 0.9 >= deadline:
                            attempt["reason"] = "insufficient_sync_time"
                            break
                        if kakao and walk_used >= 2 and not verified_walks:
                            attempt["reason"] = "walk_budget_exceeded"
                            break
                        target_point = target["lat"], target["lng"]
                        targeted = RouteQuery(
                            origin if record.direction == "visit" else target_point,
                            target_point if record.direction == "visit" else destination,
                            query.depart_at, query.festival_side, True)
                        try:
                            progress["transit_api_calls"] = progress.get("transit_api_calls", 0) + 1
                            result = await asyncio.to_thread(
                                service._query_provider, source.provider, targeted, deadline, loop.time)
                        except ProviderError as error:
                            attempt["reason"] = "transit_" + error.kind
                            if error.kind in ("config", "quota", "bad_request"):
                                break
                            continue
                        attempt["transit_candidates"] = len(result.candidates)
                        if not result.candidates:
                            attempt["reason"] = "no_route"
                            continue
                        for provider_candidate in result.candidates:
                            checkpoint()
                            candidate = deepcopy(provider_candidate)
                            candidate_diag = {"candidate_id": candidate.get("candidate_id"),
                                              "reason": None}
                            attempt["candidate_diagnostics"].append(candidate_diag)
                            facility = identify_facility(
                                candidate, record.direction, festival.lat, festival.lng, catalog)
                            if (facility.get("status") != "identified"
                                    or (facility["mode"], facility["facility_id"]) != key):
                                candidate_diag["reason"] = (
                                    facility.get("reason") if facility.get("status") != "identified"
                                    else "target_facility_mismatch")
                                attempt["reason"] = (
                                    "target_facility_unidentified" if facility.get("status") != "identified"
                                    else "target_facility_mismatch")
                                candidate_diag["facility_check"] = attempt["reason"]
                                continue
                            attempt["facility_match_count"] += 1
                            legs = candidate.get("legs")
                            if not isinstance(legs, list) or not legs:
                                attempt["reason"] = "missing_legs"
                                candidate_diag["reason"] = "missing_legs"
                                continue
                            end_leg = legs[-1] if record.direction == "visit" else legs[0]
                            path = end_leg.get("path")
                            if not isinstance(path, list) or len(path) < 2:
                                attempt["reason"] = "missing_path"
                                candidate_diag["reason"] = "missing_path"
                                continue
                            endpoint = path[-1] if record.direction == "visit" else path[0]
                            endpoint_distance = point_distance_m(*endpoint, *target_point)
                            if endpoint_distance > 100:
                                attempt["reason"] = "facility_endpoint_mismatch"
                                candidate_diag["reason"] = "facility_endpoint_mismatch"
                                candidate_diag["distance_m"] = round(endpoint_distance, 1)
                                continue
                            if festival_walk_failure(
                                    candidate, record.direction, festival.lat, festival.lng,
                                    facility, other) is None:
                                candidate_diag["walk_source"] = "provided"
                            else:
                                walk_start, walk_end = (
                                    (tuple(endpoint), (festival.lat, festival.lng))
                                    if record.direction == "visit" else
                                    ((festival.lat, festival.lng), tuple(endpoint)))
                                walk_key = (*walk_start, *walk_end)
                                walk = verified_walks.get(walk_key)
                                reason = None
                                if walk is not None:
                                    candidate_diag["walk_source"] = "verified_request_cache"
                                else:
                                    if not walker:
                                        attempt["reason"] = candidate_diag["reason"] = "walk_unavailable"
                                        break
                                    if walk_used >= 2:
                                        attempt["reason"] = "walk_budget_exceeded"
                                        candidate_diag["reason"] = "walk_budget_exceeded"
                                        break
                                    if loop.time() + 0.35 >= deadline:
                                        attempt["reason"] = "insufficient_sync_time"
                                        candidate_diag["reason"] = "insufficient_sync_time"
                                        break
                                    try:
                                        if not service._quota.try_acquire("kakao_walk"):
                                            attempt["reason"] = "walk_quota"
                                            candidate_diag["reason"] = "walk_quota"
                                            break
                                        walk_used += 1
                                        attempt["walk_attempts"] += 1
                                        progress["walk_api_calls"] = walk_used
                                        body = await asyncio.to_thread(
                                            provider._get, "/v2/routing/walk",
                                            {"start_x": walk_start[1], "start_y": walk_start[0],
                                             "end_x": walk_end[1], "end_y": walk_end[0]})
                                        walk, reason = _walk_leg_result(body, walk_start, walk_end)
                                    except ProviderError as error:
                                        attempt["reason"] = "walk_" + error.kind
                                        candidate_diag["reason"] = attempt["reason"]
                                        if error.kind in ("config", "quota", "bad_request"):
                                            return accepted
                                        break
                                    if walk is not None:
                                        verified_walks[walk_key] = dict(walk)
                                        candidate_diag["walk_source"] = "api"
                                if walk is None:
                                    attempt["reason"] = reason or "walk_unverified"
                                    candidate_diag["reason"] = attempt["reason"]
                                    # Preserve the other lookup for another facility.
                                    break
                                # Every leg comes from a provider; only join proven endpoints.
                                candidate["legs"] = (legs + [walk] if record.direction == "visit"
                                                     else [walk] + legs)
                                candidate["duration_min"] += walk["duration_min"]
                                if type(candidate.get("walk_m")) is int:
                                    candidate["walk_m"] += walk["distance_m"]
                                if type(candidate.get("distance_m")) is int:
                                    candidate["distance_m"] += walk["distance_m"]
                            if (candidate["duration_min"] > fastest + 15
                                    or candidate["duration_min"] > fastest * 1.30):
                                attempt["reason"] = "detour_exceeded"
                                candidate_diag["reason"] = "detour_exceeded"
                                break
                            connection_failure = festival_walk_failure(
                                    candidate, record.direction, festival.lat, festival.lng,
                                    facility, other)
                            if connection_failure is not None:
                                attempt["reason"] = "full_route_unverified"
                                candidate_diag["reason"] = "full_route_unverified"
                                candidate_diag["connection_failure"] = connection_failure
                                break
                            used_ids = {item["candidate_id"] for item in source.candidates + accepted}
                            next_id = 1
                            while "c" + str(next_id) in used_ids:
                                next_id += 1
                            candidate["candidate_id"] = "c" + str(next_id)
                            accepted.append(candidate)
                            accepted_keys.add(key)
                            attempt["reason"] = "connected"
                            candidate_diag["reason"] = "connected"
                            break
                        all_keys = connected | accepted_keys
                        if (len(all_keys) >= 2 and
                                len({observed[k][0].code for k in all_keys}) >= 2):
                            break
                    return accepted

                decision = await route_nearby_crowd.compare_facility_first(
                    source.candidates, record.direction, festival.lat, festival.lng, catalog,
                    offload_mapping=True,
                    departure_at=getattr(record, "depart_at", None),
                    other_endpoint=(query.origin if record.direction == "visit" else query.destination)
                    if query is not None else None,
                    diagnostics=progress,
                    walk_enricher=prepare_walks if walker else None,
                    extra_routes=supplement if enabled else None,
                )
                decision["timing_ms"] = {**progress["preflight_timing_ms"],
                                         **decision.get("timing_ms", {})}
                route_checks = [row["connection_failure"] for row in decision.get("evaluations", [])
                                if row.get("connection_failure")]
                supplement_checks = [
                    {key: row[key] for key in ("reason", "facility_check", "distance_m", "connection_failure")
                     if key in row}
                    for attempt in progress.get("supplement_attempts", [])
                    for row in attempt.get("candidate_diagnostics", [])
                    if row.get("facility_check") or row.get("connection_failure") or "distance_m" in row
                ]
                if route_checks or supplement_checks:
                    _logger.info("nearby_connection_checks route=%s supplement=%s", route_checks, supplement_checks)
                checkpoint()
                return decision
    except TimeoutError:
        return withheld("insufficient_sync_time" if progress.get("stage") == "supplement"
                        else "nearby_timeout")
    except Exception:
        return withheld("nearby_lookup_failed")


def _stored_route_token(secret: bytes, route_id: str) -> str:
    token = hmac.digest(secret, f"route-token:{route_id}".encode(), "sha256")
    return "rrt_" + b32encode(token).decode()[:24]


class RealRouteService:
    def __init__(
        self,
        *,
        tmap: Callable[[], _TransitProvider] = TmapClient,
        kakao: Callable[[], _KakaoProvider] = KakaoClient,
        quota: _Quota | None = None,
        now: Callable[[], datetime] | None = None,
        store: RouteStore | None = None,
        controls: ControlReader | None = None,
        r2_gate: R2DistributedGate | None = None,
    ) -> None:
        self._tmap = tmap
        self._kakao = kakao
        self._clock = now if now is not None else lambda: datetime.now(KST)
        self._quota = quota if quota is not None else QuotaGuard(now=self._now)
        secret = os.environ.get("ROUTE_KEY_SECRET")
        if store is not None and not secret:
            raise ApiError(503, "ROUTE_STORE_UNAVAILABLE", "귀가 저장소 설정을 확인해 주세요.", True)
        self._secret = secret.encode() if secret else _STARTUP_SECRET
        self._store = store
        self._controls = controls
        self._r2_gate = r2_gate if r2_gate is not None else R2DistributedGate()
        self._records: dict[str, _RouteRecord] = {}
        self._request_keys: dict[str, _RouteRecord] = {}
        self._cache: dict[str, _CachedRoute] = {}
        self._db_match_results: dict[str, _CachedRoute] = {}
        self._secondary_selections: dict[str, _SecondarySelection] = {}
        self._expired_db_secondary_ids: set[str] = set()
        self._flights: dict[str, asyncio.Task[_PrimaryResult]] = {}
        self._crowd_tasks: dict[str, asyncio.Task[None]] = {}
        self._crowd_semaphore = asyncio.Semaphore(4)

    async def create_route(
        self, direction: RouteDirection, request: RouteRequest, body: dict[str, object],
        *, run_id: str | None = None,
    ) -> tuple[int, dict[str, object]]:
        if run_id is None:
            self._validate_mode(request)
        request_key = self._private_hash("request-id", f"{direction}:{request.request_id}")
        body_hash = self._private_hash("request-body", json.dumps(body, sort_keys=True))
        if self._store is not None:
            return await self._create_db_route(direction, request, request_key, body_hash, run_id=run_id)

        control = await asyncio.to_thread(self._control_snapshot, request.festival_id)
        record = self._request_keys.get(request_key)
        if record is None:
            if run_id is not None:
                self._validate_mode(request)
            if not await self._claim_request_key(request_key, body_hash):
                raise ApiError(409, "ROUTE_REQUEST_IN_PROGRESS",
                               "같은 요청 ID가 다른 작업자에서 이미 처리되고 있어요.")
            record = self._register(direction, request, request_key, body_hash, control, run_id=run_id)
        elif record.run_id != run_id:
            raise ApiError(403, "FORBIDDEN", "이 경로 요청에 접근할 수 없어요.")
        elif not hmac.compare_digest(record.body_hash, body_hash):
            raise ApiError(409, "IDEMPOTENCY_CONFLICT", "이미 다른 본문에 사용한 요청 ID입니다.")
        elif run_id is None and record.control.version != control.version:
            return 200, self._control_changed(record.route_id, request.festival_id, control)
        return await self._submit_registered(record, request)

    async def _claim_request_key(self, request_key: str, body_hash: str) -> bool:
        """A bounded cross-worker guard for memory-backed requests."""
        try:
            from shared.redis import get_redis
            redis = get_redis()
            if redis is None:
                return True
            claimed = await redis.set(f"noldaga:route:request:{request_key}", body_hash,
                                      ex=600, nx=True)
            return bool(claimed)
        except Exception:
            # Redis loss must not silently permit duplicate paid provider calls.
            if os.environ.get("REDIS_URL"):
                raise ApiError(503, "ROUTE_DEDUP_UNAVAILABLE", "경로 중복 호출 방지 상태를 확인할 수 없어요.", True)
            return True

    @staticmethod
    def _validate_mode(request: RouteRequest) -> None:
        if os.environ.get("ROUTE_PROVIDER") == "kakao_car" and request.travel_mode not in {"car", "taxi"}:
            raise ApiError(400, "ROUTE_INVALID", "현재는 카카오 자동차 테스트 모드입니다. 이동 수단을 자동차로 선택해 주세요.")

    async def _submit_registered(
        self, record: _RouteRecord, request: RouteRequest,
    ) -> tuple[int, dict[str, object]]:
        secondary = None
        task = record.task
        if task is not None and not record.accepted:
            remaining = max(0, record.sync_deadline - asyncio.get_running_loop().time())
            done, _ = await asyncio.wait((task,), timeout=remaining)
            if not done and record.kakao_sync:
                remaining = max(0, record.sync_deadline - asyncio.get_running_loop().time())
                done, _ = await asyncio.wait((task,), timeout=remaining)
            if done:
                secondary = task.result()
            else:
                record.accepted = True

        if record.run_id is not None and not record.kakao_sync:
            record.accepted = True

        if record.accepted:
            token = record.access_token if record.run_id is None else None
            return 202, self._accepted_payload(record.direction, record.route_id, token)
        result = secondary or self._record_result(record)
        if result is not None:
            control = await asyncio.to_thread(self._control_snapshot, request.festival_id)
            if record.control.version != control.version:
                return 200, self._control_changed(record.route_id, request.festival_id, control)
            payload = self._ready_payload(record, request, result)
            if isinstance(result, ProviderResult) and result.provider == "kakao":
                record.crowd_v2 = None
                record.nearby_crowd_decision = None
            return 200, payload
        failure = record.failure
        if failure is not None and failure.http_status != 200:
            raise ApiError(
                failure.http_status,
                failure.code,
                failure.message,
                failure.retryable,
                retry_after=1 if failure.code == ROUTE_OVERLOADED_CODE else None,
            )
        return 200, self._status_payload(record)

    async def get_route_response(
        self, direction: RouteDirection, route_id: str, access_token: str | None,
    ) -> dict[str, object]:
        if self._store is not None:
            return await asyncio.to_thread(self.get_route, direction, route_id, access_token)
        record = self._authorized_record(direction, route_id, access_token)
        control = await asyncio.to_thread(self._control_snapshot, record.festival_id)
        return self._memory_status(record, control)

    def return_selection_token(self, route_id: str) -> str:
        if self._store is not None:
            return self._db_token(route_id)
        return self._records[route_id].access_token

    def assistant_return_id(self, request_id: str, run_id: str) -> str | None:
        request_key = self._private_hash("request-id", f"return:{request_id}")
        if self._store is not None:
            return self._store.assistant_return_id(request_key, run_id)
        record = self._request_keys.get(request_key)
        return record.route_id if record is not None and record.run_id == run_id else None

    def live_candidates_for_selection(self, route_id: str) -> list[dict[str, object]] | None:
        cached = self._db_match_results.get(route_id)
        result = self._live_result(cached) if cached is not None else None
        return result.candidates if result is not None else None

    def departure_at_for_selection(self, route_id: str) -> datetime | None:
        record = self._records.get(route_id)
        return record.depart_at if record is not None else None

    def _incident_entry(self, route_id: str):
        record = self._records.get(route_id)
        entry = (self._secondary_selections.get(route_id) or self._db_match_results.get(route_id)
                 or (record.cached if record else None))
        return entry if entry and self._now() < entry.valid_until else None

    async def prepare_return_incidents(self, body, store):
        """Called only for a ready POST or authorized poll, before geometry is discarded."""
        from api.services.route_traffic_context import prepare_incidents

        entry = self._incident_entry(body["route_request_id"])
        if entry is None:
            return
        async with entry.incident_lock:
            if entry.incidents is None:
                entry.incidents = await prepare_incidents(body["route_candidates"], store, now=self._now())

    def selected_return_incidents(self, route_id, candidate_id):
        from api.services.route_traffic_context import selected_incidents

        entry = self._incident_entry(route_id)
        reference = (entry.incidents or {}).get(candidate_id) if entry else None
        return selected_incidents(reference, now=self._now())

    def has_secondary_selection(self, route_id: str) -> bool:
        entry = self._secondary_selections.get(route_id)
        return entry is not None and self._now() < entry.valid_until

    @staticmethod
    def _check_secondary_token(access_token: str | None, expected_token: str) -> None:
        if not access_token:
            raise ApiError(401, "UNAUTHORIZED", "경로 조회 토큰을 보내 주세요.")
        if not secrets.compare_digest(access_token.encode(), expected_token.encode()):
            raise ApiError(403, "FORBIDDEN", "이 경로를 조회할 수 없는 토큰입니다.")

    def _expired_secondary_token(self, route_id: str) -> str | None:
        record = self._records.get(route_id)
        if record is not None and record.secondary_selection_expired:
            return record.access_token
        if route_id in self._expired_db_secondary_ids:
            return self._db_token(route_id)
        return None

    def _drop_secondary_selection(self, route_id: str, entry: _SecondarySelection, *, expired: bool = False) -> None:
        if self._secondary_selections.get(route_id) is not entry:
            return
        del self._secondary_selections[route_id]
        if expired:
            record = self._records.get(route_id)
            if record is not None:
                record.secondary_selection_expired = True
            elif self._store is not None:
                # The DB already has a token hash. Keep only the ID locally so a
                # selected lookup can report expiry without retaining provider data.
                self._expired_db_secondary_ids.add(route_id)
                asyncio.get_running_loop().call_later(
                    TOKEN_TTL.total_seconds(), self._expired_db_secondary_ids.discard, route_id,
                )
        for task in (entry.expiry_task, entry.identification_task, entry.station_task):
            if task is not None and task is not asyncio.current_task() and not task.done():
                task.cancel()
        entry.expiry_task = entry.identification_task = entry.station_task = None

    async def _expire_secondary_selection(self, route_id: str, entry: _SecondarySelection, deadline: float) -> None:
        try:
            await asyncio.sleep(max(0, deadline - asyncio.get_running_loop().time()))
        except asyncio.CancelledError:
            self._drop_secondary_selection(route_id, entry)
            raise
        self._drop_secondary_selection(route_id, entry, expired=True)

    async def secondary_selection(self, route_id: str, access_token: str | None, candidate_id: str, *, reference_only: bool = False) -> tuple[dict[str, object], dict[str, list[dict[str, object]]], dict[str, list[dict[str, object]]]] | None:
        entry = self._secondary_selections.get(route_id)
        expired_message = "선택 후보 정보가 만료됐어요. 경로를 다시 찾아 주세요."
        if entry is None:
            expected = self._expired_secondary_token(route_id)
            if expected is None:
                return None
            self._check_secondary_token(access_token, expected)
            raise ApiError(410, "ROUTE_RESULT_EXPIRED", expired_message)
        self._check_secondary_token(access_token, entry.token)
        if self._now() >= entry.valid_until:
            self._drop_secondary_selection(route_id, entry, expired=True)
            raise ApiError(410, "ROUTE_RESULT_EXPIRED", expired_message)
        if entry.control_version != self._control_snapshot(entry.festival_id).version:
            raise ApiError(409, CONTROL_CHANGED_CODE, CONTROL_CHANGED_MESSAGE)
        selected = next((c for c in entry.candidates if c.get("candidate_id") == candidate_id), None)
        if selected is None:
            raise ApiError(404, "ROUTE_CANDIDATE_NOT_FOUND", "선택한 경로 후보를 찾을 수 없어요.")
        legs = selected.get("legs") or []
        buses = [i for i, leg in enumerate(legs) if leg.get("mode") == "bus"]
        tasks = []
        if not reference_only:
            if buses and entry.identification_task is not None:
                tasks.append(entry.identification_task)
            if any(leg.get("mode") == "subway" for leg in legs) and entry.station_task is not None:
                tasks.append(entry.station_task)
        if tasks:
            # Keep the shared tasks alive for other selections, even on timeout.
            await asyncio.wait(tasks, timeout=8)
        if self._secondary_selections.get(route_id) is not entry or self._now() >= entry.valid_until:
            self._drop_secondary_selection(route_id, entry, expired=True)
            raise ApiError(410, "ROUTE_RESULT_EXPIRED", expired_message)
        identities = entry.bus_legs
        if buses and not reference_only and candidate_id not in identities:
            identities = {candidate_id: [{"leg_index": i, "status": "unobserved",
                                         "reason": "bis_identification_pending"} for i in buses]}
        body: dict[str, object] = {
            "route_request_id": route_id, "route_status": "ready", "direction": "return",
            "provider": "kakao", "provider_tier": "secondary", "is_mock": False,
            "route_candidates": entry.candidates, "festival_id": entry.festival_id,
        }
        from api.services.route_crowding import attach_v2_response
        body["crowd_status"] = entry.crowd_status
        if entry.crowd_summary is None:
            body["score_version"] = "crowd-v2"
            return body, identities, entry.subway_legs
        return attach_v2_response(body, entry.crowd_summary), identities, entry.subway_legs

    def _remember_secondary(self, record: _RouteRecord, result: ProviderResult) -> None:
        # 공급자 원문·사용자 입력은 저장하지 않는다. 버스 선형은 비동기 식별 작업에서만 잠깐 사용한다.
        summaries: list[dict[str, object]] = []
        bus_inputs: dict[str, list[tuple[int, dict[str, object]]]] = {}
        subway_inputs: dict[str, list[tuple[int, dict[str, object]]]] = {}
        for candidate in result.candidates:
            fields = ("candidate_id", "summary", "duration_min", "distance_m", "walk_m",
                      "walk_m_scope", "transfers", "fare_krw", "service_running")
            summary = {key: candidate[key] for key in fields if key in candidate}
            legs = candidate.get("legs") if isinstance(candidate.get("legs"), list) else []
            summary["legs"] = [{key: leg[key] for key in ("mode", "line", "duration_min", "distance_m") if key in leg}
                               for leg in legs if isinstance(leg, dict)]
            for compact, original in zip(summary["legs"], (x for x in legs if isinstance(x, dict))):
                if compact.get("mode") != "subway":
                    continue
                stops = original.get("stops")
                if isinstance(stops, list):
                    compact["stops"] = [{"name": stop.get("name")} for stop in stops if isinstance(stop, dict)]
                for key in ("onboard_direction", "boarding_at", "boarding_window_start",
                            "boarding_window_end", "service_day_kind", "holiday_status"):
                    if key in original:
                        compact[key] = original[key]
            summaries.append(summary)
            bus_inputs[str(candidate["candidate_id"])] = [
                (index, {key: leg[key] for key in ("mode", "line", "stops", "path") if key in leg})
                for index, leg in enumerate(legs) if isinstance(leg, dict) and leg.get("mode") == "bus"
            ]
            subway_inputs[str(candidate["candidate_id"])] = [
                (index, {key: leg[key] for key in ("line", "stops") if key in leg})
                for index, leg in enumerate(legs) if isinstance(leg, dict) and leg.get("mode") == "subway"
            ]
        entry = _SecondarySelection(
            record.access_token, self._now() + timedelta(seconds=_CACHE_TTL_S),
            record.control.version, record.festival_id, summaries, {},
            crowd_summary=None if result.provider == "kakao" else record.crowd_v2,
            crowd_status="expired" if result.provider == "kakao" else record.crowd_status,
        )
        route_id = record.route_id
        previous = self._secondary_selections.get(route_id)
        if previous is not None:
            self._drop_secondary_selection(route_id, previous)
        self._secondary_selections[route_id] = entry
        loop = asyncio.get_running_loop()
        entry.expiry_task = loop.create_task(self._expire_secondary_selection(route_id, entry, loop.time() + _CACHE_TTL_S))
        if any(bus_inputs.values()):
            entry.identification_task = asyncio.create_task(self._resolve_secondary_bus(entry, bus_inputs))
        if any(subway_inputs.values()):
            entry.station_task = asyncio.create_task(self._resolve_secondary_stations(entry, subway_inputs))
        # 만료 타이머와 별도로 동시 보관 수를 제한한다.
        if len(self._secondary_selections) > 256:
            oldest_id = next(iter(self._secondary_selections))
            oldest = self._secondary_selections[oldest_id]
            self._drop_secondary_selection(oldest_id, oldest, expired=self._now() >= oldest.valid_until)

    async def _resolve_secondary_bus(
        self, entry: _SecondarySelection, bus_inputs: dict[str, list[tuple[int, dict[str, object]]]],
    ) -> None:
        from api.services.bus_route_identity import identify_bus_leg
        from api.services.access_connection_points import verified_bus_points

        def resolve():
            folder = _bus_catalog_folder() if any(bus_inputs.values()) else None
            catalog = _bus_catalog_if_available(folder) if folder else None
            verified: dict[str, list[dict[str, object]]] = {}
            for candidate_id, legs in bus_inputs.items():
                resolved = []
                for index, leg in legs:
                    identity = identify_bus_leg(leg, catalog) if catalog is not None else {
                        "status": "unobserved", "reason": "bis_catalog_unavailable"}
                    stop_ids = identity.get("stop_ids", [])
                    connection = (verified_bus_points(leg, identity, Path(folder), catalog)
                                  if catalog is not None and folder and identity["status"] == "identified"
                                  else {"status": "unconfirmed", "reason": "bis_identity_unverified", "points": []})
                    resolved.append({"leg_index": index, "status": identity["status"],
                                     "reason": identity.get("reason"), "route_id": identity.get("route_id"),
                                     "board_stop_id": identity.get("board_stop_id"),
                                     "next_stop_id": stop_ids[1] if len(stop_ids) > 1 else None,
                                     "alight_stop_id": identity.get("alight_stop_id"),
                                     "basis": identity.get("basis"),
                                     "connection_status": connection["status"],
                                     "connection_reason": connection["reason"],
                                     "connection_points": connection["points"]})
                verified[candidate_id] = resolved
            return verified

        try:
            entry.bus_legs = await asyncio.to_thread(resolve)
        except Exception:
            entry.bus_legs = {
                candidate_id: [{"leg_index": index, "status": "unobserved",
                                "reason": "bis_identification_failed"} for index, _ in legs]
                for candidate_id, legs in bus_inputs.items()
            }
        finally:
            # Cancellation also drops fields from a leg the worker has already taken.
            for legs in bus_inputs.values():
                for _, leg in legs:
                    leg.clear()
            bus_inputs.clear()

    async def _resolve_secondary_stations(self, entry: _SecondarySelection, subway_inputs: dict) -> None:
        from api.services.access_connection_points import default_data_folder, subway_entrance_points

        def resolve():
            subway_verified: dict[str, list[dict[str, object]]] = {}
            exit_folder = default_data_folder()
            for candidate_id, legs in subway_inputs.items():
                resolved = []
                for index, leg in legs:
                    stops = leg.get("stops")
                    for role, stop in (("board", stops[0]), ("alight", stops[-1])) if isinstance(stops, list) and len(stops) >= 2 else ():
                        connection = subway_entrance_points(stop, leg.get("line"), exit_folder)
                        resolved.append({"mode": "subway", "leg_index": index, "role": role,
                                         **connection})
                subway_verified[candidate_id] = resolved
            return subway_verified

        try:
            entry.subway_legs = await asyncio.to_thread(resolve)
        except Exception:
            entry.subway_legs = {}
        finally:
            for legs in subway_inputs.values():
                for _, leg in legs:
                    leg.clear()
            subway_inputs.clear()

    def get_route(
        self, direction: RouteDirection, route_id: str, access_token: str | None
    ) -> dict[str, object]:
        if self._store is not None:
            if not access_token:
                raise ApiError(401, "UNAUTHORIZED", "경로 조회 토큰을 보내 주세요.")
            return self._db_status(direction, route_id, access_token)[1]
        record = self._authorized_record(direction, route_id, access_token)
        return self._memory_status(record, self._control_snapshot(record.festival_id))

    def _memory_status(self, record: _RouteRecord, control: ControlSnapshot) -> dict[str, object]:
        if record.control.version != control.version:
            return self._control_changed(record.route_id, record.festival_id, control)
        return self._status_payload(record)

    def _authorized_record(
        self, direction: RouteDirection, route_id: str, access_token: str | None,
    ) -> _RouteRecord:
        if not access_token:
            raise ApiError(401, "UNAUTHORIZED", "경로 조회 토큰을 보내 주세요.")
        record = self._records.get(route_id)
        if record is None or record.direction != direction:
            raise ApiError(404, "ROUTE_REQUEST_NOT_FOUND", "경로 요청을 찾을 수 없어요.")
        if not secrets.compare_digest(access_token.encode(), record.access_token.encode()):
            raise ApiError(403, "FORBIDDEN", "이 경로를 조회할 수 없는 토큰입니다.")
        return record

    def _control_snapshot(self, festival_id: str) -> ControlSnapshot:
        return (self._controls or control_reader()).snapshot(festival_id)

    def _control_changed(
        self, route_id: str, festival_id: str, control: ControlSnapshot,
    ) -> dict[str, object]:
        payload = self._state_payload(route_id, "unavailable", self._now(), _CONTROL_CHANGED)
        payload["notices"] = control.apply_to([CONTROL_CHANGED_MESSAGE], festival_id)
        return payload

    def _now(self) -> datetime:
        return as_kst(self._clock())

    def _register(
        self, direction: RouteDirection, request: RouteRequest, request_key: str, body_hash: str,
        control: ControlSnapshot, *, run_id: str | None = None,
    ) -> _RouteRecord:
        route_id = _new_id("rr_")
        while route_id in self._records:
            route_id = _new_id("rr_")
        record = self._new_record(direction, request, request_key, body_hash, route_id, _random_id("rrt_", 24))
        record.control = control
        record.run_id = run_id
        self._records[route_id] = record
        self._request_keys[record.request_key] = record
        record.task = asyncio.create_task(self._process(record))
        return record

    def _new_record(
        self, direction: RouteDirection, request: RouteRequest, request_key: str, body_hash: str,
        route_id: str, token: str,
    ) -> _RouteRecord:
        started = asyncio.get_running_loop().time()
        now = self._now()
        return _RouteRecord(
            route_id=route_id,
            access_token=token,
            direction=direction,
            request=request,
            request_key=request_key,
            festival_id=request.festival_id,
            body_hash=body_hash,
            depart_at=now,
            updated_at=now,
            sync_deadline=started + _SYNC_WAIT_S,
            deadline=started + _REQUEST_LIMIT_S,
        )

    async def _create_db_route(
        self, direction: RouteDirection, request: RouteRequest, request_key: str, body_hash: str,
        *, run_id: str | None = None,
    ) -> tuple[int, dict[str, object]]:
        assert self._store is not None
        with route_metrics.timed("db_lookup"):
            if run_id is None:
                existing = await asyncio.to_thread(self._store.request_for_retry, request_key, body_hash)
            else:
                existing = await asyncio.to_thread(self._store.request_for_retry, request_key, body_hash, run_id=run_id)
        if existing is not None:
            if run_id is not None:
                return 202, self._accepted_payload(direction, existing)
            return await asyncio.to_thread(self._replay, direction, existing)

        if run_id is not None:
            self._validate_mode(request)
        festival = await find_festival(request.festival_id)
        self._validate_festival(request, festival)
        assert festival is not None
        route_id = _new_id("rr_")
        record = self._new_record(direction, request, request_key, body_hash, route_id, self._db_token(route_id))
        record.festival = festival
        record.control = await asyncio.to_thread(self._control_snapshot, request.festival_id)
        record.run_id = run_id
        origin_type, origin_hash = self._place_fields(request.origin)
        destination_type, destination_hash = self._place_fields(request.destination)
        created = await asyncio.to_thread(self._store.register, {
            "route_id": route_id, "request_id": request_key, "run_id": run_id, "body_hash": body_hash,
            "token_hash": token_hash(record.access_token), "direction": direction,
            "festival_id": festival.festival_id, "festival_lat": festival.lat, "festival_lng": festival.lng,
            "origin_type": origin_type, "origin_hash": origin_hash,
            "destination_type": destination_type, "destination_hash": destination_hash,
            "travel_mode": request.travel_mode, "route_preference": request.route_preference,
            "constraints": request.user_constraints.model_dump_json(),
            "route_key": "pending:" + self._private_hash("pending-route", route_id),
            "now": record.depart_at,
        })
        if not created:
            if run_id is None:
                existing = await asyncio.to_thread(self._store.request_for_retry, request_key, body_hash)
            else:
                existing = await asyncio.to_thread(self._store.request_for_retry, request_key, body_hash, run_id=run_id)
            assert existing is not None
            if run_id is not None:
                return 202, self._accepted_payload(direction, existing)
            return await asyncio.to_thread(self._replay, direction, existing)
        record.task = asyncio.create_task(self._process(record))
        return await self._submit_registered(record, request)

    def _private_hash(self, purpose: str, value: str) -> str:
        return hmac.digest(self._secret, f"{purpose}:{value}".encode(), "sha256").hex()

    def _db_token(self, route_id: str) -> str:
        return _stored_route_token(self._secret, route_id)

    def _place_fields(self, endpoint: Endpoint) -> tuple[str, str | None]:
        if isinstance(endpoint, FestivalEndpoint):
            return "festival", None
        value = (
            f"query:{' '.join(endpoint.query.casefold().split())}"
            if endpoint.query is not None else f"point:{endpoint.lat:.6f},{endpoint.lng:.6f}"
        )
        return "user", self._private_hash("place", value)

    async def _process(self, record: _RouteRecord) -> ProviderResult | None:
        observation = route_metrics.current_observation() if record.direction == "return" else None
        if observation is None:
            return await self._process_route(record)
        observation.emit("start", at=observation.started + observation.elapsed_ms() / 1000)
        try:
            return await self._process_route(record)
        finally:
            cached = record.cached is not None and record.cached.result is not None
            elapsed = observation.elapsed_ms()
            observation.emit(
                "finish", at=observation.started + elapsed / 1000, ms=elapsed,
                valid=cached, status="ready" if cached else record.failure.status if record.failure else None,
                key=record.route_key if (record.route_key or "").startswith("v2:") else None,
            )

    async def _process_route(self, record: _RouteRecord) -> ProviderResult | None:
        try:
            async with asyncio.timeout_at(record.deadline):
                if self._store is not None:
                    with route_metrics.timed("internal"):
                        await asyncio.to_thread(self._store.start, record.route_id, self._now())
                if record.direction == "return":
                    with route_metrics.timed("internal_route"):
                        async with self._r2_gate.guard_return_route(request_deadline=record.deadline):
                            query = await self._resolve_query(record)
                            result = await self._find_route(record, query)
                else:
                    query = await self._resolve_query(record)
                    result = await self._find_route(record, query)
        except R2QueueTimeoutError:
            result = _QUEUE_TIMEOUT
        except TimeoutError:
            result = _TIMEOUT
        except DBPoolTimeout:
            result = _DB_BUSY
        except ApiError as error:
            if error.code == ROUTE_OVERLOADED_CODE:
                result = _ROUTE_OVERLOADED
            else:
                result = _Failure(error.code, error.message, error.retryable, http_status=error.status)
        except ProviderError as error:
            result = _PROVIDER_FAILURES.get(error.kind, _UPSTREAM_ERROR)
        except Exception:
            result = _UPSTREAM_ERROR

        source = result.result if isinstance(result, _CachedRoute) else result if isinstance(result, ProviderResult) else None
        if isinstance(result, _CachedRoute) and source is not None and query.defer_festival_walk:
            # Crowd enrichment is scoped to one request, never to the shared TMAP cache.
            source = replace(source, candidates=deepcopy(source.candidates))
            result = _CachedRoute(result.key, result.valid_until, source, original_result=result.result)
            asyncio.get_running_loop().call_later(
                max(0, (result.valid_until - self._now()).total_seconds()), self._expire_cache, result)
        if source is not None:
            record.nearby_crowd_decision = await _nearby_decision(
                record, source, self._crowd_semaphore, query, self)
            if record.nearby_crowd_decision is not None:
                decided_at = datetime.now(KST)
                record.nearby_crowd_decision = {
                    **record.nearby_crowd_decision,
                    "decided_at": decided_at.isoformat(),
                    "valid_until": (decided_at + timedelta(seconds=_CACHE_TTL_S)).isoformat(),
                }

        if record.direction == "return" and source is not None:
            # Facility-first CityData is the sole crowd decision. Legacy v2
            # fallback and follow-up collection are disabled.
            record.crowd_status = "not_applicable"

        if self._store is not None:
            if (record.direction == "return" or record.nearby_crowd_decision is not None) and (
                    isinstance(result, _CachedRoute) and self._live_result(result) is not None):
                if record.nearby_crowd_decision is not None:
                    result.nearby_by_id[record.route_id] = record.nearby_crowd_decision
                result.db_route_ids.add(record.route_id)
                self._db_match_results[record.route_id] = result
            try:
                with route_metrics.timed("internal"):
                    await asyncio.to_thread(self._persist_result, record, result)
            except DBPoolTimeout:
                result = _DB_BUSY
            except ApiError:
                result = _DB_UNAVAILABLE

        # 카카오 본문은 대기 중인 접수 응답에만 넘긴다.
        record.accepted |= (asyncio.get_running_loop().time() >= record.sync_deadline and
                            not (isinstance(result, ProviderResult) and result.provider == "kakao"))
        if record.accepted and isinstance(result, ProviderResult) and result.provider == "kakao":
            record.crowd_v2 = None
            record.nearby_crowd_decision = None
        record.updated_at = self._now()
        record.task = None
        # 메모리 모드에서는 A05의 유효한 TMAP 응답을 만드는 동안만 원문을 보관한다.
        if isinstance(result, _CachedRoute):
            record.cached = result
            if self._store is None and result.result is not None:
                result.request_keys.add(record.request_key)
            else:
                record.request = None
            return None
        record.request = None
        if isinstance(result, ProviderResult):
            record.failure = _SECONDARY_ONLY
            if not record.accepted:
                if record.direction == "return" and result.provider == "kakao":
                    self._remember_secondary(record, result)
                return result
        else:
            record.failure = result
            if self._store is None and result.http_status != 200 and not record.accepted and record.run_id is None:
                del self._records[record.route_id]
                del self._request_keys[record.request_key]
        return None

    async def _run_crowd_followup(self, record: _RouteRecord, source: ProviderResult) -> None:
        try:
            async with self._crowd_semaphore:
                record.crowd_v2 = await self._collect_crowd_v2(record, source)
                record.crowd_status = "ready"
        except asyncio.CancelledError:
            record.crowd_status = "expired"
            raise
        except Exception:
            from api.services import route_crowding
            from api.services.route_crowding_v2 import evaluate_crowd_v2
            record.crowd_v2 = await asyncio.to_thread(
                route_crowding.v2_response_summary,
                {
                    **evaluate_crowd_v2(source.candidates, [], []),
                    "reason": "population_collection_failed",
                },
            )
            record.crowd_status = "failed"
        finally:
            self._crowd_tasks.pop(record.route_id, None)
            entry = self._secondary_selections.get(record.route_id)
            if entry is not None and self._now() < entry.valid_until:
                entry.crowd_summary = record.crowd_v2
                entry.crowd_status = record.crowd_status
            if source.provider != "kakao":
                await self._store_crowd_redis(record.route_id, record.crowd_status, record.crowd_v2,
                                              token=record.access_token, provider=source.provider)

    async def _register_crowd_redis(self, record: _RouteRecord, source: ProviderResult) -> None:
        try:
            from shared.redis import get_redis
            redis = get_redis()
            if redis is None:
                return
            if source.provider == "kakao":
                return
            data = {"crowd_status": "pending", "crowd_v2": None, "provider": source.provider,
                    "token_hash": hashlib.sha256(record.access_token.encode()).hexdigest(),
                    "festival_id": record.festival_id, "control_version": record.control.version}
            await redis.set(f"noldaga:route:crowd:{record.route_id}",
                            json.dumps(data, ensure_ascii=False), ex=_CACHE_TTL_S, nx=True)
        except Exception:
            pass

    async def _load_crowd_redis(self, route_id: str) -> dict[str, object] | None:
        try:
            from shared.redis import get_redis
            redis = get_redis()
            if redis is not None:
                raw = await redis.get(f"noldaga:route:crowd:{route_id}")
                if raw:
                    data = json.loads(raw)
                    if isinstance(data, dict):
                        return data
        except Exception:
            pass
        return None

    async def _store_crowd_redis(self, route_id: str, crowd_status: str, crowd_v2: dict[str, object] | None,
                                 *, token: str | None = None, provider: str) -> None:
        if provider == "kakao":
            return
        try:
            from shared.redis import get_redis
            redis = get_redis()
            if redis is not None:
                key = f"noldaga:route:crowd:{route_id}"
                if token is None:
                    return
                script = """local raw=redis.call('GET',KEYS[1]); if not raw then return 0 end
local state=cjson.decode(raw); if state.crowd_status~='pending' or state.token_hash~=ARGV[1] then return 0 end
state.crowd_status=ARGV[2]; state.crowd_v2=cjson.decode(ARGV[3]);
redis.call('SET',KEYS[1],cjson.encode(state),'KEEPTTL'); return 1"""
                await redis.eval(script, 1, key, hashlib.sha256(token.encode()).hexdigest(),
                                 crowd_status, json.dumps(crowd_v2, ensure_ascii=False, default=str))
        except Exception:
            pass

    async def crowd_followup_response(self, route_id: str, access_token: str | None) -> dict[str, object]:
        if not access_token:
            raise ApiError(401, "UNAUTHORIZED", "경로 조회 토큰을 보내 주세요.")
        entry = self._secondary_selections.get(route_id)
        if entry is not None:
            if not secrets.compare_digest(access_token.encode(), entry.token.encode()):
                raise ApiError(403, "FORBIDDEN", "이 경로를 조회할 수 없는 토큰입니다.")
            if self._now() >= entry.valid_until:
                raise ApiError(410, "ROUTE_RESULT_EXPIRED", "혼잡 조회가 만료됐어요.")
            if entry.control_version != self._control_snapshot(entry.festival_id).version:
                raise ApiError(409, CONTROL_CHANGED_CODE, CONTROL_CHANGED_MESSAGE)
            record = self._records.get(route_id)
            status = entry.crowd_status if entry.crowd_status == "expired" and entry.crowd_summary is None else (
                record.crowd_status if record else entry.crowd_status)
            summary = entry.crowd_summary
        else:
            expected = self._expired_secondary_token(route_id)
            if expected is not None:
                self._check_secondary_token(access_token, expected)
                raise ApiError(410, "ROUTE_RESULT_EXPIRED", "혼잡 조회가 만료됐어요.")
            data = await self._load_crowd_redis(route_id)
            if data is None:
                raise ApiError(410, "ROUTE_RESULT_EXPIRED", "혼잡 조회가 만료됐어요.")
            if data.get("provider") == "kakao" or data.get("provider") is None:
                raise ApiError(410, "ROUTE_RESULT_EXPIRED", "혼잡 조회가 만료됐어요.")
            if not secrets.compare_digest(hashlib.sha256(access_token.encode()).hexdigest(),
                                          str(data.get("token_hash", ""))):
                raise ApiError(403, "FORBIDDEN", "이 경로를 조회할 수 없는 토큰입니다.")
            if data.get("control_version") != self._control_snapshot(str(data.get("festival_id"))).version:
                raise ApiError(409, CONTROL_CHANGED_CODE, CONTROL_CHANGED_MESSAGE)
            status, summary = data.get("crowd_status"), data.get("crowd_v2")
        public = {"route_request_id": route_id, "route_status": "ready", "crowd_status": status}
        if status in {"ready", "failed"} and isinstance(summary, dict):
            public.update(summary)
        return public

    async def _collect_crowd_v2(
        self, record: _RouteRecord, source: ProviderResult, *,
        inline_summary: bool = False, collection_budget: float | None = None,
    ) -> dict[str, object]:
        from api.services import route_crowding
        from api.services.route_crowding_v2 import evaluate_crowd_v2
        from api.services.route_station_population import DEFAULT_COLLECTION_TIMEOUT_S

        loop = asyncio.get_running_loop()
        began = loop.time()
        deadline = record.sync_deadline if began < record.sync_deadline and not record.accepted else record.deadline
        remaining = max(0.0, deadline - began - 0.15)  # leave response/persistence headroom
        budget = min(DEFAULT_COLLECTION_TIMEOUT_S, remaining) if collection_budget is None else min(collection_budget, remaining)
        comparison: dict[str, object]
        if record.festival is None or record.festival.region_code != "SEOUL":
            comparison = {**evaluate_crowd_v2(source.candidates, [], []), "reason": "unsupported_region"}
        elif budget <= 0:
            comparison = {**evaluate_crowd_v2(source.candidates, [], []), "reason": "insufficient_sync_time"}
        else:
            try:
                comparison = await route_crowding.collect_v2_comparison(
                    source.candidates, provider=source.provider, timeout_s=budget,
                    **({"decision_deadline": record.sync_deadline - 0.30} if inline_summary else {}),
                )
            except Exception:
                comparison = {**evaluate_crowd_v2(source.candidates, [], []), "reason": "population_collection_failed"}
        if inline_summary and loop.time() >= record.sync_deadline - 0.80:
            raise TimeoutError("crowd_decision_start_budget_exhausted")
        summary = (route_crowding.v2_response_summary(
            comparison, decision_deadline=record.sync_deadline - 0.30) if inline_summary
                   else await asyncio.to_thread(route_crowding.v2_response_summary, comparison))
        diagnostics = dict(summary.get("crowd_collection_diagnostics", {}))
        diagnostics.update(route_lookup_elapsed_ms=round((began - (record.deadline - _REQUEST_LIMIT_S)) * 1000, 1),
                           crowd_elapsed_ms=round((loop.time() - began) * 1000, 1),
                           crowd_time_budget_ms=round(budget * 1000, 1),
                           response_reserve_ms=150.0)
        summary["crowd_collection_diagnostics"] = diagnostics
        return summary

    async def _resolve_query(self, record: _RouteRecord) -> RouteQuery:
        request = record.request
        assert request is not None
        festival = record.festival
        if festival is None:
            festival = await find_festival(request.festival_id)
        self._validate_festival(request, festival)
        assert festival is not None
        record.festival = festival
        origin = await self._coordinates(request.origin, festival)
        destination = await self._coordinates(request.destination, festival)
        from api.services import seoul_crowd
        deferred = (festival.region_code == "SEOUL" and seoul_crowd.uses_real_crowd()
                    and record.run_id is None)
        return RouteQuery(origin, destination, record.depart_at,
                          "last" if record.direction == "visit" else "first", deferred)

    @staticmethod
    def _validate_festival(request: RouteRequest, festival: FestivalDetail | None) -> None:
        if festival is None:
            raise ApiError(404, "FESTIVAL_NOT_FOUND", "축제를 찾을 수 없어요.")
        uses_festival = any(
            isinstance(endpoint, FestivalEndpoint) for endpoint in (request.origin, request.destination)
        )
        if uses_festival and (festival.lat is None or festival.lng is None):
            raise ApiError(400, "FESTIVAL_LOCATION_UNKNOWN", "축제 장소의 좌표를 알 수 없어요.")

    async def _coordinates(self, endpoint: Endpoint, festival: FestivalDetail) -> Coordinates:
        if isinstance(endpoint, FestivalEndpoint):
            assert festival.lat is not None and festival.lng is not None
            return festival.lat, festival.lng
        if endpoint.query is None:
            assert endpoint.lat is not None and endpoint.lng is not None
            return endpoint.lat, endpoint.lng
        try:
            lat, lng, _ = await asyncio.to_thread(self._search_place, endpoint.query)
        except ProviderError as error:
            if error.kind == "ambiguous_address":
                raise ApiError(400, "ROUTE_INVALID", "여러 주소가 검색되었어요. 시·구를 함께 입력해 주세요.") from None
            if error.kind in ("no_result", "bad_request"):
                raise ApiError(400, "ROUTE_INVALID", "목적지를 찾을 수 없어요") from None
            raise
        return lat, lng

    @staticmethod
    def _looks_like_address(query: str) -> bool:
        import re
        normalized = " ".join(query.split())
        return bool(
            re.search(r"[가-힣0-9]+(?:대로|로|길)\s+\d+(?:-\d+)?(?:\s|$)", normalized)
            or re.search(r"[가-힣]+(?:동|읍|면|리|가)\s+(?:산\s*)?\d+(?:-\d+)?(?:\s|$)", normalized)
        )

    def _search_place(self, query: str) -> tuple[float, float, str]:
        if not self._quota.try_acquire("kakao_local"):
            raise ProviderError("quota", "kakao")
        provider = self._kakao()
        prefer_address = self._looks_like_address(query) and hasattr(provider, "search_address")
        if prefer_address:
            try:
                lat, lng = provider.search_address(query)
                return lat, lng, query
            except ProviderError as error:
                if error.kind != "no_result":
                    raise
            if not self._quota.try_acquire("kakao_local"):
                raise ProviderError("quota", "kakao")
            return provider.search_place(query)
        try:
            return provider.search_place(query)
        except ProviderError as error:
            if error.kind != "no_result" or not hasattr(provider, "search_address"):
                raise
        if not self._quota.try_acquire("kakao_local"):
            raise ProviderError("quota", "kakao")
        lat, lng = provider.search_address(query)
        return lat, lng, query

    def _route_key(self, record: _RouteRecord, query: RouteQuery, provider: ProviderName) -> str:
        request = record.request
        assert request is not None
        conditions = {
            "direction": record.direction,
            "festival_id": request.festival_id,
            "origin_type": request.origin.type,
            "destination_type": request.destination.type,
            "origin": [f"{value:.4f}" for value in query.origin],
            "destination": [f"{value:.4f}" for value in query.destination],
            "travel_mode": request.travel_mode,
            # TMAP returns the same candidate set for every ranking preference.
            # Keep the preference only for fallback providers whose query may vary.
            **({"route_preference": request.route_preference} if provider != "tmap" else {}),
            "user_constraints": request.user_constraints.model_dump(),
            "departure": request.departure,
            "departure_bucket": int(record.depart_at.timestamp()) // 300,
            "control_version": record.control.version,
            "provider": provider,
        }
        normalized = json.dumps(conditions, sort_keys=True, separators=(",", ":"))
        return "v2:" + self._private_hash("route-key-v2", normalized)

    async def _find_route(self, record: _RouteRecord, query: RouteQuery) -> _RouteOutcome:
        if record.request is not None and record.request.travel_mode in {"car", "taxi"}:
            record.route_key = self._route_key(record, query, "kakao")
            try:
                return await asyncio.to_thread(self._query_car, query)
            except ProviderError as error:
                return _PROVIDER_FAILURES.get(error.kind, _UPSTREAM_ERROR)
        key = self._route_key(record, query, "tmap")
        record.route_key = key
        cached = self._cache.get(key)
        if cached is not None and self._live_result(cached) is not None:
            record.source_type = "cache"
            observation = route_metrics.current_observation()
            if observation is not None:
                observation.emit("cache")
            return cached
        flight = self._flights.get(key)
        if flight is None:
            flight = asyncio.create_task(self._fetch_tmap(key, query))
            self._flights[key] = flight
        else:
            record.source_type = "shared"
            observation = route_metrics.current_observation()
            if observation is not None:
                observation.emit("shared")
        if record.source_type == "shared":
            with route_metrics.timed("shared_upstream_wait"):
                outcome = await asyncio.shield(flight)
        else:
            outcome = await asyncio.shield(flight)
        if isinstance(outcome, str):
            return await self._fallback(record, query, outcome)
        return outcome

    def _query_car(self, query: RouteQuery) -> ProviderResult:
        if not self._quota.try_acquire("kakao"):
            raise ProviderError("quota", "kakao")
        return self._observe_route_query("kakao_mobility", self._kakao().query_car, query)

    @staticmethod
    def _observe_route_query(
        integration: str, lookup: Callable[[RouteQuery], ProviderResult], query: RouteQuery,
    ) -> ProviderResult:
        try:
            with route_metrics.timed("upstream"):
                result = lookup(query)
        except ProviderError as error:
            valid_response = error.kind in {"no_result", "service_ended", "too_close"}
            _record_route_call(integration, "success" if valid_response else "failed")
            raise
        except Exception:
            _record_route_call(integration, "failed")
            raise
        _record_route_call(integration, "success")
        return result

    async def _fetch_tmap(self, key: str, query: RouteQuery) -> _PrimaryResult:
        try:
            loop = asyncio.get_running_loop()
            deadline = loop.time() + _FLIGHT_LIMIT_S
            async with asyncio.timeout_at(deadline):
                result = await asyncio.to_thread(
                    self._query_provider, "tmap", query, deadline, loop.time,
                )
                return self._cache_result(key, result)
        except ProviderError as error:
            return error.kind
        except TimeoutError:
            return _TIMEOUT
        except Exception:
            return _UPSTREAM_ERROR
        finally:
            del self._flights[key]

    async def _fallback(
        self, record: _RouteRecord, query: RouteQuery, primary_error: ErrorKind,
    ) -> ProviderResult | _Failure:
        if primary_error in ("too_close", "bad_request", "service_ended"):
            return _PROVIDER_FAILURES[primary_error]
        loop = asyncio.get_running_loop()
        sync_deadline = record.sync_deadline
        if loop.time() >= sync_deadline:
            return _SECONDARY_ONLY
        # 카카오 결과는 각 요청의 동기 응답에서만 제공한다.
        record.kakao_sync = True
        record.sync_deadline = min(record.deadline, record.deadline - _REQUEST_LIMIT_S + _KAKAO_SYNC_WAIT_S)
        sync_deadline = record.sync_deadline
        record.route_key = self._route_key(record, query, "kakao")
        record.source_type = "fresh"
        try:
            async with asyncio.timeout_at(sync_deadline):
                return await asyncio.to_thread(
                    self._query_provider, "kakao", query, sync_deadline, loop.time,
                )
        except TimeoutError:
            return _SECONDARY_ONLY
        except ProviderError as error:
            if primary_error == error.kind == "quota":
                return _QUOTA_EXCEEDED
            kind = primary_error if error.kind == "quota" else error.kind
            return _PROVIDER_FAILURES.get(kind, _UPSTREAM_ERROR)

    def _query_provider(
        self, name: ProviderName, query: RouteQuery, deadline: float, clock: Callable[[], float]
    ) -> ProviderResult:
        if clock() >= deadline:
            raise TimeoutError
        if not self._quota.try_acquire(name):
            raise ProviderError("quota", name)
        if clock() >= deadline:
            raise TimeoutError
        provider = self._tmap() if name == "tmap" else self._kakao()
        if name == "tmap":
            return self._observe_route_query("tmap", provider.query, query)
        with route_metrics.timed("upstream"):
            return provider.query(query)

    def _cache_result(self, key: str, result: ProviderResult) -> _CachedRoute:
        cached = _CachedRoute(key, self._now() + timedelta(seconds=_CACHE_TTL_S), result)
        self._cache[key] = cached
        asyncio.get_running_loop().call_later(_CACHE_TTL_S, self._expire_cache, cached)
        return cached

    def _expire_cache(self, cached: _CachedRoute) -> None:
        cached.result = None
        cached.original_result = None
        cached.incidents = None
        for request_key in cached.request_keys:
            self._request_keys[request_key].request = None
            self._request_keys[request_key].nearby_crowd_decision = None
        cached.request_keys.clear()
        for route_id in cached.db_route_ids:
            self._db_match_results.pop(route_id, None)
        cached.db_route_ids.clear()
        cached.nearby_by_id.clear()
        if self._cache.get(cached.key) is cached:
            del self._cache[cached.key]

    def _live_result(self, cached: _CachedRoute) -> ProviderResult | None:
        if self._now() >= cached.valid_until:
            self._expire_cache(cached)
        return cached.result

    def _record_result(self, record: _RouteRecord) -> ProviderResult | None:
        if record.cached is None:
            return None
        result = self._live_result(record.cached)
        if result is None:
            record.cached = None
            record.failure = _RESULT_EXPIRED
            record.updated_at = self._now()
        return result

    def _persist_result(self, record: _RouteRecord, outcome: _RouteOutcome) -> None:
        assert self._store is not None
        now = self._now()
        result = outcome.result if isinstance(outcome, _CachedRoute) else None
        if result is not None:
            decision = record.nearby_crowd_decision
            if outcome.original_result is not None and _uses_kakao_walk(result):
                # Kakao walk geometry and derived route totals stay in request memory.
                result = outcome.original_result
                decision = None
            candidates = json.dumps(stored_candidates(result), ensure_ascii=False, sort_keys=True)
            self._store.finish(
                record.route_id, now, record.route_key, status="ready", error_code=None,
                error_detail=None, result={
                    "queried_at": datetime.fromisoformat(result.queried_at),
                    "candidates": candidates,
                    "evidence": json.dumps({
                        "notices": result.notices, "control_version": record.control.version,
                        "crowd_v2": record.crowd_v2,
                        "nearby_crowd_decision": decision,
                    }, ensure_ascii=False),
                    "route_hash": self._private_hash("result", candidates),
                    "source_type": record.source_type,
                    "validity_check": json.dumps({
                        "route_key_matched": True, "control_version": record.control.version,
                    }) if record.source_type == "cache" else None,
                },
            )
            return
        if isinstance(outcome, _Failure):
            failure = outcome
        elif isinstance(outcome, ProviderResult):
            failure = _SECONDARY_ONLY
        else:
            failure = _DB_RESULT_EXPIRED
        self._store.finish(
            record.route_id, now, record.route_key, status=failure.status,
            error_code=failure.code, error_detail=asdict(failure), result=None,
        )

    def _replay(self, direction: RouteDirection, route_id: str) -> tuple[int, dict[str, object]]:
        token = self._db_token(route_id)
        try:
            failure, payload = self._db_status(direction, route_id, token)
        except ApiError as error:
            if error.status != 401:
                raise
            # 접수 요청의 멱등 키는 조회 권한이 만료된 뒤에도 기존 요청을 가리킨다.
            return 200, self._state_payload(route_id, "unavailable", self._now(), _ACCESS_EXPIRED)
        if failure is not None and failure.http_status != 200:
            raise ApiError(failure.http_status, failure.code, failure.message, failure.retryable)
        if payload["route_status"] in ("queued", "processing"):
            payload["status_url"] = f"/api/v1/routes/{direction}/{route_id}"
            payload["route_access_token"] = token
            return 202, payload
        return 200, payload

    def _db_status(
        self, direction: RouteDirection, route_id: str, token: str,
    ) -> tuple[_Failure | None, dict[str, object]]:
        assert self._store is not None
        now = self._now()
        request, result = self._store.lookup(direction, route_id, token, now)
        status = request["status"]
        updated_at = request["completed_at"] or request["started_at"] or request["submitted_at"]
        failure = _Failure(**request["error_detail"]) if request["error_detail"] else None
        if status == "ready" and result is None:
            # 백업 복원 등으로 결과가 빠진 요청은 완료 경로로 표시하지 않는다.
            failure = _DB_RESULT_EXPIRED
        if result is not None and result["purged_at"] is not None:
            failure = _DB_RESULT_EXPIRED
            updated_at = result["purged_at"]
        if status in ("queued", "processing") and now >= request["submitted_at"] + timedelta(seconds=_REQUEST_LIMIT_S):
            failure = _TIMEOUT
            updated_at = request["submitted_at"] + timedelta(seconds=_REQUEST_LIMIT_S)

        payload = self._state_payload(route_id, status, updated_at, failure)
        if result is not None and failure is None:
            control = self._control_snapshot(request["festival_id"])
            evidence = result["evidence"]
            if evidence.get("control_version", NO_CONTROL_VERSION) != control.version:
                return _CONTROL_CHANGED, self._control_changed(route_id, request["festival_id"], control)
            # 새 프로세스도 민감한 요청 원문 없이 저장된 경로 요약을 응답할 수 있다.
            ranked = _rank_candidates(result["candidates"], request["route_preference"])
            notices = [
                _CONTROL_NOTICE,
                *evidence.get("notices", []),
                *accessibility_notices(ranked, request["route_preference"]),
            ]
            payload.update({
                "direction": direction, "festival_id": request["festival_id"],
                "origin": self._stored_endpoint(request["origin_type"], request),
                "destination": self._stored_endpoint(request["destination_type"], request),
                "travel_mode": request["travel_mode"], "route_preference": request["route_preference"],
                "route_candidates": ranked,
                "provider": "tmap", "provider_tier": "primary",
                "queried_at": as_kst(result["queried_at"]).isoformat(),
                "verification_status": "control_unverified",
                "constraint_status": self._constraint_status(request["constraints"]),
                "coverage": {"scope": "national", "region_code": request["region_code"], "supported": True},
                "score_version": None,
                "notices": control.apply_to(notices, request["festival_id"]),
            })
            if isinstance(evidence.get("nearby_crowd_decision"), dict):
                payload["nearby_crowd_decision"] = evidence["nearby_crowd_decision"]
            live = self._db_match_results.get(route_id)
            live_result = self._live_result(live) if live is not None else None
            if live_result is not None and live.original_result is not None and _uses_kakao_walk(live_result):
                payload["route_candidates"] = _rank_candidates(live_result.candidates, request["route_preference"])
                payload["nearby_crowd_decision"] = live.nearby_by_id.get(route_id)
            if direction == "return" and isinstance(evidence.get("crowd_v2"), dict):
                from api.services.route_crowding import attach_v2_response
                payload = attach_v2_response(payload, evidence["crowd_v2"])
        return failure, payload

    @staticmethod
    def _stored_endpoint(kind: str, request: RowMapping) -> dict[str, object]:
        if kind == "festival":
            return {"type": "festival", "lat": float(request["festival_lat"]), "lng": float(request["festival_lng"])}
        return {"type": "place"}

    @staticmethod
    def _accepted_payload(direction: RouteDirection, route_id: str, token: str | None = None) -> dict[str, object]:
        payload: dict[str, object] = {
            "route_request_id": route_id,
            "route_status": "queued",
            "status_url": f"/api/v1/routes/{direction}/{route_id}",
            "retry_after_s": _RETRY_AFTER_S,
            "is_mock": False,
        }
        if token is not None:
            payload["route_access_token"] = token
        return payload

    def _status_payload(self, record: _RouteRecord) -> dict[str, object]:
        result = self._record_result(record)
        failure = record.failure
        status = "ready" if result is not None else "processing"
        body = self._state_payload(record.route_id, status, record.updated_at, failure)
        if result is not None:
            assert record.request is not None
            body.update(self._ready_payload(record, record.request, result))
        return body

    @staticmethod
    def _state_payload(
        route_id: str, status: str, updated_at: datetime, failure: _Failure | None,
    ) -> dict[str, object]:
        if failure is not None:
            status = failure.status
        body: dict[str, object] = {
            "route_request_id": route_id,
            "route_status": status,
            "completed_valid_route": status == "ready",
            "updated_at": as_kst(updated_at).isoformat(),
            "is_mock": False,
        }
        if failure is not None:
            body["error"] = {"code": failure.code, "message": failure.message, "retryable": failure.retryable}
            body["notices"] = [failure.message, *failure.notices]
        elif status in ("queued", "processing"):
            body["retry_after_s"] = _RETRY_AFTER_S
        return body

    def _ready_payload(
        self, record: _RouteRecord, request: RouteRequest, result: ProviderResult,
    ) -> dict[str, object]:
        festival = record.festival
        assert festival is not None
        ranked = _rank_candidates(
            result.candidates, request.route_preference, walk_estimated=result.provider == "kakao",
        )
        notices = [
            _CONTROL_NOTICE,
            *result.notices,
            *accessibility_notices(ranked, request.route_preference),
        ]
        payload = {
            "route_request_id": record.route_id,
            "route_status": "ready",
            "direction": record.direction,
            "festival_id": festival.festival_id,
            "origin": _format_endpoint(request.origin, festival),
            "destination": _format_endpoint(request.destination, festival),
            "travel_mode": request.travel_mode,
            "route_preference": request.route_preference,
            "route_candidates": ranked,
            "provider": result.provider,
            "provider_tier": result.provider_tier,
            "queried_at": result.queried_at,
            "verification_status": "control_unverified",
            "completed_valid_route": True,
            "constraint_status": self._constraint_status(request.user_constraints.model_dump()),
            "coverage": {"scope": "national", "region_code": festival.region_code, "supported": True},
            "score_version": None,
            "notices": record.control.apply_to(notices, festival.festival_id),
            "is_mock": False,
        }
        if record.nearby_crowd_decision is not None:
            payload["nearby_crowd_decision"] = record.nearby_crowd_decision
        if record.direction == "return" and record.crowd_status != "not_applicable":
            from api.services.route_crowding import attach_v2_response
            payload["crowd_status"] = record.crowd_status
            if record.crowd_status in {"ready", "failed"}:
                payload = attach_v2_response(payload, record.crowd_v2)
            else:
                payload["score_version"] = "crowd-v2"
            if (os.environ.get("APP_ENV", "").lower() != "prod" and
                    os.environ.get("ROUTE_MULTISOURCE_EXPERIMENT_ENABLED", "false").lower() == "true"):
                from api.services.route_public_context import initial_experimental_evidence
                payload["multisource_initial_experiment"] = initial_experimental_evidence(
                    ranked, payload.get("observation_decision"), departure_at=record.depart_at,
                    public_data_dir=os.environ.get("ROUTE_PUBLIC_DATA_DIR"),
                    step45_dir=os.environ.get("ROUTE_STEP45_DATA_DIR"),
                    crowd_decision=payload.get("crowd_decision"))
        return payload

    @staticmethod
    def _constraint_status(constraints: dict[str, object]) -> dict[str, str]:
        status = {"control": "unverified"}
        for name in ("with_child", "wheelchair"):
            if constraints.get(name):
                status[name] = "not_verifiable"
        if constraints.get("max_walk_m") is not None:
            status["max_walk_m"] = "not_verifiable"
        return status


@lru_cache(maxsize=1)
def get_service() -> RealRouteService:
    mode = os.environ.get("ROUTE_STORE", "memory")
    if mode not in ("memory", "db"):
        raise ApiError(503, "ROUTE_STORE_UNAVAILABLE", "귀가 저장소 설정을 확인해 주세요.", True)
    return RealRouteService(store=RouteStore() if mode == "db" else None)
