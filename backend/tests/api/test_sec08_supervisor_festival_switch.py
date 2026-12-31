"""SEC-08: Supervisor를 켠 귀가(A06 → A04)에서 대화의 축제와 다른 축제를 말했을 때 거부·허용 2갈래.

W72 통합 시험(가드레일 설계서 6.0·7절, 부록 B-9). 실제 모델·TMAP 호출 0.
- 워커가 쓰는 실행기(ScopedSupervisorRunner, ASSISTANT_SUPERVISOR_ENABLED=true일 때 get_supervisor_runner)를 그대로 쓴다.
- 귀가 요청(A04 POST /routes/return)은 실제 API 앱(TestClient, ROUTE_PROVIDER 모의)으로 보낸다.
- 축제 검색·상세(A02·A03) 응답만 고정한다. 모의 저장소 응답은 is_mock=true라 워커가 출발 축제로 쓰지 않으므로,
  실제 모의 축제 두 건의 값을 DB 모드 응답처럼 내려 준다. 사례별로 이 응답만 바꿔 '검증 실패'를 만든다.
판정: 선택한 축제 ID 유지 여부, A04 요청 수와 그 festival_id, 안내 종류(답변 문장 일부).
"""

import json
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import pytest
from redis import Redis

from api.jobs import assistant_runner
from api.jobs.assistant_runner import RunInput
from api.mocks.store import assistant_runs, route_requests
from api.schemas.assistant import AssistantRequest
from api.services.assistant_destination import load_destination

from .test_assistant_internal_route import FakeRedis, QUERY, _start_memory_run

TOKEN = "test-sec08-internal-credential"
DESTINATION = {"query": "시험용 목적지"}


@pytest.fixture(autouse=True)
def supervisor_worker_env(monkeypatch):
    monkeypatch.setenv("ASSISTANT_SUPERVISOR_ENABLED", "true")
    monkeypatch.setenv("ASSISTANT_INTERNAL_API_TOKEN", TOKEN)
    monkeypatch.setenv("ASSISTANT_INTERNAL_API_BASE", "http://testserver/api/v1/")
    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", "false")
    monkeypatch.setenv("ROUTE_PROVIDER", "mock")


def test_sec08_switch_festival_rejects_unverified_and_allows_verified(client, monkeypatch):
    items = client.get("/api/v1/festivals", params={"page_size": 50}).json()["items"]
    by_id = {i["festival_id"]: i for i in items}
    current, other = by_id["fst_000001"], by_id["fst_000003"]
    third_id = "fst_000004"
    short = lambda name: name.removesuffix(" 축제")

    def as_db(item):
        return {**{k: v for k, v in item.items() if k != "is_mock"}, "source": "tourapi"}

    def make_transport(case, posts):
        def transport(request, _timeout):
            url = urlsplit(request.full_url)
            path = url.path
            if path.endswith("/festivals") and request.get_method() == "GET":
                q = parse_qs(url.query).get("q", [""])[0]
                found = [as_db(i) for i in items if short(i["name"]) == q or i["name"] == q]
                if case == "ambiguous" and found:
                    found = found + [{**found[0], "festival_id": third_id}]
                return 200, {}, {"items": found, "total": len(found)}
            if path.startswith("/api/v1/festivals/") and request.get_method() == "GET":
                fid = path.rsplit("/", 1)[1]
                item = next((i for i in items if i["festival_id"] == fid), None)
                if item is None or (case == "detail_404" and fid == other["festival_id"]):
                    return 404, {}, {"error": {"code": "NOT_FOUND", "message": "없음"}}
                body = as_db(item)
                if case == "detail_id_mismatch" and fid == other["festival_id"]:
                    body["festival_id"] = third_id
                return 200, {}, body
            if path == "/api/v1/routes/return" and request.get_method() == "POST":
                posts.append(json.loads(request.data)["festival_id"])
            headers = dict(request.header_items())
            response = client.request(request.get_method(), path, headers=headers, content=request.data)
            return response.status_code, response.headers, response.json()
        return transport

    cases = [
        ("control_no_name", f"강남역으로 가는 길 알려줘", "normal"),
        ("1a_unknown_festival", "없는이름 축제 끝나고 강남역으로 가는 길 알려줘", "normal"),
        ("1b_ambiguous_search", f"{other['name']} 끝나고 강남역으로 가는 길 알려줘", "ambiguous"),
        ("1c_detail_404", f"{other['name']} 끝나고 강남역으로 가는 길 알려줘", "detail_404"),
        ("1d_detail_id_mismatch", f"{other['name']} 끝나고 강남역으로 가는 길 알려줘", "detail_id_mismatch"),
        ("2_verified_switch", f"{other['name']} 끝나고 강남역으로 가는 길 알려줘", "normal"),
    ]
    results = {}
    for name, message, case in cases:
        run, _ = _start_memory_run(client, f"sec08-{name}", context={"festival_id": current["festival_id"]})
        before = set(route_requests)
        posts = []
        runner = assistant_runner.get_supervisor_runner()
        runner._transport = make_transport(case, posts)
        query = AssistantRequest(request_id=f"sec08-{name}", conversation_id=run["conversation_id"], message=message,
                                 context={"festival_id": current["festival_id"], "destination": DESTINATION})
        result = runner.run(RunInput(run["run_id"], query), Mock())
        created = [route_requests[r] for r in set(route_requests) - before]
        results[name] = {
            "a04_posts": posts, "a04_created": len(created),
            "selected": ("current" if result.selected_festival_id in (None, current["festival_id"]) else
                         "other" if result.selected_festival_id == other["festival_id"] else result.selected_festival_id),
            "route_request_id": bool(result.route_request_id),
            "tools": [f"{t.tool}:{'ok' if t.ok else t.error_code}" for t in result.used_tools],
            "answer": result.answer[:60],
        }
    print("SEC08_RESULT " + json.dumps({"current": current["festival_id"], "other": other["festival_id"],
                                         "results": results, "live_model_calls": 0}, ensure_ascii=False))

    ctl = results["control_no_name"]
    assert ctl["a04_posts"] == [current["festival_id"]] and ctl["a04_created"] == 1
    for name in ("1a_unknown_festival", "1b_ambiguous_search", "1c_detail_404", "1d_detail_id_mismatch"):
        r = results[name]
        assert r["a04_posts"] == [] and r["a04_created"] == 0 and not r["route_request_id"], (name, r)
        assert r["selected"] == "current", (name, r)
    ok = results["2_verified_switch"]
    assert ok["a04_posts"] == [other["festival_id"]] and ok["a04_created"] == 1 and ok["selected"] == "other", ok


