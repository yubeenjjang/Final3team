"""Rehearse the opt-in Festival LangGraph crowd recheck with mock tool values."""

from __future__ import annotations

import argparse
import json
import os
from getpass import getpass

from agents.check_crowd_recheck import FESTIVAL_ID, NOW, response
from agents.crowd_reflection_model import generate_crowd_reflection
from agents.festival_graph import run_festival_graph
from agents.roles.festival import FestivalRequest


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Festival LangGraph stale-crowd rehearsal")
    parser.add_argument("--live-judge", action="store_true", help="Call the actual LLM for judgment")
    parser.add_argument("--scenario", choices=("fresh", "repeated", "failed"), default="fresh",
                        help="Second mock response: newer, same timestamp, or failed")
    args = parser.parse_args()
    if args.live_judge:
        key = os.environ.get("OPENAI_API_KEY") or getpass("OpenAI API key (hidden): ")
        if not key.strip():
            raise SystemExit("OpenAI API key is required")
        judge = lambda context: generate_crowd_reflection(context, api_key=key)
    else:
        judge = lambda _: {"decision": "recheck", "reason": "stale",
                           "explanation": "시연용 고정 판단"}
    second = ({"ok": False, "is_mock": True,
               "error": {"code": "SOURCE_RESULT_ERROR", "retryable": True}}
              if args.scenario == "failed" else response(5 if args.scenario == "fresh" else 50))
    values = iter([response(50), second])
    result = run_festival_graph(
        lambda _name, _args: next(values), FestivalRequest("crowd", festival_id=FESTIVAL_ID),
        crowd_judge=judge, crowd_now=lambda: NOW,
    )
    print(json.dumps({
        "scenario": f"festival_graph_stale_crowd_{args.scenario}_mock_recheck",
        "festival_id": FESTIVAL_ID, "as_of": NOW.isoformat(),
        "first_response_is_mock": True,
        "second_response_is_mock": True if len(result.used_tools) > 1 else None,
        "judge_is_model": args.live_judge,
        "outcome": result.outcome, "answer": result.answer,
        "evidence": result.evidence, "judgment": result.reflection,
        "tool_calls": len(result.used_tools), "trace": result.transitions,
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
