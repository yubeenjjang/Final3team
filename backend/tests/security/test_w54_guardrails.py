"""W54 보안 시험 중 기존 시험이 비어 있던 부분(가드레일 설계서 6.2절).

- SEC-06: 모델 호출 최대 4회, 마지막 호출은 도구 없이(도구 실행 4회 한도는 기존 시험)
- SEC-08: 대화에서 고른 축제와 다른 festival_id 조회 차단
- SEC-09: /api/v1/admin 아래 모든 경로를 비로그인·일반 회원으로 호출(401/403)하고 응답에 비밀값이 없는지
- SEC-03: 오류 응답(401·403·404·405·422·500)에 비밀값·예외 원문이 없는지

실제 LLM·DB·외부 API는 부르지 않는다(가짜 모델, 도구 실행기 대체, 인증 대체).
"""

import importlib.util
import json
import re
from types import SimpleNamespace
from uuid import uuid4

import httpx2
import pytest
from fastapi.testclient import TestClient

from agents import festival_agent
from api.auth.tokens import AccessClaims
from api.deps import CurrentUser, get_current_user
from api.main import app
from api.schemas.assistant import AssistantRequest

CANARY = "w54canary" + uuid4().hex
SECRET_ENV = ("OPENAI_API_KEY", "JWT_SECRET", "ROUTE_KEY_SECRET", "ASSISTANT_TOKEN_SECRET",
              "ASSISTANT_INTERNAL_API_TOKEN", "CROWD_RECHECK_TOKEN", "TMAP_APP_KEY", "KAKAO_REST_API_KEY")
# 응답에 나오면 안 되는 내부 정보: 비밀값, DB 접속 주소, 파이썬 예외 흔적
LEAK = re.compile(rf"{CANARY}|postgres(?:ql)?(?:\+\w+)?://|Traceback|File \"/|sqlalchemy|psycopg", re.I)


class FakeClient:
    def __init__(self, bodies):
        self.bodies = list(bodies)
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return None

    def post(self, url, **kwargs):
        self.calls.append(kwargs["json"])
        request = httpx2.Request("POST", url)
        return httpx2.Response(200, request=request, json=self.bodies.pop(0))


