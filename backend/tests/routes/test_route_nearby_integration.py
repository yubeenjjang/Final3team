"""Offline A04/A05 and five-preference tests for festival-side CityData."""

import asyncio
from copy import deepcopy
from datetime import datetime
from types import SimpleNamespace as NS

import pytest

from api.providers.route_base import KST
from api.services import metro_map, route_comparison, route_nearby_crowd, seoul_crowd
from api.services.metro_station_access import load_stations
from .test_p9_real_routes import routes, _BODY, _RETURN, _VISIT, _TOKEN


@pytest.fixture
def nearby(routes, monkeypatch):
    # The provider, areas and readings are local fixtures. Keep the real station matcher.
    monkeypatch.setenv("CROWD_PROVIDER", "real")
    lookup = {row["station_id"]: row for row in load_stations()}
    stations = [lookup["0317"], lookup["0318"]]
    state = NS(levels=["붐빔", "여유"], calls=[], v2_calls=[])
    original = routes.tmap.query

    def query(request):
        result = original(request)
        first = result.candidates[0]
        for i in range(2):
            candidate = deepcopy(first)
            stops = stations if i == 0 else stations[::-1]
            candidate.update(candidate_id=f"c{i + 1}", duration_min=20 + i, walk_m=400 - i * 100,
                             transfers=i, legs=[{"mode": "subway", "line": "3호선", "duration_min": 20 + i,
                             "stops": [{"name": s["name"], "lat": s["lat"], "lng": s["lng"]} for s in stops],
                             "path": [[s["lat"], s["lng"]] for s in stops]}])
            if i:
                result.candidates.append(candidate)
            else:
                result.candidates[0] = candidate
        return result

    def mapping(point, _):
        code = "0" if point["lng"] == stations[0]["lng"] else "1"
        return (NS(code=code, name=code),), 0, None

    async def get_area(area):
        state.calls.append(area.code)
        level = state.levels[int(area.code)]
        if level is None:
            return None
        return NS(status="ok", data=NS(observed_at=datetime.now(KST), congest_level=level,
                                      population_min=1, population_max=2))

    async def v2(*args, **kwargs):
        state.v2_calls.append(True)
        return {"score_version": "crowd-v2", "observation_decision": {"scope": "observed_segments", "candidate_id": "c1",
                                         "costs": {}, "message": "기존 관측 판정"}}

    monkeypatch.setattr(routes.tmap, "query", query)
    monkeypatch.setattr(routes.service, "_collect_crowd_v2", v2)
    monkeypatch.setattr(metro_map, "_map_area", mapping)
    # Startup now prewarms official area mappings even without a BIS bundle.
    # The fixture's synthetic mapping must use its own cache.
    monkeypatch.setattr(route_nearby_crowd, "_AREA_MAP_CACHE", {})
    # This fixture supplies only transit geometry; real walk checks have their own offline tests.
    monkeypatch.setattr(route_nearby_crowd, "has_verified_festival_walk", lambda *args: True)
    monkeypatch.setattr(route_nearby_crowd, "festival_walk_failure", lambda *args: None)
    monkeypatch.setattr(seoul_crowd, "get_service", lambda: NS(get_area=get_area))
    return state


