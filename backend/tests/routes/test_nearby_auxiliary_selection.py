"""Offline scope and connection checks for facility-side auxiliary evidence."""
from datetime import datetime
from types import SimpleNamespace as NS

import pytest

from api.providers.route_base import KST
from api.services import route_nearby_crowd as engine

pytestmark = pytest.mark.anyio
NOW = datetime(2026, 12, 21, 12, tzinfo=KST)
FESTIVAL = (37.5, 127.0)
HOME = (37.51, 127.01)


@pytest.fixture
def anyio_backend():
    return "asyncio"


def route(cid, lat, *, connected=True):
    legs = ([{"mode": "walk", "duration_min": 2,
              "path": [list(FESTIVAL), [lat, 127.0]]}] if connected else [])
    legs.append({"mode": "subway", "duration_min": 18,
                 "path": [[lat, 127.0], list(HOME)]})
    return {"candidate_id": cid, "duration_min": 20 if cid == "a" else 22, "legs": legs}


@pytest.fixture
def unmapped(monkeypatch):
    facilities = {
        "a": {"facility_id": "a", "lat": 37.501, "lng": 127.0, "mode": "subway", "status": "identified"},
        "b": {"facility_id": "b", "lat": 37.502, "lng": 127.0, "mode": "subway", "status": "identified"},
    }
    monkeypatch.setattr(engine, "nearby_facilities", lambda *_: {
        "subway": list(facilities.values()), "bus": []})
    monkeypatch.setattr(engine, "identify_facility", lambda candidate, *_: facilities[candidate["candidate_id"]])
    monkeypatch.setattr(engine, "_map_facilities", lambda points: [([], None, "outside_area") for _ in points])
    monkeypatch.setattr(engine.seoul_crowd, "uses_real_crowd", lambda: False)
    return facilities


def evidence(sdot=None, subway=None):
    return {"status": "evaluated", "connected_ids": ["a", "b"],
            "sdot": {"candidate_id": sdot, "compared_ids": ["a", "b"] if sdot else []},
            "subway": {"candidate_id": subway, "compared_ids": ["a", "b"] if subway else []}}


def test_transfer_boarding_times_require_explicit_matching_timestamps():
    first = {"mode": "subway", "duration_min": 10, "boarding_at": NOW.isoformat()}
    transfer = {"mode": "subway", "duration_min": 12,
                "boarding_at": NOW.replace(minute=10).isoformat()}
    candidate = {"legs": [first, transfer]}
    assert engine._boarding_times_verified(candidate, NOW)
    transfer["boarding_at"] = NOW.isoformat()
    assert not engine._boarding_times_verified(candidate, NOW)
    transfer.pop("boarding_at")
    assert not engine._boarding_times_verified(candidate, NOW)


def test_estimated_boarding_time_slot_invariance_and_boundaries():
    # 12:00 + 10m walk = 12:10..12:15 (within 12:00-12:30 slot) -> allowed
    safe = {"legs": [{"mode": "walk", "duration_min": 10}, {"mode": "subway", "duration_min": 15}]}
    assert engine._boarding_times_verified(safe, NOW, allow_estimated=True) == "estimated"
    # 12:00 + 27m walk = 12:27..12:32 (crosses 12:30 slot boundary) -> rejected
    boundary = {"legs": [{"mode": "walk", "duration_min": 27}, {"mode": "subway", "duration_min": 15}]}
    assert engine._boarding_times_verified(boundary, NOW, allow_estimated=True) is None
    # Missing preceding leg duration -> rejected
    missing_dur = {"legs": [{"mode": "walk", "duration_min": None}, {"mode": "subway", "duration_min": 15}]}
    assert engine._boarding_times_verified(missing_dur, NOW, allow_estimated=True) is None