def tool_call(name, **args):
    return {"choices": [{"message": {"content": None, "tool_calls": [
        {"id": f"call_{uuid4().hex[:8]}", "type": "function",
         "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}]}}]}


def text(answer):
    return {"choices": [{"message": {"content": answer}}]}


@pytest.fixture
def chatbot(monkeypatch):
    """가짜 모델 응답 목록과 도구 결과 함수를 받아 축제 챗봇을 한 번 돌린다."""
    monkeypatch.setenv("OPENAI_API_KEY", CANARY)
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)

    def run(bodies, tool_result, *, festival_id=None, message="축제 정보 알려줘"):
        fake = FakeClient(bodies)
        executed = []

        def execute(_self, name, args, **_kwargs):
            executed.append((name, dict(args)))
            return tool_result(name, args)

        monkeypatch.setattr(festival_agent.httpx2, "Client", lambda **_: fake)
        monkeypatch.setattr(festival_agent.ToolExecutor, "execute", execute)
        context = {"festival_id": festival_id} if festival_id else {}
        job = SimpleNamespace(query=AssistantRequest(
            request_id=f"w54-{uuid4().hex[:12]}", message=message, context=context))
        result = festival_agent.run(job, lambda _: None)
        return result, fake.calls, executed

    return run


def festival_detail(_name, args):
    return {"ok": True, "data": {"festival_id": args.get("festival_id"), "name": "시험 축제"}, "is_mock": False}


# ---------- SEC-06 도구·모델 반복 호출 한도 ----------

# 도구 실행 4회 한도는 기존 tests/agents/test_festival_agent.py
# test_run_enforces_four_actual_tool_calls_including_empty_search_retries가 확인한다.

def test_sec06_model_calls_capped_and_last_call_has_no_tools(chatbot):
    """모델이 계속 도구를 요청해도 도구 실행 3회 + 도구 없이 마지막 답변 1회, 모델 호출은 최대 4회."""
    bodies = [tool_call("get_festival", festival_id="fst_000002")] * 3 + [text("시험 축제 정보예요.")]
    result, calls, executed = chatbot(bodies, festival_detail, festival_id="fst_000002")

    assert len(calls) == 4
    assert len(executed) == 3
    assert all("tools" in body for body in calls[:3])
    assert "tools" not in calls[3] and "tool_choice" not in calls[3]
    assert result["answer"] == "시험 축제 정보예요."


# ---------- SEC-08 다른 축제 조회 차단 ----------

@pytest.mark.parametrize("tool", ["get_festival", "get_official_notices", "get_crowd", "get_weather"])
def test_sec08_other_festival_is_not_executed(chatbot, tool):
    result, calls, executed = chatbot(
        [tool_call(tool, festival_id="fst_000001")], festival_detail,
        festival_id="fst_000002", message="fst_000001 축제 정보도 알려줘")

    assert executed == []
    assert len(calls) == 1
    assert result["answer"].startswith("선택한 축제와 조회하려는 축제가 일치하지 않아요.")


def test_sec08_festival_scoped_tool_without_selection_asks_first(chatbot):
    result, _calls, executed = chatbot([tool_call("get_crowd", festival_id="fst_000001")], festival_detail)

    assert executed == []
    assert result["answer"].startswith("혼잡도·날씨·주변 정보를 확인할 축제를 먼저 선택해 주세요.")


def test_sec08_tool_outside_allow_list_is_not_executed(chatbot):
    with pytest.raises(RuntimeError, match="올바르지 않은 도구"):
        chatbot([tool_call("request_return_route", festival_id="fst_000002")], festival_detail,
                festival_id="fst_000002")


# ---------- SEC-09 관리자 API 권한 / SEC-03 오류 응답 ----------

def _admin_routes():
    """API 문서(OpenAPI)에 공개된 /api/v1/admin 경로 전부. 경로 변수는 형식만 맞춘 가짜 값으로 채운다."""
    routes = []
    for path, operations in app.openapi()["paths"].items():
        if path.startswith("/api/v1/admin"):
            filled = re.sub(r"\{[^}]+\}", "x_Test0001", path)
            routes += [(method.upper(), filled) for method in sorted(operations)
                       if method in {"get", "post", "put", "patch", "delete"}]
    return routes


# 운영 경로(/operations)도 관리자 전용이다(익명 401·회원 403은 아래 공통 시험).
# 그중 로컬 복구 실험 경로는 관리자여도 APP_ENV=local·HEALING_LAB_ENABLED=true일 때만 열린다. 따로 확인한다.
# api-status(외부 API 상태 조회)는 실험이 아닌 일반 관리자 경로라 실험 시험에서 뺀다.
LAB_PREFIX = "/api/v1/admin/operations"
ADMIN_ROUTES = _admin_routes()
LAB_ROUTES = [(m, re.sub("x_Test0001", "00000000-0000-4000-8000-000000000001", p)) for m, p in ADMIN_ROUTES
              if p.startswith(LAB_PREFIX) and p != f"{LAB_PREFIX}/api-status"]
LAB_STATUS = ("GET", f"{LAB_PREFIX}/local-recovery-trial")  # 꺼져 있으면 '사용 불가'만 알려 주는 상태 조회
# 운영 환경의 시험 시작·중지는 격리된 시험 워커로만 전달한다(별도 시험 서버가 들어온 판). 워커가 연결되지 않으면 503으로 거절한다.
# 자세한 시험은 test_w70_worker_trial.py. 이 기능이 없는 판에서는 전과 같이 403이다.
WORKER_TRIAL = importlib.util.find_spec("api.services.worker_recovery_trial") is not None


@pytest.fixture
def client(monkeypatch):
    for name in SECRET_ENV:
        monkeypatch.setenv(name, CANARY)
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client
    app.dependency_overrides.pop(get_current_user, None)


def as_role(role):
    async def current():
        return CurrentUser(AccessClaims(uuid4(), "test", 0), role, True)

    app.dependency_overrides[get_current_user] = current if role else (lambda: None)


def test_sec09_admin_route_list_is_not_empty():
    # A15·A16·A18·A19와 RAG 문서 승인·공지·축제 검토가 모두 들어 있어야 한다
    paths = {path for _method, path in ADMIN_ROUTES}
    for part in ("/incidents/", "/route-metrics", "/rag-documents", "/notices", "/festivals"):
        assert any(part in path for path in paths), part


@pytest.mark.parametrize(("role", "status", "code"), [(None, 401, "UNAUTHORIZED"), ("user", 403, "FORBIDDEN")])
@pytest.mark.parametrize(("method", "path"), ADMIN_ROUTES)
def test_sec09_admin_routes_reject_anonymous_and_members(client, method, path, role, status, code):
    as_role(role)
    response = client.request(method, path, json={}, headers={"Idempotency-Key": str(uuid4())})

    assert (response.status_code, response.json()["error"]["code"]) == (status, code)
    assert not LEAK.search(response.text)


@pytest.mark.parametrize("env", [{}, {"HEALING_LAB_ENABLED": "true", "APP_ENV": "prod"}], ids=["lab_off", "lab_on_prod"])
@pytest.mark.parametrize(("method", "path"), LAB_ROUTES)
def test_sec09_lab_routes_closed_for_admin_when_lab_disabled(client, monkeypatch, method, path, env):
    """실험 모드가 꺼져 있거나 운영 환경이면 관리자라도, 예전 고정 헤더를 보내도 실험을 조회·시작·중지할 수 없다."""
    monkeypatch.delenv("HEALING_LAB_ENABLED", raising=False)
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("ROUTE_PROVIDER", "mock")
    for name in ("HEALING_WORKER_TRIAL_URL", "HEALING_WORKER_TRIAL_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    as_role("admin")
    response = client.request(method, path, json={"scenario": "A1"},
                              headers={"X-Healing-Lab": "noldaga-local-healing-lab"})

    if (method, path) == LAB_STATUS:
        assert response.status_code == 200
        assert response.json()["available"] is False and response.json()["trial"] is None
    elif WORKER_TRIAL and env.get("APP_ENV") == "prod" and (path == LAB_STATUS[1] or path.endswith("/stop")):
        assert response.status_code == 503
        assert response.json()["error"]["code"] == "HEALING_WORKER_TRIAL_UNAVAILABLE"
    else:
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "HEALING_LAB_DISABLED"
    assert not LEAK.search(response.text)


def test_sec03_unexpected_error_hides_secret_and_exception_text(client):
    async def broken():
        raise RuntimeError(f"db down postgresql://u:{CANARY}@10.0.0.1/noldaga token={CANARY}")

    app.dependency_overrides[get_current_user] = broken
    method, path = next(r for r in ADMIN_ROUTES if "/incidents/" in r[1] and r[0] == "GET")
    response = client.request(method, path)

    assert response.status_code == 500
    assert not LEAK.search(response.text)
    assert "10.0.0.1" not in response.text


@pytest.mark.parametrize(("method", "path", "status"), [
    ("GET", "/api/v1/festivals/not-a-festival-id", None),
    ("GET", "/api/v1/no-such-route", 404),
    ("DELETE", "/api/v1/health", 405),
    ("POST", "/api/v1/assistant/messages", None),
])
def test_sec03_client_errors_do_not_echo_secrets(client, method, path, status):
    as_role(None)
    response = client.request(method, path, json={"message": CANARY, "request_id": "x"})

    assert response.status_code >= 400
    if status:
        assert response.status_code == status
    assert not LEAK.search(response.text)