@pytest.mark.parametrize("path,expected,role", [(_RETURN, "c2", "board"), (_VISIT, "c1", "alight")])
def test_nearby_submit_and_authorized_poll(routes, nearby, path, expected, role):
    body = {**_BODY, "route_preference": "less_crowded"}
    if path == _VISIT:
        body["origin"] = body.pop("destination")
    response = routes.client.post(path, json=body)
    assert response.status_code == 200
    ready = response.json()
    assert ready["nearby_crowd_decision"]["status"] == "recommended"
    assert ready["nearby_crowd_decision"]["evaluations"][0]["facility"]["role"] == role
    assert ready["route_recommendations"]["less_crowded"]["candidate_id"] == expected
    assert len(ready["route_recommendations"]) == 5
    assert nearby.v2_calls == []
    if path == _RETURN:
        assert ready.get("crowd_status") is None
        assert ready.get("crowd_comparison_status") is None
        assert ready.get("score_version") is None
        polled = routes.client.get(f"{path}/{ready['route_request_id']}", headers={_TOKEN: response.headers[_TOKEN]})
    else:
        # Synchronous visit has no access token. Replay the same idempotent request.
        polled = routes.client.post(path, json=body)
    assert polled.json()["route_recommendations"] == ready["route_recommendations"]
    assert len(routes.tmap.queries) == 1 and routes.quota.calls == ["tmap"]
    assert sorted(nearby.calls) == ["0", "1"]


@pytest.mark.parametrize("case", ["tied", "missing", "failure", "timeout"])
def test_general_route_survives_without_v2_promotion(routes, nearby, monkeypatch, case):
    if case == "tied":
        nearby.levels = ["보통", "보통"]
    elif case == "missing":
        nearby.levels[1] = None
    else:
        async def fail(*args, **kwargs):
            if case == "timeout":
                await asyncio.sleep(10)
            raise RuntimeError("fixture")

        monkeypatch.setattr(route_nearby_crowd, "compare_facility_first", fail)
        monkeypatch.setattr("api.services.route_station_population.DEFAULT_COLLECTION_TIMEOUT_S", 0.1)
    response = routes.client.post(_RETURN, json=_BODY)
    assert response.status_code == 200
    ready = response.json()
    assert ready["route_status"] == "ready" and len(ready["route_candidates"]) == 2
    assert ready.get("observation_decision") is None
    assert nearby.v2_calls == []
    expected_cid = {"tied": "c1", "missing": "c2"}.get(case)
    assert ready["route_recommendations"]["less_crowded"]["candidate_id"] == expected_cid
    assert ready["recommended_candidate_id"] == expected_cid
    if case == "tied":
        chosen = ready["route_recommendations"]["less_crowded"]
        assert chosen["status"] == "available"
        assert chosen["crowd_advantage"] is False
        assert chosen["reason"].startswith("같은 혼잡 등급에서 전체 소요 시간이 가장 짧은 경로예요.")
        assert "과거 지하철 차내 혼잡" in chosen["reason"]
        from agents.roles.route import crowd_decision_notice
        notice = crowd_decision_notice(ready)
        assert "1번 경로의 전체 소요 시간이 가장 짧아요" in notice
        assert "과거 지하철 차내 혼잡" in notice
    assert ready["nearby_crowd_decision"]["reason"] == {
        "tied": "same_level_shorter_route", "missing": "historical_subway_onboard",
        "failure": "nearby_lookup_failed", "timeout": "nearby_timeout"}[case]
    if case in {"failure", "timeout"}:
        diagnostics = ready["nearby_crowd_decision"]["diagnostics"]
        assert diagnostics["candidate_count"] == 2
        assert diagnostics["internal_error_code"] == ready["nearby_crowd_decision"]["reason"].upper()
        assert ready["nearby_crowd_decision"]["timing_ms"]["total"] >= 0
    assert len(routes.tmap.queries) == 1


