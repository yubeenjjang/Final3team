"""카카오 동기 후보의 선택 조회와 검증된 BIS 버스 참고 정보 계약."""

import asyncio
from copy import deepcopy
from datetime import timedelta

import httpx2
import pytest

from api.providers.bus_crowding import read_verified_arrivals
from api.providers.bus_crowding import BusCrowdingReading
from api.providers.festival_source import FestivalSource, FestivalSourceError
from api.services import bus_crowding
from api.services.bus_route_link_map import BusRouteLinkCatalog
from tests.routes.test_p9_real_routes import FakeProvider, Routes, _BODY, _RETURN, _TOKEN, routes  # noqa: F401


CATALOG = BusRouteLinkCatalog(
    names={"100100118": "3412"}, links={},
    stops={"100100118": [(1, "111000001", 1), (2, "111000002", 2), (3, "111000003", 3)]},
    stop_locations={"111000001": (37.5, 127.0), "111000002": (37.5, 127.001),
                    "111000003": (37.5, 127.002)},
    stop_names={"111000001": "첫 정류장", "111000002": "중간 정류장", "111000003": "마지막 정류장"},
)


@pytest.fixture
def bis_catalog_folder(tmp_path):
    route_id = "100100118"
    files = {
        "bus_routes.csv": ["노선ID,노선명", f"{route_id},{CATALOG.names[route_id]}"],
        "bus_stops.csv": ["정류장ID,정류장명,좌표Y,좌표X", *(
            f"{stop_id},{CATALOG.stop_names[stop_id]},{lat},{lng}"
            for stop_id, (lat, lng) in CATALOG.stop_locations.items()
        )],
        "bus_route_links.csv": ["노선ID,링크순번,링크ID"],
        "bus_route_nodes.csv": ["노선ID,노드순번,노드ID,링크순번", *(
            f"{route_id},{order},{stop_id},{link_order}"
            for order, stop_id, link_order in CATALOG.stops[route_id]
        )],
    }
    for name, rows in files.items():
        (tmp_path / name).write_text("\n".join(rows) + "\n", encoding="utf-8")
    return tmp_path


def _submit(routes: Routes, monkeypatch, bis_catalog_folder):
    monkeypatch.setenv("BUS_CROWD_PROVIDER", "real")
    monkeypatch.setenv("ROUTE_ROAD_SOURCE_DIR", str(bis_catalog_folder))
    monkeypatch.setenv("SEOUL_BUS_LOCATION_API_KEY", "synthetic-test-key")
    routes.tmap.error = "temporary"
    original = FakeProvider.query

    def query(provider, route_query):
        result = original(provider, route_query)
        leg = result.candidates[0]["legs"][0]
        leg.update(line="3412", stops=[{"name": CATALOG.stop_names[code]}
                                        for code in ("111000001", "111000002", "111000003")],
                   path=[[37.5, 127.0], [37.5, 127.001], [37.5, 127.002]])
        other = deepcopy(result.candidates[0])
        other["candidate_id"] = "c2"
        other["legs"][0]["line"] = "999"
        result.candidates.append(other)
        return result

    monkeypatch.setattr(routes.kakao, "query", lambda route_query: query(routes.kakao, route_query))
    response = routes.client.post(_RETURN, json=_BODY)
    assert response.status_code == 200 and response.json()["provider"] == "kakao"
    return response


