"""Run the explicitly approved 1+2 Kakao Map probe; save aggregate evidence only."""

import json
import os
from collections import Counter
from pathlib import Path

from api.providers.kakao import KakaoClient
from api.providers.kakao_walk import enrich_access_walks
from api.providers.route_base import ProviderError, RouteQuery
from api.services.route_walk_population import map_walk_leg
from api.services.seoul_areas import load_catalog


ROOT = Path(__file__).resolve().parents[1]
RESULT = ROOT / "output" / "step09_1_kakao_probe_result.json"
if RESULT.exists():
    raise SystemExit("Probe result already exists; duplicate API calls are disabled")
for raw in (ROOT / ".env").read_text(encoding="utf-8-sig").splitlines():
    if raw.startswith("KAKAO_REST_API_KEY="):
        os.environ["KAKAO_REST_API_KEY"] = raw.split("=", 1)[1].strip().strip('"').strip("'")
os.environ["KAKAO_ACCESS_WALK_ENABLED"] = "false"

# Both endpoints are public landmarks, not a user's home address.
ORIGIN = (37.5663, 126.9779)  # Seoul City Hall
DESTINATION = (37.4979, 127.0276)  # Gangnam Station
calls = Counter()
report = {"sample": "Kakao public-landmark pair, independent from 2026-12-03 saved cases",
          "calls": {}, "status": "not_started", "candidates": [], "walk_enrichment": None,
          "tmap_calls": 0, "topis_calls": 0, "citydata_calls": 0,
          "shared_remaining_unverified_user_waived": True}


class WalkBudget:
    def try_acquire(self, provider):
        if provider != "kakao_walk" or calls["kakao_walk"] >= 2:
            return False
        return True


def geometry(candidate):
    catalog = load_catalog()
    total = potential = 0.0
    for leg in candidate["legs"]:
        if leg["mode"] != "walk":
            continue
        mapped = map_walk_leg(leg, catalog)
        if mapped["distance_m"] is None:
            return {"provided_geometry_m": None, "potential_area_m": None,
                    "potential_area_rate": None}
        total += mapped["distance_m"]
        potential += sum(mapped["area_distance_m"].values())
    return {"provided_geometry_m": round(total, 2), "potential_area_m": round(potential, 2),
            "potential_area_rate": round(potential / total, 4) if total else None}


try:
    client = KakaoClient()
    calls["kakao_publictraffic"] += 1
    result = client.query(RouteQuery(ORIGIN, DESTINATION))
    report["status"] = "ready"
    report["returned_candidates"] = len(result.candidates)
    for candidate in result.candidates:
        legs = candidate["legs"]
        buses = [leg for leg in legs if leg["mode"] == "bus"]
        report["candidates"].append({"candidate_id": candidate["candidate_id"],
            "modes": [leg["mode"] for leg in legs],
            "bus_segments": len(buses),
            "subway_segments": sum(leg["mode"] == "subway" for leg in legs),
            "bus_route_ids_available": sum(bool(leg.get("route_id")) for leg in buses),
            "bus_stop_ids_available": sum(bool(stop.get("id")) for leg in buses for stop in leg.get("stops", [])),
            "bus_stop_count": sum(len(leg.get("stops", [])) for leg in buses),
            "bus_paths_available": sum(len(leg.get("path") or []) >= 2 for leg in buses),
            "first_access_missing": legs[0]["mode"] != "walk",
            "last_access_missing": legs[-1]["mode"] != "walk",
            "walk_geometry": geometry(candidate)})

    selected = next((candidate for candidate in result.candidates
                     if (candidate["legs"][0]["mode"] != "walk"
                         or candidate["legs"][-1]["mode"] != "walk")
                     and any(leg["mode"] == "bus" for leg in candidate["legs"])), None)
    if selected is None:
        selected = next((candidate for candidate in result.candidates
                         if candidate["legs"][0]["mode"] != "walk"
                         or candidate["legs"][-1]["mode"] != "walk"), None)
    if selected is not None:
        before = geometry(selected)

        def get(path, params):
            if calls["kakao_walk"] >= 2:
                raise ValueError("approved walk-call ceiling reached")
            calls["kakao_walk"] += 1
            return client._get(path, params)

        enrich_access_walks([selected], ORIGIN, DESTINATION, get, WalkBudget())
        report["walk_enrichment"] = {"candidate_id": selected["candidate_id"],
            "before": before, "after": geometry(selected),
            "first_access_added": selected["legs"][0]["mode"] == "walk",
            "last_access_added": selected["legs"][-1]["mode"] == "walk",
            "whole_route_walk_scope": selected.get("walk_m_scope") == "whole_route"}
except ProviderError as error:
    report["status"] = f"provider_error_{error.kind}"
except Exception as error:
    report["status"] = f"verification_error_{type(error).__name__}"

report["calls"] = dict(calls)
RESULT.write_text(
    json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps(report, ensure_ascii=False))