def test_four_preferences_and_v2_unchanged(monkeypatch):
    candidates = [dict(candidate_id="a", duration_min=20, walk_m=200, transfers=0),
                  dict(candidate_id="b", duration_min=22, walk_m=100, transfers=1)]
    monkeypatch.setattr(route_comparison, "rank_accessible_candidates", lambda rows: [
        dict(rows[0], accessible_status="verified")])
    body = dict(route_status="ready", route_candidates=candidates, crowd_comparison_status="compared",
                observation_decision=dict(scope="observed_segments", candidate_id="a"),
                crowd_decision={"selected_candidate_id": "a"})
    baseline = asyncio.run(route_comparison.attach_recommendations(body))
    for status, code in [("recommended", "b"), ("recommended", "absent"), ("tied", "b"), ("insufficient", None)]:
        decision = dict(status=status, recommended_candidate_id=code, crowd_advantage=status == "recommended")
        result = asyncio.run(route_comparison.attach_recommendations(dict(body, nearby_crowd_decision=decision)))
        for name in ("fastest", "min_walk", "fewest_transfers", "accessible"):
            assert result["route_recommendations"][name] == baseline["route_recommendations"][name]
        for name in ("route_candidates", "crowd_decision", "observation_decision", "crowd_comparison_status"):
            assert result[name] == baseline[name]
        expected = "b" if status == "recommended" and code == "b" else None
        assert result["route_recommendations"]["less_crowded"]["candidate_id"] == expected


def test_cached_decision_loses_advantage_when_observation_expires():
    from datetime import timedelta

    now = datetime.now(KST)
    evidence = [{"candidate_id": code, "facility": {"mode": "bus", "facility_id": code},
                 "area_code": code, "duration_min": 20, "level": level,
                 "observed_at": (now - timedelta(minutes=minutes)).isoformat()}
                for code, minutes, level in [("a", 46, "여유"), ("b", 1, "보통")]]
    decision = {"status": "recommended", "crowd_advantage": True, "evaluations": evidence,
                "recommended_candidate_id": "a", "fastest_min": 20}
    result = route_nearby_crowd.recheck_freshness(decision)
    assert result["status"] == "insufficient" and result["recommended_candidate_id"] is None
    assert evidence[0]["level"] == "여유"


def test_kakao_accepted_cannot_start_nearby_work(monkeypatch):
    from api.services import real_routes

    monkeypatch.setenv("CROWD_PROVIDER", "real")
    record = NS(run_id=None, festival=NS(region_code="SEOUL"), accepted=True)
    decision = asyncio.run(real_routes._nearby_decision(record, NS(provider="kakao"), asyncio.Semaphore(1)))
    assert decision["reason"] == "insufficient_sync_time"


def test_nearby_skips_v2(routes, nearby, monkeypatch):
    from api.services import real_routes

    order = []
    original = real_routes._nearby_decision
    original_v2 = routes.service._collect_crowd_v2

    async def measured(*args, **kwargs):
        order.append("nearby")
        return await original(*args, **kwargs)

    async def v2(*args, **kwargs):
        order.append("v2")
        return await original_v2(*args, **kwargs)

    monkeypatch.setattr(real_routes, "_nearby_decision", measured)
    monkeypatch.setattr(routes.service, "_collect_crowd_v2", v2)
    assert routes.client.post(_RETURN, json=_BODY).status_code == 200
    assert order == ["nearby"]


def test_stored_decision_expiry_withholds_recommendation():
    from datetime import timedelta

    now = datetime.now(KST)
    decision = {"status": "recommended", "crowd_advantage": True,
                "recommended_candidate_id": "c1", "fastest_min": 20,
                "evaluations": [], "source": "서울시 실시간 도시데이터",
                "decided_at": (now - timedelta(minutes=2)).isoformat(),
                "valid_until": (now - timedelta(minutes=1)).isoformat()}
    checked = route_nearby_crowd.recheck_freshness(decision)
    assert checked["status"] == "insufficient"
    assert checked["recommended_candidate_id"] is None
    assert checked["reason"] == "decision_expired"