def test_selected_kakao_candidate_uses_token_and_verified_bus_without_route_requery(routes, monkeypatch, bis_catalog_folder):
    response = _submit(routes, monkeypatch, bis_catalog_folder)
    token = response.headers[_TOKEN]
    body = response.json()
    route_id = body["route_request_id"]
    calls = []

    async def arrivals(_client, route, board, next_stop, alight):
        calls.append((route, board, next_stop, alight))
        return BusCrowdingReading(("보통", None), routes.clock.now, route, 1, ("vehicle", None))

    async def position(route, reading):
        return {"status": "distribution", "scope": "route_running_vehicles",
                "distribution": {"여유": 2}, "observed_vehicle_count": 2, "crowding_vehicle_count": 2}

    monkeypatch.setattr(bus_crowding, "read_verified_arrivals", arrivals)
    monkeypatch.setattr(bus_crowding, "_vehicle_reference", position)
    url = f"{_RETURN}/{route_id}"
    assert routes.client.get(url, params={"candidate_id": "c1"}).status_code == 401
    assert routes.client.get(url, headers={_TOKEN: "wrong"}, params={"candidate_id": "c1"}).status_code == 403
    assert routes.client.get(url, headers={_TOKEN: token}, params={"candidate_id": "c9"}).status_code == 404
    selected = routes.client.get(url, headers={_TOKEN: token}, params={"candidate_id": "c1"})
    assert selected.status_code == 200
    evidence = selected.json()["route_candidates"][0]["mode_evidence"]["bus_crowding"]
    assert "arrivals" in evidence["legs"][0], evidence
    assert evidence["legs"][0]["arrivals"] == [{"arrival_order": 1, "crowding": "보통"}]
    assert evidence["legs"][0]["vehicle_reference"]["status"] == "distribution"
    connections = selected.json()["access_connection_points"]
    assert connections[0]["status"] == "points_verified"
    assert [point["role"] for point in connections[0]["points"]] == ["board", "alight"]
    assert all(point["walk_graph_status"] == "not_checked" for point in connections[0]["points"])
    assert calls == [("100100118", "111000001", "111000002", "111000003")]
    assert len(routes.kakao.queries) == 1
    other = routes.client.get(url, headers={_TOKEN: token}, params={"candidate_id": "c2"})
    assert other.status_code == 200
    assert other.json()["route_candidates"][0].get("mode_evidence") is None
    other_bus = other.json()["route_candidates"][1]["mode_evidence"]["bus_crowding"]
    assert other_bus["legs"][0]["reason"] == "route_name_unmatched"
    assert other.json()["access_connection_points"][0]["points"] == []
    assert len(calls) == 1
    entry = routes.service._secondary_selections[route_id]
    assert "path" not in repr(entry) and "37.5" not in repr(entry)
    assert all("path" not in leg and "stops" not in leg
               for legs in entry.bus_legs.values() for leg in legs)
    routes.clock.now += timedelta(seconds=61)
    assert routes.client.get(url, headers={_TOKEN: token}, params={"candidate_id": "c1"}).status_code == 410
    assert len(routes.kakao.queries) == 1


def test_unidentified_kakao_bus_does_not_call_arrival_or_location(routes, monkeypatch, bis_catalog_folder):
    response = _submit(routes, monkeypatch, bis_catalog_folder)
    route_id = response.json()["route_request_id"]
    entry = routes.service._secondary_selections[route_id]
    async def unidentified():
        if entry.identification_task is not None:
            await entry.identification_task

    routes.client.portal.call(unidentified)
    entry.bus_legs["c1"][0].update(status="unobserved", reason="stop_sequence_unmatched", route_id=None)

    async def unexpected(*_args):
        raise AssertionError("unidentified bus contacted supplier")

    monkeypatch.setattr(bus_crowding, "read_verified_arrivals", unexpected)
    result = routes.client.get(f"{_RETURN}/{route_id}", headers={_TOKEN: response.headers[_TOKEN]},
                               params={"candidate_id": "c1"})
    assert result.status_code == 200
    leg = result.json()["route_candidates"][0]["mode_evidence"]["bus_crowding"]["legs"][0]
    assert leg["status"] == "unknown" and leg["reason"] == "stop_sequence_unmatched"


def test_selected_subway_reports_unconfirmed_exits_without_guessing_walk(routes, monkeypatch, tmp_path):
    monkeypatch.setenv("ACCESS_CONNECTION_DATA_DIR", str(tmp_path))
    (tmp_path / "metro_official_id_crosswalk.csv").write_text(
        "code,id,line,line_id,name\n0150,1001000133,1,1001,서울역\n"
        "0151,1001000132,1,1001,시청\n", encoding="utf-8")
    (tmp_path / "metro_nearby_stop_exits.csv").write_text(
        "line,id,exit,stnid,distance_a,distance_b,x,y\n"
        "1001,1001000133,1,13887,,111,203116.3,442613.6\n"
        "1001,1001000132,2,6330,,179,203175.4,442574.7\n", encoding="utf-8")
    routes.tmap.error = "temporary"
    original = FakeProvider.query

    def query(route_query):
        result = original(routes.kakao, route_query)
        result.candidates[0]["legs"][0].update(
            mode="subway", line="1호선", stops=[
                {"name": "서울역", "lat": 37.556228, "lng": 126.972135},
                {"name": "시청", "lat": 37.565715, "lng": 126.977088},
            ])
        return result

    monkeypatch.setattr(routes.kakao, "query", query)
    response = routes.client.post(_RETURN, json=_BODY)
    assert response.status_code == 200
    selected = routes.client.get(
        f"{_RETURN}/{response.json()['route_request_id']}",
        headers={_TOKEN: response.headers[_TOKEN]}, params={"candidate_id": "c1"},
    )
    assert selected.status_code == 200
    evidence = selected.json()["subway_onboard_reference"]
    assert evidence["legs"][0]["direction"] == "상선"
    assert len(evidence["legs"][0]["profiles"]) == 3
    subway_only = routes.client.get(
        f"{_RETURN}/{response.json()['route_request_id']}",
        headers={_TOKEN: response.headers[_TOKEN]}, params={"candidate_id": "c1", "subway_only": "true"},
    )
    assert subway_only.status_code == 200
    assert subway_only.json()["subway_onboard_reference"] == evidence
    assert "route_candidates" not in subway_only.json()
    connections = selected.json()["access_connection_points"]
    assert [item["role"] for item in connections] == ["board", "alight"]
    assert all(item["status"] == "unconfirmed" and item["candidate_exit_count"] == 1
               and item["points"] == [] for item in connections)
    assert len(routes.kakao.queries) == 1


