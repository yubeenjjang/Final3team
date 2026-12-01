"""Run one real crowd-only Festival Agent request with bounded autohealing."""

from __future__ import annotations

import argparse
import json
import os

from agents.crowd_reflection_model import generate_crowd_reflection
from agents.festival_graph import run_festival_graph
from agents.roles.festival import FestivalRequest
from agents.tools import FESTIVAL_TOOLS, ToolExecutor


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", required=True, help="API root ending in /api/v1")
    parser.add_argument("--festival-id", required=True)
    args = parser.parse_args()
    api_key = os.environ.get("OPENAI_API_KEY")
    if not api_key:
        parser.error("OPENAI_API_KEY is required for live judgment")
    executor = ToolExecutor(args.base_url, FESTIVAL_TOOLS)
    calls: list[dict] = []

    def tool(name: str, tool_args: dict) -> dict:
        response = executor.execute(name, tool_args)
        data = response.get("data") or {}
        areas = data.get("areas") or []
        area = areas[0] if areas else {}
        calls.append({"tool": name, "recheck": tool_args.get("recheck") is True,
                      "source": data.get("source"), "area_code": area.get("area_code"),
                      "observed_at": area.get("observed_at"), "status": data.get("status"),
                      "mock": response.get("is_mock"), "error": response.get("error")})
        return response

    result = run_festival_graph(
        tool, FestivalRequest("crowd", festival_id=args.festival_id),
        crowd_judge=lambda context: generate_crowd_reflection(context, api_key=api_key),
    )
    print(json.dumps({"festival_id": args.festival_id, "outcome": result.outcome,
                      "answer": result.answer, "judgment": result.reflection,
                      "trace": result.transitions, "calls": calls}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
