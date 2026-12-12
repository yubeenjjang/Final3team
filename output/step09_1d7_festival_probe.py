"""Approved one-shot public-place probe; persist only normalized diagnostics.

Run with PYTHONPATH=backend from repository root. Never persist supplier responses,
route geometry, vehicle IDs, credentials, or a person's location.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
from datetime import datetime
from pathlib import Path

from api.providers.kakao import KakaoClient
from api.providers.route_base import KST, RouteQuery
from output import step09_1d3b_live_probe as prior
from output.festival_live_probe import add_diagnostics


ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "output"
# Public fixture/approved mapping points, not a visitor's actual exit or home.
SAMPLES = {
    1: ("Seoul Lantern Festival Cheonggye Plaza to Jamsil Station",
        (37.569204, 126.977633), (37.513262, 127.100159)),
    2: ("Gwanghwamun Market south public point to Hongik University Station",
        (37.571625, 126.976768), (37.55679, 126.923708)),
}


def load_keys() -> None:
    # Do not print or store key values. Dedicated local quotas cap this probe;
    # they do not purport to reflect the team's shared remaining allowance.
    for line in (ROOT / ".env").read_text(encoding="utf-8-sig").splitlines():
        if line.startswith(("KAKAO_REST_API_KEY=", "SEOUL_OPEN_API_KEY=")):
            name, value = line.split("=", 1)
            os.environ[name] = value.strip().strip('"').strip("'")
    if not all(os.environ.get(name) for name in ("KAKAO_REST_API_KEY", "SEOUL_OPEN_API_KEY")):
        raise RuntimeError("required_key_missing")
    os.environ["KAKAO_ACCESS_WALK_ENABLED"] = "false"
    os.environ["ROUTE_QUOTA_FILE"] = str(OUT / ".step09_1d7_route_quota.json")
    os.environ["CROWD_QUOTA_FILE"] = str(OUT / ".step09_1d7_crowd_quota.json")
    os.environ["ROUTE_KAKAO_DAILY_LIMIT"] = "2"
    os.environ["CROWD_SEOUL_DAILY_LIMIT"] = "16"


async def measure(candidates: list[dict], report: dict) -> None:
    original = prior.SeoulCrowdService
    observations: list[dict] = []

    class RecordingService(original):
        async def get_area(self, area, *args, **kwargs):
            result = await super().get_area(area, *args, **kwargs)
            observed_at = result.data.observed_at if result.data is not None else None
            observations.append({
                "area_code": area.code,
                "status": result.status,
                "observed_at": observed_at.isoformat() if observed_at is not None else None,
                "age_minutes": round((datetime.now(KST) - observed_at).total_seconds() / 60, 2)
                if observed_at is not None else None,
                "latest_fetch_failed": result.latest_fetch_failed,
                "is_estimate": result.is_estimate,
            })
            return result

    prior.SeoulCrowdService = RecordingService
    try:
        await prior._measure(candidates, report)
    finally:
        prior.SeoulCrowdService = original
    report["area_observations"] = sorted(observations, key=lambda row: row["area_code"])
    await add_diagnostics(candidates, report)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("sample", type=int, choices=(1, 2))
    parser.add_argument("--approved-one-shot", action="store_true", required=True)
    sample = parser.parse_args().sample
    result_path = OUT / f"step09_1d7_sample{sample}_result.json"
    attempt_path = OUT / f".step09_1d7_sample{sample}_attempted"
    if result_path.exists() or attempt_path.exists():
        raise SystemExit("duplicate_probe_disabled")
    load_keys()
    attempt_path.write_text(datetime.now(KST).isoformat(), encoding="utf-8")
    label, origin, destination = SAMPLES[sample]
    report = {
        "sample": sample,
        "public_place_pair": label,
        "status": "started",
        "candidate_selection": "all_provider_candidates_before_citydata",
        "api_calls": {"kakao_publictraffic": 1, "seoul_citydata": 0, "other": 0},
        "candidates": [],
        "external_response_saved": False,
    }
    try:
        candidates = KakaoClient().query(RouteQuery(origin, destination)).candidates
        report["candidate_count"] = len(candidates)
        asyncio.run(measure(candidates, report))
        report["status"] = "complete"
    except Exception as exc:
        report["status"] = f"failed_{type(exc).__name__}"
    result_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({key: report.get(key) for key in
                      ("sample", "status", "candidate_count", "citydata_decision", "api_calls")},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
