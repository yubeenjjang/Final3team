import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from threading import Barrier
from uuid import uuid4

import pytest
from sqlalchemy import event, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from api.auth.tokens import issue_access_token
from api.ingestion.db import create_ingestion_engine
from api.providers.route_base import KST
from api.repositories.notices import postgres_store
from shared.db import session as sessions

pytestmark = pytest.mark.db
ADMIN = "/api/v1/admin/notices"


@pytest.fixture
def notice_db(client, monkeypatch):
    url = make_url(os.environ["TEST_DB_URL"]).set(drivername="postgresql+psycopg")
    app_url = make_url(os.environ.get("TEST_DB_APP_URL") or os.environ["TEST_DB_URL"])
    app_url = app_url.set(drivername="postgresql+psycopg")
    service_engine = create_ingestion_engine(url)
    app_engine = create_ingestion_engine(app_url)
    user_engine = create_async_engine(app_url, hide_parameters=True)

    @event.listens_for(service_engine, "begin")
    def set_service_role(connection):
        connection.exec_driver_sql("SET LOCAL ROLE noldaga_service")

    if not os.environ.get("TEST_DB_APP_URL"):
        @event.listens_for(app_engine, "begin")
        @event.listens_for(user_engine.sync_engine, "begin")
        def set_app_role(connection):
            connection.exec_driver_sql("SET LOCAL ROLE noldaga_app")

    monkeypatch.setattr(sessions, "_service_engine", lambda: service_engine)
    monkeypatch.setattr(sessions, "_user_engine", lambda: user_engine)
    monkeypatch.setenv("AUTH_PROVIDER", "db")
    monkeypatch.setenv("FESTIVAL_DATA", "db")
    monkeypatch.setenv("JWT_SECRET", "notice-db-fixture-signing-value-for-tests")

    actors = {"operator": uuid4(), "admin": uuid4(), "user": uuid4()}
    festival_id = "fst_" + uuid4().hex[:20]
    now = datetime.now(KST)

    def headers(role):
        # 토큰 role이 admin이어도 본인 RLS 세션에서 읽은 프로필 역할로 결정한다.
        token = issue_access_token(actors[role], "admin", now, 300)
        return {"Authorization": f"Bearer {token}"}

    try:
        with service_engine.begin() as db:
            for role, user_id in actors.items():
                db.execute(text("""
                    INSERT INTO public.users (user_id, email, password_hash) VALUES (:id, :email, '!')
                """), {"id": user_id, "email": f"{user_id}@example.test"})
                db.execute(text("""
                    INSERT INTO public.profiles (user_id, role) VALUES (:id, :role)
                """), {"id": user_id, "role": role})
            db.execute(text("""
                INSERT INTO public.festivals
                  (festival_id, title, region_code, category, source_class_level2, review_status, published_at)
                VALUES (:id, '합성 축제', 'SEOUL', 'festival', 'EV01', 'approved', now())
            """), {"id": festival_id})
        yield service_engine, app_engine, actors, festival_id, now, headers
    finally:
        # 동시 요청에는 커밋이 필요하므로 일회용 DB가 종료 이력까지 함께 정리한다.
        client.portal.call(user_engine.dispose)
        app_engine.dispose()
        service_engine.dispose()


