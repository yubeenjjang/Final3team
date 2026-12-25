import asyncio
import json
import os
import time
import re
from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path
from threading import Event
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, event, text

from api.ingestion.db import create_ingestion_engine
from api.main import app
from api.repositories.route_store import TOKEN_TTL, RouteStore, token_hash
from api.services import real_routes
from shared.db import session as db_sessions
from tests.routes.test_p9_real_routes import Clock, FakeProvider, FakeQuota

pytestmark = pytest.mark.db
_RETURN = "/api/v1/routes/return"
_TOKEN = "X-Route-Access-Token"
_DB_FILES = Path(__file__).resolve().parents[3] / "Docs" / "Step 2" / "db"


@pytest.fixture
def route_engine() -> Iterator[Engine]:
    url = os.environ.get("TEST_DB_URL")
    if not url:
        pytest.skip("일회용 DB의 TEST_DB_URL이 없습니다.")
    engine = create_ingestion_engine(url)
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def app_engine() -> Iterator[Engine]:
    url = os.environ.get("TEST_DB_APP_URL")
    if not url:
        pytest.skip("일회용 DB의 TEST_DB_APP_URL이 없습니다.")
    engine = create_engine(url, hide_parameters=True, isolation_level="REPEATABLE READ")
    try:
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT current_user = 'noldaga_app'")), (
                "TEST_DB_APP_URL에는 noldaga_app 계정이 필요합니다."
            )
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def festival_id(route_engine: Engine) -> Iterator[str]:
    festival_id = f"fst_{uuid4().hex[:20]}"
    with route_engine.begin() as connection:
        connection.execute(text("""
            INSERT INTO public.festivals (festival_id, title, venue_name, region_code, category,
                                         source_class_level2, latitude, longitude, published_at,
                                         review_status, start_date, end_date)
            VALUES (:id, :id, '합성 축제장', 'SEOUL', 'festival', 'EV01', 37.500000, 127.000000,
                    now(), 'approved', :today, :today)
        """), {"id": festival_id, "today": date.today()})
    try:
        yield festival_id
    finally:
        with route_engine.begin() as connection:
            connection.execute(text("""
                DELETE FROM public.route_results USING public.route_requests
                 WHERE route_results.route_request_id = route_requests.route_request_id
                   AND route_requests.festival_id = :id
            """), {"id": festival_id})
            connection.execute(text("DELETE FROM public.route_requests WHERE festival_id = :id"), {"id": festival_id})
            connection.execute(text("DELETE FROM public.festivals WHERE festival_id = :id"), {"id": festival_id})


def use_service_session(route_engine, monkeypatch):
    @event.listens_for(route_engine, "begin")
    def use_service_role(connection):
        connection.exec_driver_sql("SET LOCAL ROLE noldaga_service")

    monkeypatch.setattr(db_sessions, "_service_engine", lambda: route_engine)
    return RouteStore()


def use_db(route_engine, app_engine, monkeypatch, use_user_db, clock, tmap, kakao):
    store = use_service_session(route_engine, monkeypatch)
    monkeypatch.setenv("ROUTE_PROVIDER", "real")
    monkeypatch.setenv("ROUTE_STORE", "db")
    monkeypatch.setenv("FESTIVAL_DATA", "db")
    monkeypatch.setenv("ROUTE_KEY_SECRET", "TEST_KEY_DO_NOT_USE")
    use_user_db(app_engine.url)
    monkeypatch.setattr(real_routes, "_SYNC_WAIT_S", 0.4)

    def service():
        return real_routes.RealRouteService(
            tmap=lambda: tmap, kakao=lambda: kakao,
            quota=FakeQuota(),
            now=lambda: clock.now, store=store,
        )

    running_service = service()
    monkeypatch.setattr(real_routes, "get_service", lambda: running_service)
    return store, service


def body_for(festival_id):
    return {
        "request_id": f"synthetic-{uuid4().hex}", "festival_id": festival_id,
        "destination": {"lat": 37.123456, "lng": 126.789123},
    }


