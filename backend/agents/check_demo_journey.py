"""Check one representative festival search, detail, and return route in sequence."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from uuid import uuid4

from agents.check_route_live import run_route_check
from agents.festival_graph import run_festival_graph
from agents.roles.festival import FestivalRequest
from agents.tools import FESTIVAL_TOOLS, ROUTE_TOOLS, ToolExecutor


def run_demo_journey(base_url: str, festival_id: str, festival_name: str,
                     destination_query: str, *, transport=None, route_wait=None) -> dict:
    """Keep route bodies, tokens, and destination out of the evidence report."""
    festival_executor = ToolExecutor(base_url, FESTIVAL_TOOLS, **({"transport": transport} if transport else {}))
    festival_calls = []
    festival_metadata = {}
    trace_id = "req_" + uuid4().hex[:20]

    def call_festival(name, args):
        response = festival_executor.execute(name, args, trace_id=trace_id)
        data = response.get("data") or {}
        if response.get("ok") is True and isinstance(data, dict):
            if name == "search_festivals":
                items = data.get("items")
                festival_metadata["search"] = next(
                    (item for item in (items if isinstance(items, list) else [])
                     if isinstance(item, dict) and item.get("festival_id") == festival_id), {})
            elif name == "get_festival":
                festival_metadata["detail"] = data
        festival_calls.append({
            "tool": name,
            "ok": response.get("ok") is True,
            "real_response": response.get("is_mock") is False and data.get("is_mock") is False,
        })
        return response

    search = run_festival_graph(call_festival, FestivalRequest(
        "search", q=festival_name, region="SEOUL", page_size=10))
    matching = [item for item in search.evidence if item.get("festival_id") == festival_id]
    if search.outcome != "answered" or len(matching) != 1 or not all(c["real_response"] for c in festival_calls):
        raise RuntimeError("Representative festival search did not return the selected real DB ID")

    detail = run_festival_graph(call_festival, FestivalRequest("detail", festival_id=festival_id))
    if (detail.outcome != "answered" or len(detail.evidence) != 1
            or detail.evidence[0].get("festival_id") != festival_id
            or not all(c["real_response"] for c in festival_calls)):
        raise RuntimeError("Representative festival detail did not match the selected real DB ID")
    search_item = festival_metadata.get("search", {})
    detail_item = festival_metadata.get("detail", {})

    route_executor = ToolExecutor(base_url, ROUTE_TOOLS, **({"transport": transport} if transport else {}))
    route = run_route_check(route_executor, festival_id, destination_query,
                            **({"wait": route_wait} if route_wait else {}))
    return {
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "festival_id": festival_id,
        "search": {"outcome": search.outcome, "matched_id": matching[0]["festival_id"],
                   "source": matching[0].get("source"),
                   "event_status": search_item.get("event_status"),
                   "start_date": search_item.get("start_date"),
                   "end_date": search_item.get("end_date")},
        "detail": {"outcome": detail.outcome, "matched_id": detail.evidence[0]["festival_id"],
                   "source": detail.evidence[0].get("source"),
                   "last_synced_at": detail.evidence[0].get("last_synced_at"),
                   "event_status": detail_item.get("event_status"),
                   "start_date": detail_item.get("start_date"),
                   "end_date": detail_item.get("end_date")},
        "route": {key: route[key] for key in (
            "route_request_id", "outcome", "route_status", "provider", "queried_at",
            "error_code", "is_mock", "real_verified", "calls", "elapsed_ms")},
        "festival_calls": festival_calls,
        "passed": route["outcome"] == "answered" and route["real_verified"] and route["provider"] == "tmap",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--festival-id", required=True)
    parser.add_argument("--festival-name", required=True)
    parser.add_argument("--destination-query", required=True)
    args = parser.parse_args()
    if not all((args.festival_id.strip(), args.festival_name.strip(), args.destination_query.strip())):
        parser.error("festival ID, name, and destination must not be blank")
    report = run_demo_journey(args.base_url, args.festival_id, args.festival_name, args.destination_query)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if not report["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