@pytest.mark.asyncio
async def test_mostly_congested_boundary_dedup_and_6_state_messages():
    from api.services.route_comparison import attach_recommendations
    from agents.roles.route import crowd_decision_notice

    cands = [
        {"candidate_id": "c1", "duration_min": 30, "transfers": 0, "walk_m": 200},
        {"candidate_id": "c2", "duration_min": 32, "transfers": 0, "walk_m": 220},
    ]
    base = {"route_status": "ready", "direction": "return", "coverage": "seoul", "is_mock": False, "route_candidates": cands}

    # 1. Valid quiet/lower-crowd route takes priority even when mostly_congested=True
    from datetime import datetime
    from api.providers.route_base import KST
    fresh = datetime.now(KST).isoformat()
    rec_body = await attach_recommendations({
        **base,
        "nearby_crowd_decision": {
            "status": "recommended", "reason": "lowest_level_then_duration",
            "selection_basis": "lower_crowd_level", "crowd_advantage": True,
            "recommended_candidate_id": "c2", "mostly_congested": True,
            "evaluations": [{"candidate_id": "c2", "level": "보통", "observed_at": fresh}],
        },
    })
    assert rec_body["route_recommendations"]["less_crowded"]["candidate_id"] == "c2"
    assert "혼잡 적음" in crowd_decision_notice(rec_body)

    # 2. A specific hold reason takes precedence over the area-wide summary.
    mc_body = await attach_recommendations({
        **base,
        "nearby_crowd_decision": {
            "status": "insufficient", "reason": "insufficient_connected_facilities",
            "recommended_candidate_id": None, "mostly_congested": True,
            "observed_area_count": 10, "congested_area_ratio": 0.70, "evaluations": [],
        },
    })
    assert mc_body["route_recommendations"]["less_crowded"]["reason"] == (
        "실제로 도보·대중교통이 연결된 비교 경로가 부족해요."
    )
    assert crowd_decision_notice(mc_body) == "주변이 대부분 혼잡해요."

    # 3. Withheld + <70% or <2 areas -> differentiated message
    ins_body = await attach_recommendations({
        **base,
        "nearby_crowd_decision": {
            "status": "insufficient", "reason": "insufficient_connected_facilities",
            "recommended_candidate_id": None, "observed_area_count": 1, "evaluations": [],
        },
    })
    assert ins_body["route_recommendations"]["less_crowded"]["reason"] == "실제로 도보·대중교통이 연결된 비교 경로가 부족해요."
    assert crowd_decision_notice(ins_body) == "혼잡 정보를 확인하기 어려워요."

    # 3b. Conflicting auxiliary evidence & quieter detour
    conf_body = await attach_recommendations({
        **base,
        "nearby_crowd_decision": {
            "status": "insufficient", "reason": "conflicting_auxiliary_evidence",
            "recommended_candidate_id": None, "evaluations": [],
        },
    })
    assert conf_body["route_recommendations"]["less_crowded"]["reason"] == "주변 인파와 지하철 혼잡 정보가 서로 달라 추천하기 어려워요."

    detour_body = await attach_recommendations({
        **base,
        "nearby_crowd_decision": {
            "status": "insufficient", "reason": "insufficient_connected_facilities",
            "recommended_candidate_id": None,
            "evaluations": [{"candidate_id": "c2", "reason": "detour_exceeded", "level": "여유"}],
        },
    })
    assert detour_body["route_recommendations"]["less_crowded"]["reason"] == "혼잡도가 낮은 경로가 있지만 이동 시간이 길어 추천하기 어려워요."

    # 4. Tied -> "혼잡도 차이가 크지 않아요."
    tied_body = await attach_recommendations({
        **base,
        "nearby_crowd_decision": {
            "status": "tied", "reason": "same_level_same_duration",
            "recommended_candidate_id": "c1", "evaluations": [],
        },
    })
    assert tied_body["route_recommendations"]["less_crowded"]["reason"] == "혼잡도 차이가 크지 않아요."
    assert crowd_decision_notice(tied_body) == "혼잡도 차이가 크지 않아요."