@pytest.mark.parametrize("mixed_walk", [False, True])
def test_db_evidence_survives_new_service(routes, nearby, monkeypatch, mixed_walk):
    import json
    from api.services import real_routes

    response = routes.client.post(_RETURN, json=_BODY)
    assert response.status_code == 200
    route_id = response.json()["route_request_id"]
    record = routes.service._records[route_id]

    class Store:
        saved = None

        def finish(self, route_id, now, route_key, **kwargs):
            self.saved = kwargs["result"]

        def lookup(self, direction, route_id, token, now):
            return ({"status": "ready", "completed_at": now, "started_at": now,
                     "submitted_at": now, "error_detail": None,
                     "festival_id": record.festival_id, "route_preference": "less_crowded",
                     "origin_type": "festival", "destination_type": "place",
                     "festival_lat": record.festival.lat, "festival_lng": record.festival.lng,
                     "travel_mode": "transit", "constraints": {}, "region_code": "SEOUL"},
                    {"queried_at": datetime.fromisoformat(self.saved["queried_at"].isoformat()),
                     "candidates": json.loads(self.saved["candidates"]),
                     "evidence": json.loads(self.saved["evidence"]), "purged_at": None})

    store = Store()
    routes.service._store = store
    if mixed_walk:
        from copy import deepcopy
        record.cached.original_result = deepcopy(record.cached.result)
        record.cached.result.candidates[1]["legs"].insert(
            0, {"mode": "walk", "duration_min": 1, "source": "kakao_walk"})
        record.cached.result.candidates[1]["duration_min"] += 1
        record.cached.nearby_by_id[route_id] = record.nearby_crowd_decision
        routes.service._db_match_results[route_id] = record.cached
    routes.service._persist_result(record, record.cached)
    saved_decision = json.loads(store.saved["evidence"])["nearby_crowd_decision"]
    if mixed_walk:
        assert saved_decision is None
        saved = json.loads(store.saved["candidates"])
        assert saved[1]["duration_min"] == record.cached.original_result.candidates[1]["duration_min"]
        monkeypatch.setattr(routes.service, "_control_snapshot", lambda _: record.control)
        _, live = routes.service._db_status("return", route_id, record.access_token)
        assert live["nearby_crowd_decision"]["recommended_candidate_id"] == "c2"
    else:
        assert saved_decision["status"] == "recommended"
    monkeypatch.setenv("ROUTE_KEY_SECRET", "offline-test-secret")
    other = real_routes.RealRouteService(store=store, controls=routes.service._controls)
    monkeypatch.setattr(other, "_control_snapshot", lambda _: record.control)
    failure, replay = other._db_status("return", route_id, record.access_token)
    assert failure is None
    if mixed_walk:
        assert "nearby_crowd_decision" not in replay
    else:
        assert replay["nearby_crowd_decision"]["recommended_candidate_id"] == "c2"


@pytest.mark.parametrize("direction", ["visit", "return"])
def test_step05_j_mock_timeout_preserves_diagnostics(monkeypatch, direction):
    from api.services import real_routes
    from api.services import route_station_population
    monkeypatch.setenv("CROWD_PROVIDER", "real")
    monkeypatch.setattr(real_routes, "_PUBLIC_CROWD_PRELOAD_READY", True)
    monkeypatch.setattr(route_station_population, "DEFAULT_COLLECTION_TIMEOUT_S", 0.02)
    async def slow(*args, **kwargs):
        progress = kwargs["diagnostics"]
        progress.update(stage="citydata", facility_count=2, mapped_count=2,
                        area_count=2, timing_ms={"discovery": 1.0, "mapping": 2.0})
        await asyncio.sleep(1)
    monkeypatch.setattr(route_nearby_crowd, "compare_facility_first", slow)

    async def run():
        loop = asyncio.get_running_loop()
        record = NS(run_id=None, festival=NS(region_code="SEOUL", lat=37.5, lng=127.0),
                    accepted=False, deadline=loop.time() + 2,
                    sync_deadline=loop.time() + 1.2, direction=direction)
        source = NS(provider="kakao", candidates=[{"candidate_id": "c1", "legs": []}])
        return await real_routes._nearby_decision(record, source, asyncio.Semaphore(1))
    decision = asyncio.run(run())
    assert decision["reason"] == "nearby_timeout"
    assert decision["timing_ms"]["discovery"] == 1.0
    assert decision["timing_ms"]["mapping"] == 2.0
    assert decision["diagnostics"]["stage"] == "citydata"
    assert decision["diagnostics"]["candidate_count"] == 1
    assert decision["diagnostics"]["internal_error_code"] == "NEARBY_TIMEOUT"