def test_postgres_notice_roles_rls_concurrent_review_and_schedule(client, notice_db):
    service_engine, app_engine, actors, festival_id, now, headers = notice_db
    starts = now + timedelta(hours=1)
    ends = now + timedelta(hours=2)
    payload = {
        "festival_id": festival_id, "type": "no_stop", "title": "동시 승인 검증",
        "content": "합성 공지입니다.", "source_url": "https://example.test/official",
        "effective_from": starts.isoformat(), "effective_to": ends.isoformat(),
    }
    assert client.post(ADMIN, json=payload, headers=headers("user")).status_code == 403
    created = client.post(ADMIN, json=payload, headers=headers("operator"))
    assert created.status_code == 201 and "X-Mock" not in created.headers
    notice_id = created.json()["notice_id"]

    with app_engine.begin() as db:
        db.execute(text("SELECT set_config('app.user_id', :id, true)"), {"id": str(actors["user"])})
        assert db.scalar(text("SELECT current_user")) == "noldaga_app"
        assert db.scalar(text("SELECT count(*) FROM public.profiles WHERE user_id = :id"),
                         {"id": actors["operator"]}) == 0
        assert db.scalar(text("SELECT count(*) FROM public.official_notices WHERE notice_id = :id"),
                         {"id": notice_id}) == 0
        assert not db.scalar(text("SELECT has_table_privilege('public.notice_events', 'SELECT')"))

    barrier = Barrier(2, timeout=5)

    def approve(role):
        barrier.wait()
        return client.post(f"{ADMIN}/{notice_id}/review", json={"decision": "approve"}, headers=headers(role))

    with ThreadPoolExecutor(max_workers=2) as pool:
        reviews = list(pool.map(approve, ("operator", "admin")))
    assert sorted(result.status_code for result in reviews) == [200, 409]
    reject = next(result for result in reviews if result.status_code == 409)
    assert reject.json()["error"]["code"] == "ALREADY_REVIEWED"

    public = f"/api/v1/festivals/{festival_id}/notices"
    assert client.get(public).json()["items"] == []
    listed = client.get(public, params={"active_only": False}).json()["items"]
    assert [item["notice_id"] for item in listed] == [notice_id]

    def revision(at):
        return int(postgres_store.snapshot(festival_id, at).version.removeprefix("cv"))

    approval_version = revision(datetime.now(KST))
    assert revision(starts) == approval_version + 1
    assert revision(ends) == approval_version + 2
    assert postgres_store.snapshot(festival_id, starts).titles == (payload["title"],)
    assert postgres_store.snapshot(festival_id, ends).titles == ()

    close = client.post(f"{ADMIN}/{notice_id}/end", headers=headers("admin"))
    assert close.status_code == 200
    assert revision(ends) == approval_version + 1
    with service_engine.connect() as db:
        actions = db.execute(text("""
            SELECT action FROM public.notice_events WHERE notice_id = :id ORDER BY event_id
        """), {"id": notice_id}).scalars().all()
        assert actions == ["create", "approve", "end"]


