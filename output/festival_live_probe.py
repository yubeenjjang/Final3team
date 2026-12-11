"""One approved festival route; persist only anonymized diagnostics, never geometry."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from api.providers.kakao import KakaoClient
from api.providers.route_base import KST, RouteQuery
from api.services.metro_station_access import load_stations
from api.services.route_station_population import evaluate_station_population
from api.services.route_walk_population import map_walk_leg
from api.services.seoul_areas import load_catalog
from output.step09_1d3b_live_probe import _measure

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "output"
RESULT = OUTPUT / "festival_live_probe_result.json"
ATTEMPT = OUTPUT / ".festival_live_probe_attempted"
# Public Gwanghwamun Square landmark centroid and Seoul Station line-1 master point.
ORIGIN = (37.5734095, 126.9769211)
DESTINATION = (37.556228, 126.972135)


def load_keys() -> None:
    for line in (ROOT / ".env").read_text(encoding="utf-8-sig").splitlines():
        if line.startswith(("KAKAO_REST_API_KEY=", "SEOUL_OPEN_API_KEY=")):
            name, value = line.split("=", 1)
            os.environ[name] = value.strip().strip('"').strip("'")
    if not all(os.environ.get(name) for name in ("KAKAO_REST_API_KEY", "SEOUL_OPEN_API_KEY")):
        raise RuntimeError("required_api_key_missing")
    os.environ["KAKAO_ACCESS_WALK_ENABLED"] = "false"
    os.environ["CROWD_QUOTA_FILE"] = str(OUTPUT / ".festival_live_crowd_quota.json")
    os.environ["CROWD_SEOUL_DAILY_LIMIT"] = "8"


async def add_diagnostics(candidates: list[dict], report: dict) -> None:
    catalog = load_catalog()
    now = datetime.now(KST)

    async def all_fresh(_):
        return SimpleNamespace(status="ok", data=SimpleNamespace(congest_level="보통", observed_at=now))

    station = await evaluate_station_population(candidates, all_fresh, provider="kakao",
                                                catalog=catalog, stations=load_stations(), now=now)
    for candidate, station_item, item in zip(candidates, station, report["candidates"], strict=True):
        overlap_pairs: dict[str, float] = {}
        for leg in candidate.get("legs", []):
            if leg.get("mode") != "walk":
                continue
            for pair, distance in map_walk_leg(leg, catalog).get("overlap_area_pairs_m", {}).items():
                overlap_pairs[pair] = round(overlap_pairs.get(pair, 0.0) + distance, 2)
        item["overlap_area_pairs_m"] = overlap_pairs
        item["station_match_failure_reason_count"] = station_item["station_match_failure_reason_count"]
        item["access_walk_restoration"] = "skipped_unverified_entrance_or_boarding_point"
    report["api_calls"]["kakao_walk"] = 0
    report["access_walk_restoration_status"] = "not_attempted_no_independent_endpoint_evidence"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--approved-one-shot", action="store_true", required=True)
    parser.parse_args()
    if RESULT.exists() or ATTEMPT.exists():
        raise SystemExit("duplicate_probe_disabled")
    load_keys()
    ATTEMPT.write_text(datetime.now(KST).isoformat(), encoding="utf-8")
    report = {
        "sample": "2026_seoul_light_gwanghwamun_to_seoul_station",
        "public_place_pair": "Gwanghwamun Square to Seoul Station",
        "festival_schedule": "2026-12-11 to 2027-01-10, daily evening; request may precede opening hour",
        "status": "started", "candidate_selection": "all_provider_candidates_before_citydata",
        "api_calls": {"kakao_publictraffic": 1, "kakao_walk": 0, "seoul_citydata": 0, "tmap": 0},
        "candidates": [], "external_response_saved": False,
    }
    try:
        candidates = KakaoClient().query(RouteQuery(ORIGIN, DESTINATION)).candidates
        report["candidate_count"] = len(candidates)
        asyncio.run(_measure(candidates, report))
        asyncio.run(add_diagnostics(candidates, report))
        report["status"] = "complete"
    except Exception as error:
        report["status"] = f"failed_{type(error).__name__}"
    RESULT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({key: report.get(key) for key in
                      ("sample", "status", "candidate_count", "citydata_decision", "api_calls")},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
