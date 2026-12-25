import ast
import asyncio
import re
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

_HEALTH = "/api/v1/health"
_FESTIVALS = "/api/v1/festivals"
_REQUEST_ID = re.compile(r"req_[0-9A-Za-z]{26}")
_HTTP_METHODS = {"get", "post", "put", "patch", "delete", "head", "options", "request", "stream", "send"}
_NETWORK_CALLS = {
    "httpx": _HTTP_METHODS | {"Client", "AsyncClient", "HTTPTransport", "AsyncHTTPTransport"},
    "httpx2": _HTTP_METHODS | {"Client", "AsyncClient", "HTTPTransport", "AsyncHTTPTransport"},
    "requests": _HTTP_METHODS | {"Session", "session", "HTTPAdapter"},
    "requests.api": _HTTP_METHODS | {"session"},
    "requests.sessions": {"Session", "session"},
    "requests.adapters": {"HTTPAdapter"},
    "urllib.request": {"urlopen", "urlretrieve", "build_opener", "OpenerDirector"},
    "aiohttp": {"ClientSession", "TCPConnector", "UnixConnector", "request"},
    "aiohttp.client": {"ClientSession", "request"},
    "aiohttp.connector": {"TCPConnector", "UnixConnector"},
    "socket": {
        "socket", "SocketType", "create_connection", "create_server", "fromfd",
        "getaddrinfo", "gethostbyname", "gethostbyname_ex", "gethostbyaddr", "getnameinfo",
    },
}
# executor의 MockTransport도 프로세스 안에서 응답을 생성한다. transport=로 바로 넘길 때만 허용한다.
_IN_PROCESS_TRANSPORTS = {
    "httpx.ASGITransport", "httpx2.ASGITransport", "httpx.WSGITransport", "httpx2.WSGITransport",
    "httpx.MockTransport", "httpx2.MockTransport",
}

_REAL_API_MODULES = {
    "providers/kakao.py", "providers/tmap.py", "providers/tourapi.py",
    "providers/seoul_citydata.py", "providers/seoul_road_traffic.py", "providers/seoul_metro_elevators.py",
    "providers/quota.py", "providers/route_base.py",
    "providers/festival_source.py", "providers/kakao_places.py", "providers/subway_last_train.py",
    "recommend/five_types/llm.py",
    "services/real_routes.py", "services/seoul_crowd.py", "services/festival_store.py",
    "services/meeting_place_keyword.py",  # db·openai 모드에서 키가 있을 때만 OpenAI 호출
    "services/route_road_context.py",  # 실제 경로를 선택하고 TOPIS 설정을 켠 경우에만 호출
    "services/host_metrics.py",  # Prometheus 주소를 설정한 경우에만 서버 운영 지표 조회
}


def test_R1_openapi_and_health(client: TestClient) -> None:
    schema = client.get("/openapi.json")
    assert schema.status_code == 200
    assert schema.json()["info"] == {
        "title": "놀다가 API (mock)",
        "version": "0.1.0-mock",
    }
    assert {_HEALTH, _FESTIVALS, f"{_FESTIVALS}/{{festival_id}}"}.issubset(
        schema.json()["paths"]
    )
    health = client.get(_HEALTH)
    assert health.status_code == 200
    assert health.json()["is_mock"] is True