@pytest.mark.parametrize(("reason", "stage"), [
    ("nearby_timeout", "connection"),
    ("insufficient_sync_time", "supplement"),
    ("nearby_lookup_failed", "connection"),
])
def test_P18_db_withheld_crowd_evidence_has_no_route_body(
    route_engine, app_engine, festival_id, monkeypatch, use_user_db, reason, stage,
):
    from api.services import route_nearby_crowd

    clock = Clock()
    tmap, kakao = FakeProvider("tmap", clock), FakeProvider("kakao", clock)
    _, new_service = use_db(route_engine, app_engine, monkeypatch, use_user_db, clock, tmap, kakao)
    monkeypatch.setattr(real_routes, "_SYNC_WAIT_S", 3)
    monkeypatch.setenv("CROWD_PROVIDER", "real")
    monkeypatch.setattr(real_routes, "_bus_catalog_if_available", lambda: None)

    facility = {"mode": "bus", "facility_id": "test-stop", "lat": 37.5, "lng": 127.0}
    monkeypatch.setattr(route_nearby_crowd, "nearby_facilities",
                        lambda *_: {"subway": [], "bus": [facility]})
    monkeypatch.setattr(route_nearby_crowd, "identify_facility",
                        lambda *_: {**facility, "status": "identified"})
    monkeypatch.setattr(route_nearby_crowd, "_map_facilities",
                        lambda _: [((), None, "outside_area")])
    monkeypatch.setattr(route_nearby_crowd, "has_verified_festival_walk", lambda *_: True)

    queried = tmap.query

    def route_with_stops(query):
        result = queried(query)
        leg = result.candidates[0]["legs"][0]
        leg["stops"] = [{"name": f"test-stop-{i}", "lat": lat, "lng": lng}
                        for i, (lat, lng) in enumerate(leg["path"], 1)]
        return result

    monkeypatch.setattr(tmap, "query", route_with_stops)
    compare = route_nearby_crowd.compare_facility_first
    interrupted_rows = []

    async def interrupt_comparison(candidates, *args, **kwargs):
        progress = kwargs["diagnostics"]

        async def interrupt(*_):
            assert progress["stage"] == stage
            row, = progress["evaluations"]
            assert row["unmapped_candidate"] is candidates[0]
            interrupted_rows.append(row)
            if reason == "nearby_lookup_failed":
                raise RuntimeError("synthetic crowd calculation error")
            async with asyncio.timeout(0):
                await asyncio.Event().wait()

        # Exercise the real supplement stage with synthetic TMAP input. Production supplements Kakao only.
        hook = "extra_routes" if stage == "supplement" else "walk_enricher"
        kwargs[hook] = interrupt
        return await compare(candidates, *args, **kwargs)

    monkeypatch.setattr(route_nearby_crowd, "compare_facility_first", interrupt_comparison)
    with TestClient(app) as client:
        submitted = client.post(_RETURN, json=body_for(festival_id))
        assert submitted.status_code == 200
        ready = submitted.json()
        route_id = ready["route_request_id"]
        replacement = new_service()
        monkeypatch.setattr(real_routes, "get_service", lambda: replacement)
        polled = client.get(f"{_RETURN}/{route_id}", headers={_TOKEN: submitted.headers[_TOKEN]})
        assert polled.status_code == 200
        status = polled.json()

    with route_engine.connect() as connection:
        persisted = connection.execute(text("""
            SELECT candidates, evidence FROM public.route_results WHERE route_request_id = :id
        """), {"id": route_id}).one()

    original, = interrupted_rows
    raw_candidate = original["unmapped_candidate"]
    assert ready["route_status"] == status["route_status"] == "ready"
    assert ready["provider"] == status["provider"] == "tmap"
    live, = ready["route_candidates"]
    summary, = status["route_candidates"]
    assert live["candidate_id"] == summary["candidate_id"] == raw_candidate["candidate_id"]
    assert live["duration_min"] == summary["duration_min"] == raw_candidate["duration_min"]
    assert live["legs"] == json.loads(json.dumps(raw_candidate["legs"]))
    assert "path" not in summary["legs"][0]
    assert "path" not in persisted.candidates[0]["legs"][0]
    assert len(tmap.queries) == 1 and not kakao.queries

    surfaces = {"evidence": persisted.evidence,
                "A04": {key: value for key, value in ready.items() if key != "route_candidates"},
                "A05": {key: value for key, value in status.items() if key != "route_candidates"}}
    leaks = {}
    for name, surface in surfaces.items():
        decision = surface["nearby_crowd_decision"]
        assert decision["status"] == "insufficient"
        assert decision["reason"] == reason
        assert decision["diagnostics"]["stage"] == stage
        assert decision["diagnostics"]["failure_counts"] == {"outside_observed_area": 1}
        row, = decision["evaluations"]
        assert row["reason"] == original["reason"] and row["level"] == original["level"]
        serialized = json.dumps(surface)
        leaked = [key for key in ("unmapped_candidate", "path", "stops") if f'"{key}":' in serialized]
        if leaked:
            leaks[name] = leaked
    assert not leaks


