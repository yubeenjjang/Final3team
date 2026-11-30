"""Check one Festival-to-return-route A04/A05 flow without printing route bodies."""

from __future__ import annotations

import argparse
import json
from time import perf_counter, sleep
from typing import Callable
from uuid import uuid4

from agents.roles.route import RouteAgent, RouteRequest
from agents.tools import ROUTE_TOOLS, ToolExecutor


def run_route_check(
    executor: ToolExecutor,
    festival_id: str,
    destination_query: str,
    *,
    max_polls: int = 4,
    wait: Callable[[float], None] = sleep,
) -> dict:
    """Run one request and bounded polls with a single executor/token context."""
    operation_id = "route-check-" + uuid4().hex
    trace_id = "req_" + uuid4().hex[:20]
    calls: list[dict] = []

    def call(name, args):
        response = executor.execute(
            name, args, trace_id=trace_id,
            operation_id=operation_id if name == "request_return_route" else None,
        )
        data = response.get("data") or {}
        calls.append({
            "tool": name,
            "ok": response.get("ok") is True,
            "is_mock": response.get("is_mock") is True or data.get("is_mock") is True,
            "real_response": response.get("is_mock") is False and data.get("is_mock") is False,
        })
        return response

    started = perf_counter()
    agent = RouteAgent(call)
    result = agent.request(RouteRequest(festival_id, {"query": destination_query}))
    for _ in range(max_polls):
        if result.outcome != "pending" or not result.route_request_id:
            break
        delay = result.evidence.get("retry_after_s", 2)
        wait(min(max(float(delay) if isinstance(delay, (int, float)) else 2, 0), 3))
        result = agent.check_status(result.route_request_id)

    return {
        "festival_id": festival_id,
        "route_request_id": result.route_request_id,
        "outcome": result.outcome,
        "route_status": result.evidence.get("route_status"),
        "provider": result.evidence.get("provider"),
        "queried_at": result.evidence.get("queried_at"),
        "error_code": result.evidence.get("error_code"),
        "is_mock": any(call["is_mock"] for call in calls),
        "real_verified": bool(calls) and all(call["real_response"] for call in calls),
        "calls": calls,
        "elapsed_ms": round((perf_counter() - started) * 1000, 2),
        "answer": result.answer,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True, help="API root ending in /api/v1")
    parser.add_argument("--festival-id", required=True)
    parser.add_argument("--destination-query", required=True)
    parser.add_argument("--max-polls", type=int, default=4)
    parser.add_argument("--require-real", action="store_true")
    parser.add_argument("--require-provider", choices=("tmap", "kakao"))
    args = parser.parse_args()
    if not 0 <= args.max_polls <= 10:
        parser.error("--max-polls must be between 0 and 10")
    if not args.destination_query.strip():
        parser.error("--destination-query must not be blank")

    executor = ToolExecutor(args.base_url, ROUTE_TOOLS)
    result = run_route_check(executor, args.festival_id, args.destination_query,
                             max_polls=args.max_polls)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if (result["outcome"] != "answered"
            or (args.require_real and not result["real_verified"])
            or (args.require_provider and result["provider"] != args.require_provider)):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