def test_R1_cors(client: TestClient) -> None:
    headers = (
        "x-request-id, x-route-access-token, x-run-access-token, "
        "x-mock-scenario, authorization"
    )
    for origin in ("http://localhost:3000", "http://localhost:5173"):
        preflight = client.options(
            _HEALTH,
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": headers,
            },
        )
        assert preflight.status_code == 200
        assert preflight.headers["Access-Control-Allow-Origin"] == origin
        allowed = preflight.headers["Access-Control-Allow-Headers"].lower().split(", ")
        assert set(headers.split(", ")).issubset(allowed)

        response = client.get(_HEALTH, headers={"Origin": origin})
        assert response.status_code == 200
        assert response.json()["is_mock"] is True
        assert response.headers["Access-Control-Allow-Origin"] == origin
        assert response.headers["Access-Control-Expose-Headers"] == "X-Request-ID"

    response = client.get(_HEALTH, headers={"Origin": "http://localhost:3001"})
    assert response.status_code == 200
    assert response.json()["is_mock"] is True
    assert "Access-Control-Allow-Origin" not in response.headers

    rejected = client.options(
        _HEALTH,
        headers={
            "Origin": "http://localhost:3001",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert rejected.status_code == 400
    assert "Access-Control-Allow-Origin" not in rejected.headers
    assert rejected.json()["error"]["request_id"] == rejected.headers["X-Request-ID"]


def test_R1_store_starts_clean_before_mutation() -> None:
    from api.mocks.store import festivals

    assert len(festivals) == 6
    assert festivals["fst_000001"].name == "광화문 겨울빛 축제"
    festivals["fst_000001"].name = "시험에서 바꾼 이름"
    festivals.pop("fst_000006")


def test_R1_store_reset_restores_seed() -> None:
    from api.mocks.store import festivals, reset_store

    assert len(festivals) == 6
    assert festivals["fst_000001"].name == "광화문 겨울빛 축제"
    festivals["fst_000001"].name = "시험에서 바꾼 이름"
    festivals.clear()
    reset_store()
    assert len(festivals) == 6
    assert festivals["fst_000001"].name == "광화문 겨울빛 축제"


def test_R2_error_envelope(client: TestClient) -> None:
    for url, expected_status, expected_code in (
        (f"{_FESTIVALS}?region=MARS", 422, "VALIDATION_ERROR"),
        ("/api/v1/missing", 404, "NOT_FOUND"),
    ):
        response = client.get(url)
        assert response.status_code == expected_status
        body = response.json()
        assert set(body) == {"error"}
        assert "detail" not in body
        error = body["error"]
        assert set(error) == {"code", "message", "request_id", "retryable"}
        assert error["code"] == expected_code
        assert re.search("[가-힣]", error["message"])
        assert error["request_id"] == response.headers["X-Request-ID"]
        assert error["retryable"] is False
        if expected_status == 422:
            assert "region" in error["message"]


def test_R3_request_id_is_preserved(client: TestClient) -> None:
    for request_id in ("a", "web.MOCK-request/1", "a" * 64):
        response = client.get(_HEALTH, headers={"X-Request-ID": request_id})
        assert response.status_code == 200
        assert response.json()["is_mock"] is True
        assert response.headers["X-Request-ID"] == request_id


def test_R3_request_id_is_generated_for_missing_or_invalid_header(client: TestClient) -> None:
    for headers in ({}, {"X-Request-ID": ""}, {"X-Request-ID": "a" * 65}):
        response = client.get(_HEALTH, headers=headers)
        assert response.status_code == 200
        assert response.json()["is_mock"] is True
        assert _REQUEST_ID.fullmatch(response.headers["X-Request-ID"])


def test_R3_request_id_matches_error_header(client: TestClient) -> None:
    response = client.get(
        f"{_FESTIVALS}/abc", headers={"X-Request-ID": "mock-error-id"}
    )
    assert response.status_code == 422
    assert response.json()["error"]["request_id"] == response.headers["X-Request-ID"]
    assert response.headers["X-Request-ID"] == "mock-error-id"


def test_R4_mock_marker(client: TestClient) -> None:
    for url in (_HEALTH, _FESTIVALS, f"{_FESTIVALS}/fst_000001"):
        response = client.get(url)
        assert response.status_code == 200
        assert response.json()["is_mock"] is True
        assert response.headers["X-Mock"] == "true"

    missing = client.get("/api/v1/missing")
    assert missing.status_code == 404
    assert missing.headers["X-Mock"] == "true"


def _mock_api_sources(api_dir: Path) -> Iterator[Path]:
    for source in api_dir.rglob("*.py"):
        relative = source.relative_to(api_dir)
        if relative.parts[0] == "ingestion":
            continue  # CLI 수집과 증빙 적재
        if relative.as_posix() in _REAL_API_MODULES:
            continue  # DB·real 전용 구현과 공급원 어댑터. 모드 분기 라우터는 검사한다.
        yield source


def _call_path(expr: ast.expr) -> str:
    if isinstance(expr, ast.Name):
        return expr.id
    if isinstance(expr, ast.Attribute):
        return f"{_call_path(expr.value)}.{expr.attr}"
    return ""


def _network_calls(source: str, *, allow_internal_worker_trial: bool = False) -> list[tuple[int, str]]:
    tree = ast.parse(source)
    worker_client = None
    if allow_internal_worker_trial:
        expected = ast.dump(ast.parse(
            "httpx2.AsyncClient(timeout=3.0, follow_redirects=False, trust_env=False)", mode="eval",
        ).body)
        candidates = [
            node for function in tree.body
            if isinstance(function, ast.AsyncFunctionDef) and function.name == "_request"
            for node in ast.walk(function)
            if isinstance(node, ast.Call) and ast.dump(node) == expected
        ]
        if len(candidates) == 1:
            worker_client = candidates[0]
    aliases = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            aliases.update((entry.asname, entry.name) for entry in node.names if entry.asname)
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            aliases.update(
                (entry.asname or entry.name, f"{node.module}.{entry.name}") for entry in node.names
            )
    def resolve(expr: ast.expr) -> str:
        root, _, rest = _call_path(expr).partition(".")
        return ".".join(part for part in (aliases.get(root, root), rest) if part)

    def in_process(call: ast.Call) -> bool:
        return any(
            keyword.arg == "transport" and isinstance(keyword.value, ast.Call)
            and resolve(keyword.value.func) in _IN_PROCESS_TRANSPORTS
            for keyword in call.keywords
        )

    violations = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            path = resolve(node.func)
            module, _, member = path.rpartition(".")
            if member in _NETWORK_CALLS.get(module, ()):
                if member in {"Client", "AsyncClient"} and in_process(node):
                    continue  # 예: httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app))
                if node is worker_client and path == "httpx2.AsyncClient":
                    continue  # Isolated Compose worker; authenticated control requests only.
                violations.append((node.lineno, path))
    return violations


def test_R5_no_external_calls() -> None:
    api_dir = Path(__file__).resolve().parents[2] / "api"
    violations = [
        f"{source.relative_to(api_dir)}:{line} {call}"
        for source in _mock_api_sources(api_dir)
        for line, call in _network_calls(
            source.read_text(encoding="utf-8"),
            allow_internal_worker_trial=source.relative_to(api_dir).as_posix() == "services/worker_recovery_trial.py",
        )
    ]
    assert not violations, f"모의 API에서 허용되지 않는 네트워크 호출 {violations}"


def test_R5_worker_exception_does_not_skip_other_clients() -> None:
    source = """import httpx2
async def _request():
    return httpx2.AsyncClient(timeout=3.0, follow_redirects=False, trust_env=False)

async def other_request():
    return httpx2.AsyncClient(timeout=3.0, follow_redirects=False, trust_env=False)
"""
    assert len(_network_calls(source)) == 2
    assert _network_calls(source, allow_internal_worker_trial=True) == [(6, "httpx2.AsyncClient")]


@pytest.mark.parametrize(("url", "token"), [
    ("https://example.test/trial", "test-token"),
    ("http://worker-trial-control:8001/trial", "test-token"),
    ("http://worker-trial-control:8000/trial/other", "test-token"),
    ("http://worker-trial-control:8000/trial", ""),
    ("", "test-token"),
])
def test_R5_worker_control_rejects_other_destinations_and_missing_token(monkeypatch, url, token) -> None:
    from api.errors import ApiError
    from api.services import worker_recovery_trial as worker

    monkeypatch.setenv("HEALING_WORKER_TRIAL_URL", url)
    monkeypatch.setenv("HEALING_WORKER_TRIAL_TOKEN", token)
    client = Mock(side_effect=AssertionError("Rejected configuration must not create an HTTP client"))
    monkeypatch.setattr(worker.httpx2, "AsyncClient", client)

    assert asyncio.run(worker.status())["available"] is False
    with pytest.raises(ApiError) as error:
        asyncio.run(worker.stop("920098e0-cb5e-4144-9e8e-8cfdf0e21544", "test-user"))
    assert error.value.code == "HEALING_WORKER_TRIAL_UNAVAILABLE"
    client.assert_not_called()


def test_R5_worker_control_only_requests_the_authenticated_internal_address(monkeypatch) -> None:
    import httpx2

    from api.services import worker_recovery_trial as worker

    monkeypatch.setenv("HEALING_WORKER_TRIAL_URL", "http://worker-trial-control:8000/trial/")
    monkeypatch.setenv("HEALING_WORKER_TRIAL_TOKEN", "test-token")
    requests = []

    def reply(request):
        requests.append(request)
        return httpx2.Response(200, json={"available": True, "supported_scenarios": ["DEMO_F1"]})

    async_client = httpx2.AsyncClient

    def client(**kwargs):
        assert kwargs["trust_env"] is False
        assert kwargs["follow_redirects"] is False
        return async_client(transport=httpx2.MockTransport(reply), **kwargs)

    monkeypatch.setattr(worker.httpx2, "AsyncClient", client)

    assert asyncio.run(worker.status())["supported_scenarios"] == ["DEMO_F1"]
    assert len(requests) == 1
    assert str(requests[0].url) == "http://worker-trial-control:8000/trial"
    assert requests[0].headers["Authorization"] == "Bearer test-token"


def test_R5_mock_selected_route_disables_topis_with_live_settings(client, monkeypatch, tmp_path) -> None:
    from api.services import route_road_context

    monkeypatch.setenv("ROUTE_TOPIS_ROAD_ENABLED", "true")
    monkeypatch.setenv("SEOUL_OPEN_API_KEY", "synthetic-topis-key")
    monkeypatch.setenv("ROUTE_TOPIS_ROAD_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(route_road_context, "load_topis_links", lambda *_: [])
    monkeypatch.setattr(route_road_context, "load_topis_boarded_groups", lambda *_: ([], {}))
    monkeypatch.setattr(route_road_context, "load_bus_route_catalog", lambda _: None)

    async def collect_boarded(collector, _candidates, _bus):
        await collector._fetch_xml("101")

    monkeypatch.setattr(route_road_context.TopisRoadCollector, "collect_boarded", collect_boarded)
    http = Mock(side_effect=AssertionError("모의 경로에서 TOPIS HTTP 호출이 발생했습니다."))
    monkeypatch.setattr(route_road_context.httpx2, "AsyncClient", http)

    ready = client.post("/api/v1/routes/return", headers={"X-Mock-Scenario": "sync_bus_ready"}, json={
        "request_id": "mock-topis-road", "festival_id": "fst_000001", "destination": {"query": "서울역"},
    })
    assert ready.status_code == 200
    route = ready.json()
    candidate = route["route_candidates"][0]
    assert any(leg["mode"] == "bus" and len(leg["path"]) >= 2 for leg in candidate["legs"])
    selected = client.get(
        f"/api/v1/routes/return/{route['route_request_id']}",
        headers={"X-Route-Access-Token": ready.headers["X-Route-Access-Token"]},
        params={"candidate_id": candidate["candidate_id"]},
    )
    assert selected.status_code == 200
    http.assert_not_called()
    assert selected.json()["road_traffic_observation"] == {
        "status": "disabled", "source": "seoul_topis", "candidate_road_observations": [], "external_api_calls": 0,
    }


def test_R5_host_metrics_without_prometheus_url_does_not_call_http(monkeypatch) -> None:
    from api.services import host_metrics

    monkeypatch.delenv("HOST_METRICS_PROMETHEUS_URL", raising=False)
    monkeypatch.setenv("HOST_METRICS_SOURCE", "wsl")
    http = Mock(side_effect=AssertionError("운영 지표 주소 없이 HTTP 호출이 발생했습니다."))
    monkeypatch.setattr(host_metrics.httpx2, "AsyncClient", http)

    metrics = asyncio.run(host_metrics.read(None, None))
    assert metrics.source is None
    assert metrics.series == []
    http.assert_not_called()


@pytest.mark.parametrize("code", [
    "import httpx\nhttpx.get(source_url)",
    "import httpx2 as http\nhttp.AsyncClient()",
    "from requests import Session as MakeSession\nMakeSession()",
    "from urllib import request as req\nreq.urlopen(source_url)",
    "import aiohttp\naiohttp.ClientSession()",
    "from aiohttp.client import ClientSession\nClientSession()",
    "import socket as net\nnet.create_connection(address)",
])
def test_R5_detects_network_calls_in_mock_code(code: str) -> None:
    assert _network_calls(code)


@pytest.mark.parametrize("code", [
    "import httpx2\nhttpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url='http://testserver')",
    "import httpx as h\nh.Client(transport=h.WSGITransport(app=app))",
    "from httpx2 import AsyncClient, ASGITransport\nAsyncClient(transport=ASGITransport(app=app))",
    "import httpx2\nhttpx2.AsyncClient(transport=httpx2.MockTransport(respond))",
])
def test_R5_allows_in_process_app_clients(code: str) -> None:
    assert not _network_calls(code)


@pytest.mark.parametrize("code", [
    "import httpx2\nhttpx2.AsyncClient(transport=httpx2.AsyncHTTPTransport())",
    "import httpx2\ntransport = httpx2.ASGITransport(app=app)\nhttpx2.AsyncClient(transport=transport)",
    "import httpx2\nhttpx2.AsyncClient(transport=httpx2.ASGITransport(app=app))\nhttpx2.get(source_url)",
    "import requests\nrequests.Session(transport=httpx2.ASGITransport(app=app))",
])
def test_R5_still_flags_network_beside_in_process_clients(code: str) -> None:
    assert _network_calls(code)


def test_R5_allows_urls_and_excludes_real_adapters(tmp_path: Path) -> None:
    sources = {
        "services/mock_example.py": (
            'from urllib.parse import urlsplit\nimport httpx\n'
            'source_url = "https://apis.data.go.kr/example"\nurlsplit(source_url)\n'
        ),
        "providers/tourapi.py": "import httpx\nhttpx.get(source_url)",
        "providers/mock_example.py": "import httpx\nhttpx.get(source_url)",
        "services/meeting_place_keyword.py": "import httpx2\nhttpx2.AsyncClient()",
        "ingestion/tourapi_snapshot.py": 'source_url = "https://apis.data.go.kr/example"',
    }
    for name, code in sources.items():
        source = tmp_path / name
        source.parent.mkdir(exist_ok=True)
        source.write_text(code, encoding="utf-8")
    checked = {path.relative_to(tmp_path).as_posix() for path in _mock_api_sources(tmp_path)}
    assert checked == {"services/mock_example.py", "providers/mock_example.py"}
    assert not _network_calls(sources["services/mock_example.py"])
    assert _network_calls(sources["providers/mock_example.py"])


def test_R9_health_payload(client: TestClient) -> None:
    response = client.get(_HEALTH)
    assert response.status_code == 200
    assert response.json()["is_mock"] is True
    assert response.json() == {
        "status": "ok",
        "db": "mock",
        "redis": "mock",
        "version": "0.1.0-mock",
        "is_mock": True,
    }


def test_R17_mock_doc() -> None:
    path = Path(__file__).resolve().parents[2] / "api" / "MOCK_API.md"
    content = path.read_text(encoding="utf-8")
    for title in ("실행", "시험", "A01", "A02", "A03", "가상 축제 6건"):
        assert f"## {title}" in content
    assert "모든 값은 가상" in content
    assert "`is_mock: true`" in content
    assert "uvicorn api.main:app --reload --port 8000" in content
    assert "python -m pytest backend/tests -q" in content
    for sequence in range(1, 7):
        assert f"| `fst_{sequence:06d}` |" in content
