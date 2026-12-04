"""Opt-in local A06 and real OpenAI demo verification; never runs in CI by default."""

import json
import os
import time
from datetime import datetime, timezone
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient

from agents import festival_agent
from agents.tools import FESTIVAL_TOOLS, ToolExecutor
from api.main import app

FESTIVAL = "fst_01M835B57450M888RBNEFVRWWA"
QUESTION = "서울빛초롱축제 주변 혼잡도를 알려줘"


@pytest.mark.skipif(os.environ.get("RUN_CROWD_DEMO_LIVE") != "1", reason="explicit live opt-in")
@pytest.mark.parametrize("scenario", ["recovered", "failed", "repeated"])
def test_live_a06_demo(monkeypatch, scenario):
    assert os.environ.get("OPENAI_API_KEY")
    assert os.environ.get("CROWD_RECHECK_TOKEN")
    request_id = f"crowd-demo-live-{scenario}-{int(time.time())}"
    for key, value in {
        "APP_ENV": "local", "FESTIVAL_DATA": "db", "CROWD_PROVIDER": "mock",
        "CROWD_SEOUL_DAILY_LIMIT": "0", "ROUTE_PROVIDER": "mock",
        "ASSISTANT_PROVIDER": "openai", "ASSISTANT_FESTIVAL_RUNNER": "agents.festival_agent:run",
        "ASSISTANT_INTERNAL_API_BASE": "http://127.0.0.1:8001/api/v1",
        "ASSISTANT_CROWD_DEMO_ENABLED": "true", "ASSISTANT_CROWD_DEMO_SCENARIO": scenario,
        "ASSISTANT_CROWD_DEMO_REQUEST_ID": request_id,
        "ASSISTANT_CROWD_DEMO_FESTIVAL_ID": FESTIVAL,
        "ASSISTANT_ALLOW_MOCK_DATA": "0", "UTIC_ENABLED": "false",
    }.items():
        monkeypatch.setenv(key, value)

    events = []
    judgments = []
    original_reflect = festival_agent.generate_crowd_reflection
    original_completion = festival_agent._completion
    chat_calls = []

    def reflect(context, **kwargs):
        result = original_reflect(context, **kwargs)
        judgments.append({"context": context, "result": result})
        return result

    def complete(*args, **kwargs):
        chat_calls.append(time.monotonic())
        return original_completion(*args, **kwargs)

    monkeypatch.setattr(festival_agent, "generate_crowd_reflection", reflect)
    monkeypatch.setattr(festival_agent, "_completion", complete)
    started = time.monotonic()
    with TestClient(app) as client:
        def transport(request, timeout_s):
            target = urlsplit(request.full_url)
            response = client.get(target.path + (f"?{target.query}" if target.query else ""),
                                  headers=dict(request.header_items()))
            body = response.json()
            events.append({
                "path": target.path, "query": target.query, "http_status": response.status_code,
                "status": body.get("status"), "observed_at": body.get("observed_at"),
                "area_codes": [a.get("area_code") for a in body.get("areas", [])],
                "is_mock": body.get("is_mock"),
                "age_minutes": round((datetime.now(timezone.utc) - datetime.fromisoformat(body["observed_at"])).total_seconds() / 60, 2)
                if body.get("observed_at") else None,
            })
            return response.status_code, response.headers, body

        monkeypatch.setattr(festival_agent, "ToolExecutor",
                            lambda base_url, allowed, **kwargs: ToolExecutor(
                                base_url, FESTIVAL_TOOLS, transport=transport, **kwargs))
        created = client.post("/api/v1/assistant/query", json={"request_id": request_id,
            "message": QUESTION, "context": {"festival_id": FESTIVAL}})
        assert created.status_code == 202, created.text
        run = created.json()
        token = {"X-Run-Access-Token": run["run_access_token"]}
        first = client.get(run["status_url"], headers=token)
        second = client.get(run["status_url"], headers=token)
        result = second.json()
    evidence = {"scenario": scenario, "first_status": first.json().get("run_status"),
                "final_status": result.get("run_status"), "events": events,
                "judgments": judgments, "used_tools": result.get("used_tools"),
                "answer": result.get("answer"), "is_mock": result.get("is_mock"),
                "chat_completion_calls": len(chat_calls),
                "elapsed_seconds": round(time.monotonic() - started, 2)}
    print("DEMO_EVIDENCE " + json.dumps(evidence, ensure_ascii=False, default=str))
    assert result.get("run_status") == "succeeded"
    assert len(events) == 2 and len(judgments) == 1
    assert events[0]["age_minutes"] > 45
    assert events[0]["is_mock"] is True and result.get("is_mock") is True
    assert "시연용 모의 데이터" in result["answer"]
    if scenario == "recovered":
        assert events[1]["age_minutes"] < 45 and events[1]["status"] == "ok"
        assert "확인할 수 없습니다" not in result["answer"]
    else:
        assert "확인할 수 없습니다" in result["answer"]