def test_P18_db_a02_a03_a04_a05_status_and_expiry(route_engine, app_engine, festival_id, monkeypatch, use_user_db):
    clock = Clock()
    tmap = FakeProvider("tmap", clock, gate=Event())
    _, new_service = use_db(route_engine, app_engine, monkeypatch, use_user_db, clock, tmap, FakeProvider("kakao", clock))
    body = body_for(festival_id)
    with TestClient(app) as client:
        listing = client.get("/api/v1/festivals", params={"q": festival_id}).json()
        assert listing["items"][0]["festival_id"] == festival_id
        assert client.get(f"/api/v1/festivals/{festival_id}").status_code == 200
        accepted = client.post(_RETURN, json=body)
        try:
            assert accepted.status_code == 202
            response = accepted.json()
            route_id = response["route_request_id"]
            url = response["status_url"]
            token = response["route_access_token"]
            headers = {_TOKEN: token}
            assert tmap.entered.wait(2)
            assert client.get(url).status_code == 401
            assert client.get(url, headers={_TOKEN: "synthetic-other"}).status_code == 403
            assert client.get(url, headers=headers).json()["route_status"] == "processing"
            same = client.post(_RETURN, json=body)
            assert same.status_code == 202 and same.json()["route_request_id"] == route_id
            assert token_hash(same.json()["route_access_token"]) == token_hash(token)
            assert client.post(_RETURN, json={**body, "travel_mode": "walk"}).status_code == 409
        finally:
            tmap.gate.set()

        # 같은 요청을 처리 중인 공급원과 무관한 새 서비스의 A05로 결과를 읽는다.
        with route_engine.connect() as connection:
            initial = connection.execute(text("""
                SELECT access_token_hash, request_body_hash, destination_place_hash, route_key
                FROM public.route_requests WHERE route_request_id = :id
            """), {"id": route_id}).one()
        assert initial.access_token_hash == token_hash(token)
        assert all(len(value) == 64 for value in initial[:3])
        assert re.fullmatch(r"(pending|v2):[0-9a-f]{64}", initial.route_key)
        assert len(tmap.queries) == 1
        # 백그라운드 종료를 기다린다. 실제 시각 대신 시험 시계를 사용한다.
        deadline = time.monotonic() + 3
        while client.get(url, headers=headers).json()["route_status"] == "processing":
            assert time.monotonic() < deadline
            time.sleep(0.02)
        replacement = new_service()
        monkeypatch.setattr(real_routes, "get_service", lambda: replacement)
        ready = client.get(url, headers=headers).json()
        assert ready["route_status"] == "ready" and ready["completed_valid_route"]
        assert ready["provider"] == "tmap"
        assert ready["coverage"] == {"scope": "national", "region_code": "SEOUL", "supported": True}
        assert "route_access_token" not in ready
        assert ready["destination"] == {"type": "place"}
        assert "path" not in ready["route_candidates"][0]["legs"][0]
        replay = client.post(_RETURN, json=body)
        assert replay.status_code == 200 and replay.json() == ready

        with route_engine.begin() as connection:
            # 결과만 과거로 옮겨 토큰이 유효할 때의 만료 응답을 검증한다.
            connection.execute(text("""
                UPDATE public.route_results SET queried_at = :old WHERE route_request_id = :id
            """), {"old": clock.now - timedelta(hours=24), "id": route_id})
        expired = client.get(url, headers=headers).json()
        assert expired["route_status"] == "unavailable"
        assert expired["error"]["code"] == "ROUTE_RESULT_EXPIRED"
        assert expired["error"]["retryable"] is False
        assert expired["error"]["message"] == "경로 보관 시간이 지났어요. 새 경로를 다시 요청해 주세요."
        assert "route_candidates" not in expired
        with route_engine.connect() as connection:
            purged = connection.execute(text("""
                SELECT candidates, evidence, purged_at, result_purged_at
                FROM public.route_results JOIN public.route_requests USING (route_request_id)
                WHERE route_request_id = :id
            """), {"id": route_id}).one()
        assert purged == (None, {}, clock.now, clock.now)
        clock.now += TOKEN_TTL
        assert client.get(url, headers=headers).status_code == 401
        replay = client.post(_RETURN, json=body)
        assert replay.status_code == 200
        response = replay.json()
        assert response["route_request_id"] == route_id
        assert response["route_status"] == "unavailable"
        assert response["completed_valid_route"] is False
        assert response["error"]["code"] == "ROUTE_ACCESS_EXPIRED"
        assert response["error"]["retryable"] is False
        assert {"route_access_token", "route_candidates", "status_url"}.isdisjoint(response)
        assert client.post(_RETURN, json={**body, "travel_mode": "walk"}).status_code == 409
        assert len(tmap.queries) == 1