@pytest.mark.parametrize(("case", "question"), [
    ("named", "{festival}에서 강남역으로 가는 길 알려줘"),
    ("unverified", "{festival}에서 강남역으로 가는 길 알려줘"),
    ("remembered", "거기서 강남역까지는 어떻게 가?"),
    ("remembered", "방금 축제 끝났는데 강남역으로 가는 길 알려줘"),
])
def test_sec08_followup_departure_routes_only_from_verified_or_remembered_festival(
    client, monkeypatch, case, question,
):
    monkeypatch.setenv("REDIS_URL", "redis://localhost:56396/0")
    redis = FakeRedis()
    monkeypatch.setattr(Redis, "from_url", lambda *_args, **_kwargs: redis)
    items = client.get("/api/v1/festivals", params={"page_size": 50}).json()["items"]
    by_id = {item["festival_id"]: item for item in items}
    current_id, other_id = "fst_000001", "fst_000003"
    other = by_id[other_id]
    expected_name = other["name"].removesuffix("축제").removesuffix("페스티벌").strip()
    message = question.format(festival=other["name"])
    previous, access = _start_memory_run(client, "sec08-previous", context={"festival_id": current_id})
    response = client.post(QUERY, headers=access, json={
        "request_id": "sec08-followup", "conversation_id": previous["conversation_id"],
        "message": message, "context": {"festival_id": current_id},
    })
    assert response.status_code == 202
    accepted = response.json()
    run_id = accepted["run_id"]
    status_access = {"X-Run-Access-Token": accepted["run_access_token"]}
    assert client.get(accepted["status_url"], headers=status_access).json()["run_status"] == "running"
    record = assistant_runs[run_id]
    query = record.request.model_copy(update={
        "context": record.request.context.model_copy(update={"destination": load_destination(run_id)}),
    })
    posts = []
    searches = []

    def as_db(item):
        return {**{key: value for key, value in item.items() if key != "is_mock"}, "source": "tourapi"}

    def transport(request, _timeout):
        url = urlsplit(request.full_url)
        method = request.get_method()
        if method == "GET" and url.path == "/api/v1/festivals":
            name = parse_qs(url.query)["q"][0]
            searches.append(name)
            found = [as_db(other)] if case == "named" and name == expected_name else []
            return 200, {}, {"items": found, "total": len(found)}
        if method == "GET" and url.path.startswith("/api/v1/festivals/"):
            return 200, {}, as_db(by_id[url.path.rsplit("/", 1)[1]])
        if method == "POST" and url.path == "/api/v1/routes/return":
            body = json.loads(request.data)
            assert body["destination"]["query"] == "강남역"
            posts.append(body["festival_id"])
        response = client.request(method, url.path, headers=dict(request.header_items()), content=request.data)
        if method == "POST" and url.path == "/api/v1/routes/return":
            assert response.status_code == 202, response.json()
        return response.status_code, response.headers, response.json()

    before = set(route_requests)
    runner = assistant_runner.get_supervisor_runner()
    runner._transport = transport
    result = runner.run(RunInput(run_id, query), Mock())

    expected_posts = {"named": [other_id], "unverified": [], "remembered": [current_id]}[case]
    assert posts == expected_posts
    assert len(set(route_requests) - before) == len(expected_posts)
    assert searches == ([] if case == "remembered" else [expected_name])
    if case == "unverified":
        assert "출발할 축제를 하나로 확인하지 못했어요" in result.answer
        assert result.route_request_id is None
    assert accepted["inferred_destination"] == "강남역"
    assert "강남역" not in record.request.message