def test_kakao_client_search_address_validation_and_ambiguity(monkeypatch):
    from api.providers.kakao import KakaoClient
    from api.providers.route_base import ProviderError

    monkeypatch.setenv("KAKAO_REST_API_KEY", "test-key")
    client = KakaoClient()

    def stub(docs):
        monkeypatch.setattr(client, "_request_json", lambda *a, **k: (200, {"documents": docs}))

    # 1. Region-omitted single road/jibun address -> accepted
    stub([{"y": "37.511", "x": "127.098", "address_name": "서울 송파구 잠실동 40-1",
           "road_address": {"address_name": "서울 송파구 올림픽로 240"}}])
    assert client.search_address("올림픽로   240") == (37.511, 127.098)

    # 2. Region-omitted multiple distinct candidates -> ambiguous_address (never auto-pick)
    stub([
        {"y": "37.500", "x": "127.036", "address_name": "서울 강남구 역삼동 1"},
        {"y": "35.100", "x": "129.036", "address_name": "부산 동구 초량동 1"},
    ])
    with pytest.raises(ProviderError) as exc:
        client.search_address("중앙대로 1")
    assert exc.value.kind == "ambiguous_address"

    # 3. Region-specified matching -> accepted
    stub([{"y": "37.511", "x": "127.098", "address_name": "서울 송파구 잠실동 40-1"}])
    assert client.search_address("서울 송파구 잠실동 40-1") == (37.511, 127.098)

    # 4. Region-specified mismatch -> no_result
    stub([{"y": "35.100", "x": "129.036", "address_name": "부산 해운대구 우동 1"}])
    with pytest.raises(ProviderError) as exc:
        client.search_address("서울 송파구 잠실동 40-1")
    assert exc.value.kind == "no_result"

    # 5. Empty documents -> no_result
    stub([])
    with pytest.raises(ProviderError) as exc:
        client.search_address("없는주소 999")
    assert exc.value.kind == "no_result"

    # 6. Invalid coordinates -> temporary
    stub([{"y": "not-a-float", "x": "127.098", "address_name": "서울 송파구 잠실동 40-1"}])
    with pytest.raises(ProviderError) as exc:
        client.search_address("올림픽로 240")
    assert exc.value.kind == "temporary"


def test_address_first_search_priority_and_non_fallback():
    from api.providers.route_base import ProviderError
    from api.services.real_routes import RealRouteService

    class Quota:
        def __init__(self): self.calls = 0
        def try_acquire(self, _p): self.calls += 1; return True

    class Kakao:
        def __init__(self, place_res, addr_res):
            self.place_res = place_res; self.addr_res = addr_res
            self.order = []
        def search_place(self, q):
            self.order.append("place")
            if isinstance(self.place_res, Exception): raise self.place_res
            return self.place_res
        def search_address(self, a):
            self.order.append("address")
            if isinstance(self.addr_res, Exception): raise self.addr_res
            return self.addr_res

    def make(kakao):
        svc = object.__new__(RealRouteService)
        svc._quota = Quota()
        svc._kakao = lambda: kakao
        return svc

    # Road address -> address first (1 call, no keyword call)
    k1 = Kakao((0, 0, ""), (37.511, 127.098))
    s1 = make(k1)
    assert s1._search_place("서울 송파구 올림픽로 240") == (37.511, 127.098, "서울 송파구 올림픽로 240")
    assert k1.order == ["address"] and s1._quota.calls == 1

    # Numbered place name -> place first (not misclassified as address)
    k2 = Kakao((37.513, 127.100, "잠실역 2번출구"), (0, 0))
    s2 = make(k2)
    assert s2._search_place("잠실역 2번출구") == (37.513, 127.100, "잠실역 2번출구")
    assert k2.order == ["place"] and s2._quota.calls == 1

    # Ambiguous address -> NO fallback to search_place
    k3 = Kakao((37.5, 127.0, "x"), ProviderError("ambiguous_address", "kakao", "복수 주소"))
    s3 = make(k3)
    with pytest.raises(ProviderError) as exc:
        s3._search_place("중앙대로 1")
    assert exc.value.kind == "ambiguous_address" and k3.order == ["address"] and s3._quota.calls == 1


def test_actual_sdot_bundle_is_discoverable_and_historical():
    directory, locations = engine.resolve_step45_dir(), engine.resolve_sdot_locations_path()
    if not directory.is_dir() or not locations.is_file():
        pytest.skip("external S-DoT bundle not mounted")
    audit = engine.audit_sdot_bundle(directory, locations)
    assert audit["matched_location_sensors"] == 110
    assert audit["missing_hours_count"] == 161
    assert max(row["sensor_time_max"] for row in audit["files"]) < NOW.strftime("%Y-%m-%d_%H:%M:%S")