def test_postgres_w93_notice_publication_audit_and_geometry_update(client, notice_db):
    service_engine, _, actors, festival_id, now, headers = notice_db
    public = f"/api/v1/festivals/{festival_id}/notices"
    effective_to = now + timedelta(hours=2)
    source_time = now - timedelta(hours=2)
    target = {
        "kind": "subway_station", "id": "SA01", "id_system": "tmap_station",
        "name": "합성 시험역", "line": "5호선", "lat": 37.527098, "lng": 126.932901,
    }
    payload = {
        "festival_id": festival_id, "type": "no_stop", "title": "합성 무정차 시험",
        "content": "합성 공지입니다.", "source_url": "https://example.test/official",
        "effective_from": (now - timedelta(hours=1)).isoformat(), "effective_to": effective_to.isoformat(),
        "targets": [target], "source_published_at": source_time.isoformat(),
    }

    def revision(at=None):
        version = postgres_store.snapshot(festival_id, at).version
        return 0 if version == "none" else int(version.removeprefix("cv"))

    def transitions(notice_id):
        with service_engine.connect() as db:
            return db.execute(text("""
                SELECT change_id, effective_at FROM public.notice_control_changes
                WHERE notice_id = :id ORDER BY change_id
            """), {"id": notice_id}).all()

    previous_revision = revision()
    registered = client.post(ADMIN, json=payload, headers=headers("operator"))
    assert registered.status_code == 201 and "X-Mock" not in registered.headers
    created = registered.json()
    assert created["approval_status"] == "pending"
    assert created["targets"] == [target]
    assert created["source_published_at"] == source_time.isoformat()
    assert created["verification"] == {"status": "verified", "missing": []}
    notice_id = created["notice_id"]
    url = f"{ADMIN}/{notice_id}"
    assert transitions(notice_id) == [] and revision() == previous_revision
    assert client.get(public, params={"active_only": False}).json()["items"] == []

    approved = client.post(url + "/review", json={"decision": "approve"}, headers=headers("admin"))
    assert approved.status_code == 200
    assert approved.json()["control_version"] == f"cv{previous_revision + 1}"
    (item,) = client.get(public).json()["items"]
    assert item["notice_id"] == notice_id
    assert item["targets"] == [target] and item["verification"] == created["verification"]
    assert datetime.fromisoformat(item["source_published_at"]) == source_time
    with service_engine.connect() as db:
        row = db.execute(text("""
            SELECT geometry, published_at, approval_status FROM public.official_notices WHERE notice_id = :id
        """), {"id": notice_id}).one()
    assert row.approval_status == "approved"
    assert now <= row.published_at == datetime.fromisoformat(item["published_at"])
    assert row.geometry == {
        "format": "notice_targets_v1", "targets": [target], "source_published_at": source_time.isoformat(),
    }
    approved_transitions = transitions(notice_id)
    assert len(approved_transitions) == 2
    assert row.published_at <= approved_transitions[0].effective_at < effective_to
    assert approved_transitions[1].effective_at == effective_to
    assert revision(effective_to) == previous_revision + 2

    changed_target = {**target, "name": "수정한 합성 시험역"}
    changed = client.patch(url, json={"targets": [changed_target]}, headers=headers("operator"))
    assert changed.status_code == 200
    assert changed.json()["approval_status"] == "pending"
    assert changed.json()["targets"] == [changed_target]
    assert changed.json()["source_published_at"] == source_time.isoformat()
    assert client.get(public, params={"active_only": False}).json()["items"] == []
    updated_transitions = transitions(notice_id)
    assert len(updated_transitions) == 2 and updated_transitions[0] == approved_transitions[0]
    assert approved_transitions[0].effective_at < updated_transitions[1].effective_at < effective_to
    assert updated_transitions[1].change_id > approved_transitions[1].change_id
    assert revision() == revision(effective_to) == previous_revision + 2

    changed_time = source_time + timedelta(minutes=1)
    changed = client.patch(url, json={"source_published_at": changed_time.isoformat()}, headers=headers("operator"))
    assert changed.status_code == 200
    assert changed.json()["targets"] == [changed_target]
    assert changed.json()["source_published_at"] == changed_time.isoformat()
    assert transitions(notice_id) == updated_transitions

    response = client.post(url + "/review", json={"decision": "approve"}, headers=headers("admin"))
    assert response.status_code == 200 and response.json()["control_version"] == f"cv{previous_revision + 3}"
    assert revision(effective_to) == previous_revision + 4
    (item,) = client.get(public).json()["items"]
    assert item["targets"] == [changed_target]
    assert datetime.fromisoformat(item["source_published_at"]) == changed_time
    with service_engine.connect() as db:
        events = db.execute(text("""
            SELECT action, actor, before_value, after_value FROM public.notice_events
            WHERE notice_id = :id ORDER BY event_id
        """), {"id": notice_id}).all()
        geometry = db.scalar(text("""
            SELECT geometry FROM public.official_notices WHERE notice_id = :id
        """), {"id": notice_id})
    assert [event.action for event in events] == ["create", "approve", "update", "update", "approve"]
    assert [event.actor for event in events] == [
        actors["operator"], actors["admin"], actors["operator"], actors["operator"], actors["admin"],
    ]
    create, approve, target_update, time_update, reapprove = events
    assert create.before_value is None and create.after_value["geometry"] == row.geometry
    assert approve.before_value["published_at"] is None and approve.after_value["geometry"] == row.geometry
    assert target_update.before_value["geometry"] == row.geometry
    assert target_update.after_value["geometry"] == {**row.geometry, "targets": [changed_target]}
    assert target_update.after_value["published_at"] is None
    assert time_update.before_value["geometry"] == target_update.after_value["geometry"]
    assert time_update.after_value["geometry"] == {**time_update.before_value["geometry"],
                                                   "source_published_at": changed_time.isoformat()}
    assert reapprove.before_value["geometry"] == reapprove.after_value["geometry"] == geometry