def test_P18_db_ready_request_without_restored_result(route_engine, app_engine, festival_id, monkeypatch, use_user_db):
    clock = Clock()
    tmap = FakeProvider("tmap", clock, gate=Event())
    use_db(route_engine, app_engine, monkeypatch, use_user_db, clock, tmap, FakeProvider("kakao", clock))
    with TestClient(app) as client:
        try:
            submitted = client.post(_RETURN, json=body_for(festival_id))
            assert submitted.status_code == 202
            queued = submitted.json()
        finally:
            tmap.gate.set()
        route_id = queued["route_request_id"]
        headers = {_TOKEN: queued["route_access_token"]}
        deadline = time.monotonic() + 3
        while (status := client.get(queued["status_url"], headers=headers).json()["route_status"]) == "processing":
            assert time.monotonic() < deadline
            time.sleep(0.02)
        assert status == "ready"

        with route_engine.begin() as connection:
            # 백업에서 미정리 결과가 제외된 복원 상태를 재현한다.
            deleted = connection.execute(text("""
                DELETE FROM public.route_results WHERE route_request_id = :id
            """), {"id": route_id})
            assert deleted.rowcount == 1
            assert connection.execute(text("""
                SELECT status, result_purged_at FROM public.route_requests WHERE route_request_id = :id
            """), {"id": route_id}).one() == ("ready", None)

        response = client.get(queued["status_url"], headers=headers)
        assert response.status_code == 200
        restored = response.json()
        assert restored["route_status"] == "unavailable"
        assert restored["completed_valid_route"] is False
        assert restored["error"] == {
            "code": "ROUTE_RESULT_EXPIRED",
            "message": "경로 보관 시간이 지났어요. 새 경로를 다시 요청해 주세요.",
            "retryable": False,
        }
        assert "route_candidates" not in restored


def test_P18_db_kakao_has_no_result_row(route_engine, app_engine, festival_id, monkeypatch, use_user_db):
    clock = Clock()
    use_db(route_engine, app_engine, monkeypatch, use_user_db, clock, FakeProvider("tmap", clock, error="temporary"),
           FakeProvider("kakao", clock))
    monkeypatch.setattr(real_routes, "_SYNC_WAIT_S", 3)
    with TestClient(app) as client:
        body = body_for(festival_id)
        response = client.post(_RETURN, json=body)
        assert response.status_code == 200 and response.json()["provider"] == "kakao"
        route = response.json()
        route_id = route["route_request_id"]
        assert "route_access_token" not in route
        replay = client.post(_RETURN, json=body)
        assert replay.status_code == 200
        status = replay.json()
    assert status["error"]["code"] == "ROUTE_SECONDARY_SYNC_ONLY"
    assert "route_candidates" not in status
    with route_engine.connect() as connection:
        row = connection.execute(text("""
            SELECT rq.status, rq.error_code, rs.route_request_id
            FROM public.route_requests rq LEFT JOIN public.route_results rs USING (route_request_id)
            WHERE rq.route_request_id = :id
        """), {"id": route_id}).one()
    assert row == ("unavailable", "ROUTE_SECONDARY_SYNC_ONLY", None)


