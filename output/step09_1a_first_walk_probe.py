"""One approved Kakao transit request and one first-access walk request, no retry."""

import json
import os
from pathlib import Path

from api.providers.kakao import KakaoClient
from api.providers.kakao_walk import _near, _point, _walk_leg_result
from api.providers.route_base import ProviderError, RouteQuery


ROOT = Path(__file__).resolve().parents[1]
RESULT = ROOT / "output" / "step09_1a_first_walk_probe_result.json"
if RESULT.exists():
    raise SystemExit("Probe result already exists; duplicate API calls are disabled")
for raw in (ROOT / ".env").read_text(encoding="utf-8-sig").splitlines():
    if raw.startswith("KAKAO_REST_API_KEY="):
        os.environ["KAKAO_REST_API_KEY"] = raw.split("=", 1)[1].strip().strip('"').strip("'")
os.environ["KAKAO_ACCESS_WALK_ENABLED"] = "false"

origin = (37.5663, 126.9779)  # Seoul City Hall, public landmark
destination = (37.4979, 127.0276)  # Gangnam Station, public landmark
calls = {"kakao_publictraffic": 0, "kakao_walk": 0}
report = {"calls": calls, "candidate_id": None, "first_access_status": "unobserved",
          "first_access_reason": "not_started", "distance_m": None, "duration_min": None,
          "request_endpoint_distance_m": None}

try:
    client = KakaoClient()
    calls["kakao_publictraffic"] = 1
    result = client.query(RouteQuery(origin, destination))
    selected = next((item for item in result.candidates if item["legs"][0]["mode"] == "bus"), None)
    if selected is None:
        report["first_access_reason"] = "no_bus_candidate"
    else:
        report["candidate_id"] = selected["candidate_id"]
        path = selected["legs"][0].get("path")
        endpoint = _point(path[0]) if isinstance(path, list) and path else None
        if endpoint is None:
            report["first_access_reason"] = "transit_endpoint_invalid"
        elif _near(origin, endpoint):
            report["first_access_reason"] = "same_point"
        else:
            from api.services.seoul_areas import point_distance_m
            report["request_endpoint_distance_m"] = round(point_distance_m(*origin, *endpoint), 2)
            calls["kakao_walk"] = 1
            body = client._get("/v2/routing/walk", {"start_x": origin[1], "start_y": origin[0],
                                                        "end_x": endpoint[1], "end_y": endpoint[0]})
            walk, reason = _walk_leg_result(body, origin, endpoint)
            report["first_access_status"] = "verified" if walk else "unobserved"
            report["first_access_reason"] = reason
            if walk:
                report["distance_m"] = walk["distance_m"]
                report["duration_min"] = walk["duration_min"]
except ProviderError as error:
    report["first_access_reason"] = f"api_{error.kind}"
except Exception as error:
    report["first_access_reason"] = f"verification_error_{type(error).__name__}"

RESULT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps(report, ensure_ascii=False))