@pytest.mark.parametrize("signal,basis", [
    (evidence(sdot="b"), "historical_sdot_facility_point"),
    (evidence(subway="b"), "historical_subway_onboard"),
])
async def test_official_unobserved_with_auxiliary_choice(unmapped, monkeypatch, signal, basis):
    monkeypatch.setattr(engine, "_auxiliary_evidence", lambda *args: signal)
    result = await engine.compare_facility_first(
        [route("a", 37.501), route("b", 37.502)], "return", *FESTIVAL,
        other_endpoint=HOME, departure_at=NOW)
    assert result["recommended_candidate_id"] == "b"
    assert result["selection_basis"] == basis
    assert all(row["festival_walk_verified"] for row in result["evaluations"])
    assert all("unmapped_candidate" not in row for row in result["evaluations"])


async def test_conflicting_auxiliary_scopes_prioritize_festival_side(unmapped, monkeypatch):
    monkeypatch.setattr(engine, "_auxiliary_evidence", lambda *args: evidence("a", "b"))
    result = await engine.compare_facility_first(
        [route("a", 37.501), route("b", 37.502)], "return", *FESTIVAL,
        other_endpoint=HOME, departure_at=NOW)
    assert result["status"] == "recommended"
    assert result["recommended_candidate_id"] == "a"
    assert result["selection_basis"] == "historical_sdot_facility_point"
    assert result["conflicting_subway_candidate_id"] == "b"


async def test_unobserved_or_disconnected_withholds(unmapped, monkeypatch):
    monkeypatch.setattr(engine, "_auxiliary_evidence", lambda *args: evidence())
    routes = [route("a", 37.501), route("b", 37.502)]
    unknown = await engine.compare_facility_first(
        routes, "return", *FESTIVAL, other_endpoint=HOME, departure_at=NOW)
    assert unknown["status"] == "insufficient"
    disconnected = await engine.compare_facility_first(
        [route("a", 37.501, connected=False), route("b", 37.502)],
        "return", *FESTIVAL, other_endpoint=HOME, departure_at=NOW)
    assert disconnected["status"] == "insufficient"
    assert disconnected["evaluations"][0]["reason"] == "festival_walk_unverified"


async def test_all_official_congested_with_no_auxiliary_withholds(unmapped, monkeypatch):
    areas = [NS(code="a", name="A"), NS(code="b", name="B")]
    monkeypatch.setattr(engine, "_map_facilities", lambda points: [([area], 0, None) for area in areas])
    monkeypatch.setattr(engine.seoul_crowd, "uses_real_crowd", lambda: True)
    async def get_area(area):
        return NS(area_code=area.code)
    monkeypatch.setattr(engine.seoul_crowd, "get_service", lambda: NS(get_area=get_area))
    monkeypatch.setattr(engine.metro_map, "_resolved_area", lambda *args: {
        "level": "붐빔", "observed_at": NOW.isoformat(),
        "last_success_used": False, "latest_fetch_failed": False})
    monkeypatch.setattr(engine, "_auxiliary_evidence", lambda *args: evidence())
    result = await engine.compare_facility_first(
        [route("a", 37.501), route("b", 37.502)], "return", *FESTIVAL,
        other_endpoint=HOME, departure_at=NOW)
    assert result["status"] == "insufficient"
    assert result["reason"] == "all_congested"