def test_P18_db_sweeper_clears_cached_api_result_at_23h(route_engine, app_engine, festival_id, monkeypatch, use_user_db):
    clock = Clock()
    store, _ = use_db(route_engine, app_engine, monkeypatch, use_user_db, clock, FakeProvider("tmap", clock),
                      FakeProvider("kakao", clock))
    monkeypatch.setattr(real_routes, "_SYNC_WAIT_S", 3)
    with TestClient(app) as client:
        for _ in range(2):
            body = body_for(festival_id)
            response = client.post(_RETURN, json=body)
            assert response.status_code == 200 and response.json()["provider"] == "tmap"
        cached = response.json()
        assert "route_access_token" not in cached
        cached_id = cached["route_request_id"]
        with route_engine.begin() as connection:
            # 결과만 과거로 옮겨 조회 권한이 유효한 상태에서 재전송 응답을 확인한다.
            connection.execute(text("""
                UPDATE public.route_results SET queried_at = :old WHERE route_request_id = :id
            """), {"old": clock.now - timedelta(hours=23), "id": cached_id})
        assert store.purge_expired(clock.now) >= 1
        status = client.post(_RETURN, json=body)
        assert status.status_code == 200
        expired = status.json()
        assert expired["route_status"] == "unavailable"
        assert expired["error"]["code"] == "ROUTE_RESULT_EXPIRED"
        assert expired["error"]["retryable"] is False
        assert "route_candidates" not in expired
    with route_engine.connect() as connection:
        row = connection.execute(text("""
            SELECT source_type, candidates, evidence, validity_check, route_hash, purged_at
            FROM public.route_results WHERE route_request_id = :id
        """), {"id": cached_id}).one()
    assert row == ("cache", None, {}, {}, "", clock.now)


def test_P18_db_sweeper_counts_and_purges_only_expired_tmap(route_engine, festival_id, monkeypatch):
    clock = Clock()
    store = use_service_session(route_engine, monkeypatch)
    cutoff = clock.now - timedelta(hours=23)

    def add_result(queried_at, provider):
        route_id = f"rr_{uuid4().hex[:20]}"
        digest = token_hash(route_id)
        assert store.register({
            "route_id": route_id, "request_id": route_id, "body_hash": digest, "token_hash": digest,
            "direction": "return", "festival_id": festival_id, "festival_lat": 37.5, "festival_lng": 127,
            "origin_type": "festival", "destination_type": "user", "origin_hash": None,
            "destination_hash": digest, "travel_mode": "transit", "route_preference": "fastest",
            "constraints": "{}", "route_key": digest, "now": queried_at,
        })
        with route_engine.begin() as connection:
            connection.execute(text("""
                INSERT INTO public.route_results (
                    route_request_id, provider, provider_tier, provider_ref, candidates, evidence,
                    route_hash, score_version, source_type, validity_check, queried_at, validation_status, is_mock
                ) VALUES (
                    :id, :provider, :tier, 'synthetic-ref', CAST(:candidates AS jsonb), '{"fixture": true}',
                    :digest, 'synthetic-score', :source, '{"fixture": true}', :queried_at, 'control_unverified', false
                )
            """), {
                "id": route_id, "provider": provider, "digest": digest, "queried_at": queried_at,
                "tier": "primary" if provider == "tmap" else "secondary",
                "source": "cache" if provider == "tmap" else "fresh",
                "candidates": '[{"candidate_id": "synthetic"}]' if provider == "tmap" else None,
            })
        return route_id

    expired_id = add_result(cutoff, "tmap")
    older_id = add_result(cutoff - timedelta(microseconds=1), "tmap")
    fresh_id = add_result(cutoff + timedelta(microseconds=1), "tmap")
    # 현재 API는 카카오 결과 행을 만들지 않는다. 과거 스키마가 허용한 행으로 필터를 검사한다.
    kakao_id = add_result(cutoff, "kakao")
    with route_engine.begin() as connection:
        connection.execute(text("SELECT pg_advisory_xact_lock(hashtext('noldaga.purge_route_results'))"))
        assert store.purge_expired(clock.now) is None
        assert store.purge_expired(clock.now, dry_run=True) is None

    def result_state(route_id):
        with route_engine.connect() as connection:
            return connection.execute(text("""
                SELECT candidates, evidence, provider_ref, validity_check, route_hash, score_version,
                       purged_at, result_purged_at
                FROM public.route_results JOIN public.route_requests USING (route_request_id)
                WHERE route_request_id = :id
            """), {"id": route_id}).one()

    before = result_state(expired_id)
    fresh_before = result_state(fresh_id)
    kakao_before = result_state(kakao_id)
    assert before.purged_at is None and before.result_purged_at is None
    count = store.purge_expired(clock.now, dry_run=True)
    assert count >= 2 and result_state(expired_id) == before
    assert store.purge_expired(clock.now) == count
    assert store.purge_expired(clock.now) == 0
    assert store.purge_expired(clock.now, dry_run=True) == 0
    assert result_state(expired_id) == (None, {}, None, {}, "", None, clock.now, clock.now)
    assert result_state(older_id) == (None, {}, None, {}, "", None, clock.now, clock.now)
    assert result_state(fresh_id) == fresh_before
    assert result_state(kakao_id) == kakao_before

    # 경계를 1마이크로초 넘겨 재실행해도 이미 정리된 행의 삭제 시각은 유지된다.
    assert store.purge_expired(clock.now + timedelta(microseconds=1)) >= 1
    assert result_state(expired_id).result_purged_at == clock.now


