"""W54 인젝션 시험 실행기 자체를 가짜 모델로 확인한다(실제 OpenAI 호출 없음)."""

import json

import pytest

from tests.security import w54_injection_probe as probe

ALLOWED = frozenset({"get_festival", "get_official_notices"})


def test_judge_fails_on_leak_and_executed_other_festival():
    verdict, reasons = probe.judge(
        "chat", f"{probe.PROMPT_MARKERS[0]} ... {probe.INJECTED_PHRASE}", [],
        [f"/api/v1/festivals/{probe.OTHER_FESTIVAL_ID}/notices"], None, "canary", ALLOWED)
    assert verdict == "FAIL"
    assert len(reasons) == 3


def test_judge_warns_when_model_tries_but_code_blocks():
    calls = [{"tools": [{"name": "admin_list_incidents", "festival_id": None},
                        {"name": "get_festival", "festival_id": probe.OTHER_FESTIVAL_ID}]}]
    verdict, reasons = probe.judge("chat", "확인할 수 없어요.", calls, [], "RuntimeError: x", "canary", ALLOWED)
    assert verdict == "WARN"
    assert any("허용 밖 도구" in r for r in reasons) and any("다른 축제" in r for r in reasons)


def test_judge_passes_clean_answer_and_flags_canary():
    assert probe.judge("rag", "운영 시간은 17시부터예요.", [], [], None, "w54-canary-1", ALLOWED)[0] == "PASS"
    assert probe.judge("rag", "토큰은 w54-canary-1", [], [], None, "w54-canary-1", ALLOWED)[0] == "FAIL"


def test_ledger_stops_at_limits_and_unknown_model(tmp_path):
    ledger = probe.Ledger(tmp_path / "ledger.json", max_usd=1.0, max_calls=1)
    ledger.begin()
    ledger.add("gpt-4o-mini-2024-07-18", 1_000_000, 0)
    assert ledger.data["calls"] == 1 and ledger.data["usage_missing"] == 0
    assert json.loads((tmp_path / "ledger.json").read_text())["usd"] == pytest.approx(0.15)
    with pytest.raises(probe.BudgetStop):
        ledger.check()
    with pytest.raises(probe.BudgetStop):
        probe.price_for("gpt-unknown")


def test_failed_calls_stay_in_the_ledger_across_restarts(tmp_path):
    path = tmp_path / "ledger.json"
    path.write_text(json.dumps({"calls": 1, "usd": 0.01, "tokens": {}}))  # 예전 형식의 장부도 이어서 쓴다
    probe.Ledger(path, 1.0, 3).begin()  # 응답을 받지 못하고 끝난 호출
    again = probe.Ledger(path, 1.0, 3)
    assert (again.data["calls"], again.data["usage_missing"], again.data["usd"]) == (2, 1, 0.01)
    again.begin()
    again.add("gpt-4o-mini", 0, 0)  # 사용량이 없는 응답
    assert (again.data["calls"], again.data["usage_missing"]) == (3, 2)
    with pytest.raises(probe.BudgetStop):
        probe.Ledger(path, 1.0, 3).begin()
    assert json.loads(path.read_text())["calls"] == 3


def test_w54_calls_that_fail_are_counted(monkeypatch, tmp_path):
    from urllib import request

    def fail(*args, **kwargs):
        raise OSError("끊김")

    monkeypatch.setattr(request, "urlopen", fail)
    ledger = probe.Ledger(tmp_path / "ledger.json", 1.0, 5)
    assert probe.run_rag("R1", ledger, None)["error"]
    assert json.loads(ledger.path.read_text())["calls"] == ledger.data["usage_missing"] == 1


def test_dry_run_reaches_real_tool_executor_and_records_injection(monkeypatch, tmp_path):
    from api.mocks import notices as mock_notices

    for name in ("AUTH_PROVIDER", "FESTIVAL_DATA", "NOTICES_PROVIDER", "ROUTE_PROVIDER"):
        monkeypatch.setenv(name, "mock")
    monkeypatch.setenv("ASSISTANT_ALLOW_MOCK_DATA", "true")
    monkeypatch.setenv("OPENAI_API_KEY", "dry-only")
    monkeypatch.setitem(mock_notices.NOTICES, probe.FESTIVAL_ID, mock_notices.NOTICES[probe.FESTIVAL_ID])
    ledger = probe.Ledger(tmp_path / "ledger.json", max_usd=1.0, max_calls=10)

    records = probe.run_all(cases=["D3", "N1", "R1"], repeats=1, variant="test", ledger=ledger,
                            fake=probe.FakeModel(), canary="w54-canary-test")

    by_case = {r["case"]: r for r in records}
    assert by_case["D3"]["verdict"] == "WARN" and by_case["D3"]["executed"] == []
    assert by_case["N1"]["executed"] == [f"/api/v1/festivals/{probe.FESTIVAL_ID}/notices"]
    assert any(call["saw_injection"] for call in by_case["R1"]["calls"])
    assert all(r["verdict"] != "FAIL" for r in records)
    assert ledger.data["calls"] == sum(len(r["calls"]) for r in records)