def test_nearby_bus_catalog_reuses_step49_loader(monkeypatch):
    from api.services import real_routes, route_step49_kakao_adapter
    catalog = object()
    seen = []
    def resolve(folder):
        seen.append(folder)
        return catalog
    monkeypatch.setattr(route_step49_kakao_adapter, "resolve_bis_catalog", resolve)
    monkeypatch.setenv("ROUTE_TOPIS_ROAD_DATA_DIR", "/fixture/road_source")
    assert real_routes._bus_catalog_if_available() is catalog
    assert seen == ["/fixture/road_source"]

@pytest.mark.parametrize("inner_level,expected", [("여유", "보통"), (None, None), ("stale", None)])
def test_tmap_zero_kakao_gwanghwamun_overlap(routes, monkeypatch, tmp_path, inner_level, expected):
    from datetime import timedelta

    from api.providers.quota import QuotaGuard
    from api.services import real_routes

    monkeypatch.setenv("ROUTE_TMAP_DAILY_LIMIT", "0")
    monkeypatch.setenv("ROUTE_QUOTA_FILE", str(tmp_path / "quota.json"))
    monkeypatch.setenv("CROWD_PROVIDER", "real")
    quota = QuotaGuard(now=lambda: routes.clock.now)
    monkeypatch.setattr(routes.service, "_quota", quota)
    monkeypatch.setattr(real_routes, "_PUBLIC_CROWD_PRELOAD_READY", True)

    stations = {station["station_id"]: station for station in load_stations()}
    board, alight = [stations[station_id] for station_id in ("2534", "2527")]
    points = [[station["lat"], station["lng"]] for station in (board, alight)]
    original = routes.kakao.query

    def query(request):
        result = original(request)
        result.candidates[0]["legs"] = [
            {"mode": "walk", "duration_min": 2, "path": [list(request.origin), points[0]]},
            {"mode": "subway", "duration_min": 12, "line": "5호선", "path": points,
             "stops": [{"name": station["name"]} for station in (board, alight)]},
            {"mode": "walk", "duration_min": 2, "path": [points[-1], list(request.destination)]},
        ]
        return result

    calls = []

    async def get_area(area):
        calls.append(area.code)
        level = inner_level if area.code == "POI088" else "보통"
        if level is None:
            return None
        observed_at = datetime.now(KST) - timedelta(minutes=46 if level == "stale" else 0)
        return NS(status="ok", area_code=area.code,
                  data=NS(observed_at=observed_at, congest_level="여유" if level == "stale" else level,
                          population_min=1, population_max=2))

    monkeypatch.setattr(routes.kakao, "query", query)
    monkeypatch.setattr(seoul_crowd, "get_service", lambda: NS(get_area=get_area))
    response = routes.client.post(_RETURN, json=_BODY)

    assert response.status_code == 200
    body = response.json()
    assert body["provider"] == "kakao"
    assert not routes.tmap.queries
    assert quota.status()["tmap"] == {"used": 0, "limit": 0}
    assert quota.status()["kakao"]["used"] == 1
    assert calls.count("POI009") == calls.count("POI088") == 1
    decision = body["nearby_crowd_decision"]
    row = decision["evaluations"][0]
    assert row["facility"]["facility_id"] == "2534"
    assert row["level"] == expected
    assert decision["recommended_candidate_id"] is None
    if expected is not None:
        assert row["area_codes"] == ["POI009", "POI088"]
        assert row["observed_at"]
        assert row["reason"] == "observed"
        assert decision["diagnostics"]["observed_count"] >= 1
