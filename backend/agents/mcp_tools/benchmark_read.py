"""Compare transports against one local fixture; never calls external APIs or LLMs."""

import argparse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
from pathlib import Path
import statistics
from threading import Thread
from time import perf_counter

from agents.mcp_tools.client import McpFestivalExecutor
from agents.tools import FESTIVAL_TOOLS, ToolExecutor


def measure(pairs: int = 10) -> dict:
    if not 2 <= pairs <= 30:
        raise ValueError("pairs must be between 2 and 30")
    calls = []
    body = {"festival_id": "fst_000001", "source": "fixture_weather",
            "observed_at": "2026-12-18T00:00:00Z", "status": "ok", "is_mock": True}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            calls.append(self.path)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("X-Mock", "true")
            self.send_header("X-Request-ID", "req_bench0001")
            self.end_headers()
            self.wfile.write(json.dumps(body).encode())

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_port}/api/v1"
        executors = {"http": ToolExecutor(base, FESTIVAL_TOOLS), "mcp": McpFestivalExecutor(base)}
        samples = {"http": [], "mcp": []}
        for pair in range(pairs):
            results = {}
            for arm in (("http", "mcp") if pair % 2 == 0 else ("mcp", "http")):
                before = perf_counter()
                results[arm] = executors[arm].execute("get_weather", {"festival_id": "fst_000001"})
                samples[arm].append(round((perf_counter() - before) * 1000, 3))
            assert results["http"] == results["mcp"] and results["mcp"]["ok"] is True
        assert len(calls) == pairs * 2
        assert all(path == "/api/v1/festivals/fst_000001/weather" for path in calls)
        summary = {arm: {"n": len(rows), "median_ms": statistics.median(rows),
                         "p95_nearest_rank_ms": sorted(rows)[math.ceil(.95 * len(rows)) - 1],
                         "http_calls": pairs} for arm, rows in samples.items()}
        return {"date": datetime.now(timezone.utc).isoformat(), "tool": "get_weather",
                "samples_ms": samples, "summary": summary,
                "median_delta_ms": summary["mcp"]["median_ms"] - summary["http"]["median_ms"],
                "results_equal_pairs": pairs, "model_calls": 0, "external_api_calls": 0,
                "measured_llm_usd": 0,
                "scope": "local fixed HTTP fixture; MCP initializes one stdio process/session per call"}
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pairs", type=int, default=10)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = measure(args.pairs)
    encoded = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.write_text(encoded, encoding="utf8")
    print(encoded)


if __name__ == "__main__":
    main()