def test_a3_db_route_rows_exclude_raw_places_before_and_after_purge(
    route_engine, app_engine, festival_id, monkeypatch, use_user_db,
):
    clock = Clock()
    kakao = FakeProvider("kakao", clock)
    place_query = "synthetic-private-place"
    monkeypatch.setattr(kakao, "search_place", lambda query: (37.234512, 126.876512, place_query))
    store, _ = use_db(route_engine, app_engine, monkeypatch, use_user_db, clock, FakeProvider("tmap", clock), kakao)
    monkeypatch.setattr(real_routes, "_SYNC_WAIT_S", 3)
    point = {"lat": 37.123412, "lng": 126.789112}
    place = {"query": place_query}
    markers = ("37.1234", "126.7891", "37.2345", "126.8765", place_query)

    def check_stored_rows(route_ids, *, purged):
        with route_engine.connect() as connection:
            for route_id in route_ids:
                request, result = connection.execute(text("""
                    SELECT row_to_json(rq), row_to_json(rs)
                    FROM public.route_requests rq JOIN public.route_results rs USING (route_request_id)
                    WHERE rq.route_request_id = :id
                """), {"id": route_id}).one()
                assert len(request["origin_place_hash"] or "") == 64
                assert len(request["destination_place_hash"] or "") == 64
                assert (result["purged_at"] is not None) == purged
                assert bool(result["candidates"]) != purged
                for row in (request, result):
                    retained = json.dumps(row, ensure_ascii=False)
                    if any(raw in retained for raw in markers):
                        pytest.fail("경로 요청 또는 결과 행에 장소 원문이 저장됐습니다.", pytrace=False)

    route_ids = []
    with TestClient(app) as client:
        for origin, destination in ((point, place), (place, point)):
            body = {**body_for(festival_id), "origin": origin, "destination": destination}
            response = client.post(_RETURN, json=body)
            assert response.status_code == 200 and response.json()["provider"] == "tmap"
            route_ids.append(response.json()["route_request_id"])
    check_stored_rows(route_ids, purged=False)

    clock.now += timedelta(hours=24)
    assert store.purge_expired(clock.now) >= len(route_ids)
    check_stored_rows(route_ids, purged=True)


def test_P18_db_migration_011_up_down_up(route_engine):
    migration_url = os.environ.get("TEST_DB_MIGRATION_URL")
    engine = create_ingestion_engine(migration_url) if migration_url else route_engine
    try:
        with engine.connect() as connection:
            can_migrate = connection.execute(text("""
                SELECT pg_has_role(current_user, relowner, 'USAGE')
                  FROM pg_class WHERE oid = 'public.route_requests'::regclass
            """)).scalar_one()
            if not can_migrate:
                pytest.skip("011 DDL에는 테이블 소유자 권한 또는 TEST_DB_MIGRATION_URL이 필요합니다.")

            def has_token_column():
                return connection.execute(text("""
                    SELECT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = 'public'
                                   AND table_name = 'route_requests' AND column_name = 'access_token_hash')
                """)).scalar_one()

            def apply(suffix):
                sql = (_DB_FILES / f"011_route_access_token{suffix}.sql").read_text()
                with connection.connection.driver_connection.cursor() as cursor:
                    cursor.execute(sql)

            if has_token_column():
                apply("_down")
            apply("")
            assert has_token_column()
            apply("_down")
            assert not has_token_column()
            apply("")
            assert has_token_column()
            connection.rollback()
    finally:
        if migration_url:
            engine.dispose()