@pytest.mark.parametrize(("timed_out", "status"), [(False, "failed"), (True, "timeout")])
def test_kakao_bus_source_failure_preserves_selected_route(routes, monkeypatch, timed_out, status, bis_catalog_folder):
    response = _submit(routes, monkeypatch, bis_catalog_folder)
    route_id = response.json()["route_request_id"]

    async def broken(*_args):
        raise FestivalSourceError("synthetic error", timed_out=timed_out)

    monkeypatch.setattr(bus_crowding, "read_verified_arrivals", broken)
    result = routes.client.get(f"{_RETURN}/{route_id}", headers={_TOKEN: response.headers[_TOKEN]},
                               params={"candidate_id": "c1"})
    assert result.status_code == 200 and result.json()["route_status"] == "ready"
    leg = result.json()["route_candidates"][0]["mode_evidence"]["bus_crowding"]["legs"][0]
    assert leg["status"] == status and leg["arrivals"] == []


def test_verified_arrival_requires_ordered_board_next_and_alight(monkeypatch, tmp_path):
    monkeypatch.setenv("DATA_GO_KR_SERVICE_KEY", "synthetic")
    monkeypatch.setenv("FESTIVAL_INFO_QUOTA_FILE", str(tmp_path / "quota.json"))
    calls = []
    rows = [
        {"busRouteId": "100100118", "stId": "111000001", "staOrd": "1",
         "rerdie_Div1": "4", "reride_Num1": "5", "vehId1": "987654321"},
        {"busRouteId": "100100118", "stId": "111000002", "staOrd": "2"},
        {"busRouteId": "100100118", "stId": "111000003", "staOrd": "3"},
    ]

    async def respond(request):
        calls.append(request.url.path)
        return httpx2.Response(200, json={"msgHeader": {"headerCd": "0"}, "msgBody": {"itemList": rows}})

    client = FestivalSource(transport=httpx2.MockTransport(respond))

    async def check():
        results = await asyncio.gather(*(read_verified_arrivals(
            client, "100100118", "111000001", "111000002", "111000003") for _ in range(2)))
        assert results[0] is results[1]
        assert results[0].levels == ("혼잡", None) and results[0].vehicle_ids == ("987654321", None)
        assert len(calls) == 1
        wrong = await read_verified_arrivals(client, "100100118", "111000001", "111000003", "111000002")
        assert wrong.route_id is None and wrong.levels == ()

    asyncio.run(check())


