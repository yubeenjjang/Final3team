"""Opt-in LangGraph rehearsal for rechecking stale nearby crowd readings.

This graph uses injected tool responses. The production Festival graph has a
separate authenticated cache-bypass call for live rechecks.
This rehearsal graph is not connected to A06.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from time import monotonic
from typing import Callable, Mapping, TypedDict

from langgraph.graph import END, START, StateGraph

from agents.roles.festival import FestivalResult

STALE_AFTER = timedelta(minutes=45)
MAX_TOOL_CALLS = 4


class _State(TypedDict, total=False):
    festival_id: str
    first: dict
    second: dict
    result: FestivalResult
    trace: list[str]
    used_tools: list[dict]
    deadline: float
    judgment: dict


def _reading(response: Mapping, festival_id: str, now: datetime) -> tuple[str, dict | None]:
    if response.get("ok") is not True or not isinstance(response.get("data"), dict):
        return "failed", None
    data = response["data"]
    if data.get("festival_id") != festival_id or data.get("status") not in {"ok", "stale"}:
        return "invalid", None
    if data.get("source") != "seoul_citydata" or not isinstance(data.get("coverage"), dict) \
            or data["coverage"].get("supported") is not True:
        return "invalid", None
    areas = data.get("areas")
    if not isinstance(areas, list) or not areas or not isinstance(areas[0], dict):
        return "invalid", None
    area = areas[0]
    if not all(isinstance(area.get(key), str) and area[key] for key in
               ("area_code", "area_name", "congest_level", "observed_at")):
        return "invalid", None
    try:
        observed = datetime.fromisoformat(area["observed_at"])
        age = now - observed
    except (TypeError, ValueError):
        return "invalid", None
    if observed.tzinfo is None or observed.utcoffset() is None or age < timedelta(0):
        return "invalid", None
    reading = {"area_code": area["area_code"], "area_name": area["area_name"],
               "congest_level": area["congest_level"], "observed_at": area["observed_at"],
               "observed": observed, "source": data["source"],
               "is_mock": bool(response.get("is_mock") or data.get("is_mock"))}
    return ("stale" if age > STALE_AFTER or data["status"] == "stale" else "fresh"), reading


def run_crowd_recheck(
    call_tool: Callable[[str, dict], Mapping], festival_id: str, *, now: datetime,
    judge: Callable[[dict], Mapping], clock: Callable[[], float] = monotonic,
    timeout_s: float = 30.0,
) -> tuple[FestivalResult, dict]:
    """Rehearse one model judgment and at most one same-ID crowd recheck."""
    if not festival_id or now.tzinfo is None or now.utcoffset() is None or timeout_s <= 0:
        raise ValueError("festival ID, timezone-aware now, and positive timeout are required")

    def finish(state: _State, reason: str, reading: dict | None = None) -> _State:
        trace = state["trace"] + [reason, "END"]
        if reading is None:
            answer = "현재 축제 주변 혼잡은 확인할 수 없습니다."
            result = FestivalResult("unavailable", answer, [], trace, state["used_tools"])
        else:
            mock = " (모의 데이터)" if reading["is_mock"] else ""
            answer = (f"{reading['area_name']} 주변 혼잡은 {reading['congest_level']}입니다. "
                      f"출처 {reading['source']}, 관측 {reading['observed_at']}. "
                      f"행사장 내부나 귀갓길의 혼잡은 아닙니다.{mock}")
            evidence = [{key: reading[key] for key in
                         ("area_code", "area_name", "observed_at", "source", "is_mock")}]
            result = FestivalResult("answered", answer, evidence, trace, state["used_tools"])
        return {"result": result, "trace": trace}

    def first(state: _State) -> _State:
        trace = ["START", "first_crowd"]
        deadline = clock() + timeout_s
        try:
            response = dict(call_tool("get_crowd", {"festival_id": festival_id}))
        except (OSError, TimeoutError):
            response = {"ok": False}
        used = [{"tool": "get_crowd", "ok": response.get("ok") is True}]
        base: _State = {"festival_id": festival_id, "first": response,
                        "trace": trace, "used_tools": used, "deadline": deadline}
        if clock() >= deadline:
            return {**base, **finish(base, "budget_exceeded")}
        return base

    def assess(state: _State) -> _State:
        status, reading = _reading(state["first"], festival_id, now)
        if status == "fresh":
            return finish(state, "first_fresh", reading)
        if status != "stale" or reading is None:
            return finish(state, "first_invalid")
        if clock() >= state["deadline"]:
            return finish(state, "budget_exceeded")
        try:
            judgment = dict(judge({"festival_id": festival_id, "source": reading["source"],
                                   "area_code": reading["area_code"],
                                   "observed_at": reading["observed_at"], "as_of": now.isoformat()}))
        except (OSError, TimeoutError, ValueError, TypeError):
            return finish(state, "judge_unavailable")
        if clock() >= state["deadline"]:
            return finish(state, "budget_exceeded")
        if judgment.get("decision") != "recheck" or judgment.get("reason") != "stale":
            return {**finish(state, "judge_abstain"), "judgment": judgment}
        return {"judgment": judgment, "trace": state["trace"] + ["judge_recheck"]}

    def recheck(state: _State) -> _State:
        if clock() >= state["deadline"] or len(state["used_tools"]) >= MAX_TOOL_CALLS:
            return finish(state, "budget_exceeded")
        try:
            response = dict(call_tool("get_crowd", {"festival_id": festival_id}))
        except (OSError, TimeoutError):
            response = {"ok": False}
        used = state["used_tools"] + [{"tool": "get_crowd", "ok": response.get("ok") is True}]
        next_state: _State = {"second": response, "used_tools": used,
                              "trace": state["trace"] + ["recheck_crowd"]}
        if clock() >= state["deadline"]:
            return {**next_state, **finish({**state, **next_state}, "budget_exceeded")}
        return next_state

    def verify(state: _State) -> _State:
        first_status, old = _reading(state["first"], festival_id, now)
        second_status, new = _reading(state["second"], festival_id, now)
        if first_status != "stale" or old is None or second_status != "fresh" or new is None:
            return finish(state, "recheck_unavailable")
        if new["area_code"] != old["area_code"] or new["observed"] <= old["observed"]:
            return finish(state, "same_or_other_area")
        return finish(state, "recheck_verified", new)

    graph = StateGraph(_State)
    graph.add_node("first", first)
    graph.add_node("assess", assess)
    graph.add_node("recheck", recheck)
    graph.add_node("verify", verify)
    graph.add_edge(START, "first")
    graph.add_conditional_edges("first", lambda s: "done" if "result" in s else "assess",
                                {"done": END, "assess": "assess"})
    graph.add_conditional_edges("assess", lambda s: "done" if "result" in s else "recheck",
                                {"done": END, "recheck": "recheck"})
    graph.add_conditional_edges("recheck", lambda s: "done" if "result" in s else "verify",
                                {"done": END, "verify": "verify"})
    graph.add_edge("verify", END)
    state = graph.compile().invoke({"festival_id": festival_id})
    return state["result"], {"judgment": state.get("judgment"),
                             "first_status": _reading(state["first"], festival_id, now)[0],
                             "second_status": _reading(state["second"], festival_id, now)[0]
                             if "second" in state else None,
                             "tool_calls": len(state["used_tools"]), "trace": state["trace"]}