def test_postgres_w93_legacy_geometry_and_public_visibility(client, notice_db):
    service_engine, _, _, festival_id, now, headers = notice_db
    public = f"/api/v1/festivals/{festival_id}/notices"
    legacy_line = {"type": "LineString", "coordinates": [[126.93, 37.52], [126.94, 37.52]]}
    lookalike = {
        "format": "notice_targets_v2", "source_published_at": now.isoformat(),
        "targets": [{"kind": "road_segment", "name": "구형 구간"}],
    }
    legacy_ids = {}
    with service_engine.begin() as db:
        for label, starts, ends, status, geometry in (
            ("null", None, None, "approved", None),
            ("line", now - timedelta(hours=1), now + timedelta(hours=1), "approved", legacy_line),
            ("other_version", now - timedelta(hours=1), now + timedelta(hours=1), "approved", lookalike),
            ("malformed", now - timedelta(hours=1), now + timedelta(hours=1), "approved",
             {**lookalike, "format": "notice_targets_v1", "source_published_at": 1800000000}),
            ("future", now + timedelta(hours=1), now + timedelta(hours=2), "approved", None),
            ("ended", now - timedelta(hours=2), now - timedelta(hours=1), "approved", None),
            ("pending", now - timedelta(hours=1), now + timedelta(hours=1), "pending", None),
        ):
            legacy_ids[label] = notice_id = "ntc_" + uuid4().hex[:20]
            db.execute(text("""
                INSERT INTO public.official_notices
                  (notice_id, festival_id, source_id, type, title, content, source_url, effective_from,
                   effective_to, approval_status, geometry)
                VALUES (:id, :festival, 'admin_manual', 'road_closure', :title, '합성 공지', :source_url,
                        :starts, :ends, :status, CAST(:geometry AS jsonb))
            """), {
                "id": notice_id, "festival": festival_id, "title": label, "starts": starts, "ends": ends,
                "status": status, "geometry": json.dumps(geometry) if geometry is not None else None,
                "source_url": None if label == "null" else "https://example.test/legacy",
            })
    active = client.get(public, params={"type": "road_closure"}).json()
    assert active["status"] == "ok"
    assert {item["notice_id"] for item in active["items"]} == {
        legacy_ids["null"], legacy_ids["line"], legacy_ids["other_version"], legacy_ids["malformed"],
    }
    for item in active["items"]:
        assert item["targets"] == [] and item["source_published_at"] is None
        missing = ["targets", "source_published_at"]
        if item["notice_id"] == legacy_ids["null"]:
            missing += ["effective_from", "effective_to", "source_url"]
        assert item["verification"] == {"status": "unverified", "missing": missing}
    listed = client.get(public, params={"active_only": False}).json()["items"]
    assert {item["notice_id"] for item in listed} == set(legacy_ids.values()) - {legacy_ids["pending"]}

    line_id = legacy_ids["line"]
    updated = client.patch(f"{ADMIN}/{line_id}", json={"title": "수정한 합성 공지"}, headers=headers("operator"))
    assert updated.status_code == 200
    assert updated.json()["targets"] == [] and updated.json()["source_published_at"] is None
    with service_engine.connect() as db:
        assert db.scalar(text("SELECT geometry FROM public.official_notices WHERE notice_id = :id"),
                         {"id": line_id}) == legacy_line