@pytest.mark.parametrize(
    ("scenario", "expected_reason"),
    [("tmap", "insufficient_observed_facilities"), ("kakao", "all_congested"),
     ("shared_area", "same_area"), ("single", "insufficient_observed_facilities")],
)
async def test_live_crowd_hold_counts_independent_facilities(unmapped, monkeypatch, scenario, expected_reason):
    # Recreate the anonymized 12/29 outcomes at the facility/observation boundary.
    area_cases = {
        "a": NS(code="POI003", name="명동"),
        "b": NS(code="POI009", name="광화문"),
        "nested": NS(code="POI088", name="광화문광장"),
    }
    monkeypatch.setattr(engine.metro_map, "load_catalog", lambda: NS(areas=()))

    def map_facilities(points):
        return [
            ((area_cases["a"],), 0, None)
            if point["lat"] == 37.501 and scenario != "shared_area"
            else ((area_cases["b"], area_cases["nested"]), 0, "competing_areas")
            for point in points
        ]

    monkeypatch.setattr(engine, "_map_facilities", map_facilities)
    monkeypatch.setattr(engine, "_nested_overlap_codes", lambda *_: ("POI009", "POI088"))
    monkeypatch.setattr(engine.seoul_crowd, "uses_real_crowd", lambda: True)

    async def get_area(area):
        return NS(
            area_code=area.code, status="ok",
            data=NS(observed_at=NOW, congest_level="약간 붐빔", population_min=1, population_max=2),
        )

    monkeypatch.setattr(engine.seoul_crowd, "get_service", lambda: NS(get_area=get_area))

    def identify(item, *_):
        key = item["candidate_id"]
        if key.startswith("unmatched"):
            return {"status": "facility_unverified", "reason": "stop_sequence_unmatched"}
        return unmapped["a" if key == "a" else "b"]

    monkeypatch.setattr(engine, "identify_facility", identify)
    if scenario in ("tmap", "single"):
        routes = [{**route("c7", 37.502), "duration_min": 43}]
        if scenario == "tmap":
            routes.append({**route("c8", 37.502), "duration_min": 46})
        routes.extend({**route(f"unmatched{i}", 37.502), "duration_min": minutes}
                      for i, minutes in enumerate((50, 49, 48, 47, 50, 50)))
    else:
        routes = [
            {**route("a", 37.501), "duration_min": 40},
            {**route("b", 37.502), "duration_min": 39},
            {**route("walk_missing", 37.502, connected=False), "duration_min": 42},
            {**route("unmatched1", 37.502), "duration_min": 37},
            {**route("detour", 37.502), "duration_min": 49},
        ]

    result = await engine.compare_facility_first(routes, "return", *FESTIVAL, now=NOW, other_endpoint=HOME)

    assert result["reason"] == expected_reason
    assert result["status"] == "insufficient"
    assert result["recommended_candidate_id"] is None
    assert result["crowd_advantage"] is False
    verified = [row for row in result["evaluations"] if row.get("festival_walk_verified")]
    assert len(verified) == (1 if scenario == "single" else 2)
    assert len({row["facility"]["facility_id"] for row in verified}) == (1 if scenario in ("tmap", "single") else 2)


@pytest.mark.parametrize(("reason", "message"), [
    ("insufficient_observed_facilities", "혼잡도를 비교할 수 있는 서로 다른 승하차 시설이 부족해요."),
    ("same_area", "확인된 승하차 시설의 관측 구역이 겹쳐 혼잡도를 비교하기 어려워요."),
    ("all_congested", "혼잡도를 확인한 비교 경로가 모두 혼잡해요."),
    ("insufficient_connected_facilities", "실제로 도보·대중교통이 연결된 비교 경로가 부족해요."),
    ("decision_expired", "주변 실시간 혼잡 관측 정보가 부족해 비교하기 어려워요."),
    ("same_level_same_duration", "혼잡도 차이가 크지 않아요."),
    ("conflicting_auxiliary_evidence", "주변 인파와 지하철 혼잡 정보가 서로 달라 추천하기 어려워요."),
    ("insufficient_evidence", "혼잡 정보를 확인하기 어려워요."),
    (None, "주변이 대부분 혼잡해요."),
])
async def test_specific_hold_message_takes_precedence_over_mostly_congested(reason, message):
    from api.services.route_comparison import attach_recommendations

    response = await attach_recommendations({
        "route_status": "ready",
        "route_candidates": [{"candidate_id": "c1", "duration_min": 43}],
        "nearby_crowd_decision": {
            "status": "insufficient", "reason": reason, "mostly_congested": True, "evaluations": [],
        },
    })
    assert response["route_recommendations"]["less_crowded"] == {
        "status": "insufficient", "candidate_id": None, "reason": message,
    }
