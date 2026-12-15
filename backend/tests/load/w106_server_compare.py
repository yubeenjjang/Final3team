"""W106 측정기 결과와 W49 서버 10초 지표(`route_query_metrics`)를 같은 창끼리 맞대어 본다.

서버 창은 시계 10초 단위로 끊긴다. 측정기 원시 기록(요청 제출 시각)을 같은 경계로 다시 묶어
개수와 p95 두 종류(서버: 유효 경로 준비 시점, 측정기: 클라이언트 수령 시점)를 비교한다.

실행 (backend 폴더에서, 서버 행은 JSON 배열 파일로 받는다):
  python -m tests.load.w106_server_compare --probe probe.json --server server_rows.json --output compare.json
"""

from __future__ import annotations

import argparse
import json
import math
from datetime import datetime, timedelta
from pathlib import Path

COUNTS = ("offered_requests", "accepted_count", "valid_completed_count", "rejections", "timeouts", "errors")
LIMIT_MS = 10_000


def _p95(values: list[float]) -> float | None:
    return round(sorted(values)[math.ceil(len(values) * 0.95) - 1], 2) if values else None


def _kind(row: dict) -> str:
    if row["http_status"] in (429, 503):
        return "rejection"
    if row["valid_route"] and row["completion_ms"] <= LIMIT_MS:
        return "valid"
    if row["route_status"] in ("queued", "processing") or row["completion_ms"] > LIMIT_MS:
        return "timeout"
    return "error"


def probe_windows(probe: dict) -> dict[datetime, dict]:
    started = datetime.fromisoformat(probe["manifest"]["started_at"])
    phase_starts = sorted((w["window_at"], w["phase"]) for w in probe["windows"])
    out: dict[datetime, dict] = {}
    for row in probe["requests"]:
        at = started + timedelta(seconds=row["t"])
        window = at.replace(microsecond=0) - timedelta(seconds=at.second % 10)
        item = out.setdefault(window, {"counts": dict.fromkeys(COUNTS, 0), "done": []})
        kind = _kind(row)
        item["counts"]["offered_requests"] += 1
        item["counts"]["accepted_count"] += kind != "rejection"
        item["counts"][{"valid": "valid_completed_count", "rejection": "rejections",
                        "timeout": "timeouts", "error": "errors"}[kind]] += 1
        if kind == "valid":
            item["done"].append(row["completion_ms"])
    for window, item in out.items():
        phase = [p for at, p in phase_starts if datetime.fromisoformat(at) <= window + timedelta(seconds=1)]
        item["phase"] = phase[-1] if phase else None
    return out


def compare(probe: dict, server_rows: list[dict]) -> dict:
    mine = probe_windows(probe)
    server = {datetime.fromisoformat(r["window_at"]): r for r in server_rows}
    rows = []
    for window in sorted(set(mine) | set(server)):
        ours, theirs = mine.get(window), server.get(window)
        row = {"window_at": window.isoformat(), "phase": ours and ours["phase"],
               "server_metric_id": theirs and theirs.get("metric_id")}
        for key in COUNTS:
            row[key] = {"probe": ours["counts"][key] if ours else None, "server": theirs and theirs.get(key)}
        row["p95_ms"] = {"probe_client_receipt": _p95(ours["done"]) if ours else None,
                         "server_route_ready": theirs and theirs.get("p95_ms")}
        both = row["p95_ms"]["probe_client_receipt"], row["p95_ms"]["server_route_ready"]
        row["p95_ms"]["receipt_minus_ready"] = (round(both[0] - float(both[1]), 2)
                                                if None not in both else None)
        for key in ("upstream_p95_ms", "internal_p95_ms", "inflight_max", "queue_depth_max",
                    "backend_execution_count"):
            row[key] = {"server": theirs and theirs.get(key)}
        row["counts_match"] = bool(ours and theirs) and all(
            row[key]["probe"] == row[key]["server"] for key in COUNTS)
        rows.append(row)
    gaps = [r["p95_ms"]["receipt_minus_ready"] for r in rows if r["p95_ms"]["receipt_minus_ready"] is not None]
    return {
        "probe_simulation_id": probe["manifest"]["simulation_id"], "fault": probe["manifest"]["fault"],
        "route_store": probe["manifest"].get("route_store"),
        "windows_probe_only": sum(r["server_metric_id"] is None for r in rows),
        "windows_server_only": sum(r["phase"] is None for r in rows),
        "windows_counts_match": sum(r["counts_match"] for r in rows),
        "windows_compared": sum(bool(r["phase"]) and r["server_metric_id"] is not None for r in rows),
        "receipt_minus_ready_ms": {"min": min(gaps, default=None), "max": max(gaps, default=None)},
        "windows": rows,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--probe", type=Path, required=True)
    parser.add_argument("--server", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = compare(json.loads(args.probe.read_text()), json.loads(args.server.read_text()) or [])
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    print(f"비교 창 {result['windows_compared']}개, 개수 일치 {result['windows_counts_match']}개, "
          f"측정기만 {result['windows_probe_only']} · 서버만 {result['windows_server_only']}, "
          f"수령-준비 p95 차이 {result['receipt_minus_ready_ms']}")


if __name__ == "__main__":
    main()