def test_first_snapshot_carried_to_both_selection_clients(routes, monkeypatch, bis_catalog_folder):
    from agents.roles.route import RouteAgent
    from api.providers.traffic_incidents import Incident, IncidentReading

    class Store:
        calls = 0

        async def read(self):
            self.calls += 1
            return IncidentReading("police_incident", routes.clock.now, [
                Incident("control", "주변 통제", 37.5002, 127.001, None,
                         routes.clock.now + timedelta(seconds=15), "police_incident", "ignored")])

    store = Store()
    routes.client.app_state["utic_store"] = store
    response = _submit(routes, monkeypatch, bis_catalog_folder)
    assert store.calls == 1
    monkeypatch.setenv("BUS_CROWD_PROVIDER", "off")
    rid = response.json()["route_request_id"]
    headers = {_TOKEN: response.headers[_TOKEN]}
    url = f"{_RETURN}/{rid}"
    assert routes.client.get(url, params={"candidate_id": "c1", "subway_only": True}).status_code == 401

    def read(light):
        r = routes.client.get(url, headers=headers, params={"candidate_id": "c1", "subway_only": light})
        assert r.status_code == 200
        return r.json()

    detail = read(False)["traffic_incidents_reference"]
    assert detail["items"][0]["title"] == "주변 통제"
    brief = read(True)
    assert brief["traffic_incidents_reference"] == detail
    assert "route_candidates" not in brief
    answer = RouteAgent._interpret({"ok": True, "data": brief}, "get_route_request_status")
    assert "주변 통제" in answer.answer and "미확인" in answer.answer
    assert "path" not in repr(routes.service._secondary_selections[rid].incidents)
    routes.clock.now += timedelta(seconds=16)
    assert not read(True)["traffic_incidents_reference"]["items"]
    assert store.calls == 1


def test_non_bus_and_chat_do_not_wait_for_bis(routes, monkeypatch):
    routes.tmap.error = "temporary"
    original = FakeProvider.query

    def mixed(q):
        result = original(routes.kakao, q)
        other = deepcopy(result.candidates[0])
        other["candidate_id"] = "c2"
        result.candidates[0]["legs"] = [
            dict(mode="subway", line="1호선", stops=[dict(name="서울역"), dict(name="시청")],
                 duration_min=12, path=[]), dict(mode="walk", duration_min=4, path=[])]
        result.candidates.append(other)
        return result

    monkeypatch.setenv("ROUTE_TOPIS_ROAD_ENABLED", "true")
    pending = asyncio.Event()

    async def slow(*args):
        await pending.wait()

    monkeypatch.setattr(routes.kakao, "query", mixed)
    monkeypatch.setattr(routes.service, "_resolve_secondary_bus", slow)
    post = routes.client.post(_RETURN, json=_BODY)
    rid = post.json()["route_request_id"]
    entry = routes.service._secondary_selections[rid]
    try:
        for cid, light in (("c1", False), ("c2", True)):
            resp = routes.client.get(f"{_RETURN}/{rid}", headers={_TOKEN: post.headers[_TOKEN]},
                                     params={"candidate_id": cid, "subway_only": light})
            assert resp.status_code == 200
            if not light:
                assert resp.json()["subway_onboard_reference"]["status"] == "partial"
                assert resp.json()["road_traffic_observation"]["reason"] == "no_bus_leg"
            assert not entry.identification_task.done()
        real_wait = asyncio.wait

        async def no_wait(tasks, timeout=None, **kwargs):
            if timeout is None:  # anyio 4.17+ worker threads also use asyncio.wait
                return await real_wait(tasks, **kwargs)
            assert timeout == 8
            return set(), set(tasks)

        monkeypatch.setenv("BUS_CROWD_PROVIDER", "real")
        with monkeypatch.context() as patch:
            patch.setattr(asyncio, "wait", no_wait)
            resp = routes.client.get(f"{_RETURN}/{rid}", headers={_TOKEN: post.headers[_TOKEN]},
                                     params={"candidate_id": "c2"})
        assert resp.status_code == 200
        c = next(c for c in resp.json()["route_candidates"] if c["candidate_id"] == "c2")
        assert c["mode_evidence"]["bus_crowding"]["legs"][0]["reason"] == "bis_identification_pending"
    finally:
        routes.client.portal.call(pending.set)


def test_kakao_verified_duplicate_calls_are_shared_but_stop_order_is_not(monkeypatch):
    calls = []
    monkeypatch.setenv("BUS_CROWD_PROVIDER", "real")
    monkeypatch.setattr(bus_crowding, "get_client", lambda: None)

    async def fail(client, *key):
        calls.append(key)
        raise OSError("offline")

    monkeypatch.setattr(bus_crowding, "read_verified_arrivals", fail)
    row = dict(status="identified", leg_index=0, route_id="r", board_stop_id="a",
               next_stop_id="b", alight_stop_id="c")
    result = asyncio.run(bus_crowding._kakao_evidence([
        row, dict(row, leg_index=1), dict(row, leg_index=2, next_stop_id="d"),
        dict(row, leg_index=3, next_stop_id=None)]))
    assert len(calls) == 2
    assert [leg["leg_index"] for leg in result["legs"]] == [0, 1, 2, 3]
    assert [leg["status"] for leg in result["legs"]] == ["failed", "failed", "failed", "unknown"]
