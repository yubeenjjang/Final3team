"""Optional TOPIS road observations for return-route reference details only."""

import os
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote

import httpx2

from api.services.site_metrics import measure_provider

from api.providers.quota import QuotaGuard
from api.providers.seoul_road_traffic import _BASE_URL
from api.providers.tourapi import _KeyRedactor
from api.services.bus_route_link_map import load_bus_route_catalog
from api.services.topis_boarded_catalog import load_topis_boarded_groups
from api.services.topis_road_catalog import load_topis_links
from api.services.topis_road_collection import TopisRoadCollector


def enabled() -> bool:
    return os.environ.get("ROUTE_TOPIS_ROAD_ENABLED", "false").strip().lower() in {"1", "true", "yes", "on"}


@lru_cache(maxsize=1)
def _services(folder_name: str, key: str):
    folder = Path(folder_name)
    roads = load_topis_links(folder / "service_links.csv", folder / "standard_links.csv",
                             folder / "service_link_vertices.csv")
    groups, unmatched = load_topis_boarded_groups(
        folder / "service_links.csv", folder / "standard_links.csv",
        folder / "service_link_vertices.csv", roads)
    bus = load_bus_route_catalog(folder)
    quota = QuotaGuard(info=True)  # shared with existing TOPIS incident requests

    async def fetch_xml(service_id: str) -> bytes:
        if not service_id.isdecimal() or len(service_id) > 12:
            raise ValueError("invalid service link ID")
        encoded = quote(key, safe="")
        redactor = _KeyRedactor(key, encoded)
        with redactor.protect_logs():
            url = _BASE_URL.copy_with(path=f"/{encoded}/xml/TrafficInfo/1/1/{service_id}")
            async with httpx2.AsyncClient(trust_env=False, timeout=3.0) as client:
                with measure_provider("seoul_road"):
                    response = await client.get(url, follow_redirects=False)
        if response.status_code != 200 or len(response.content) > 200_000:
            raise ValueError("invalid TOPIS response")
        return response.content

    return TopisRoadCollector(roads, fetch_xml, lambda: quota.try_acquire("seoul_topis"),
                              boarded_groups=groups, unmatched_reasons=unmatched), bus


async def route_road_observations(candidates, *, allow_external: bool = True):
    if not allow_external or not enabled():
        return {"status": "disabled", "source": "seoul_topis", "candidate_road_observations": [],
                "external_api_calls": 0}
    # Kakao selection summaries deliberately omit geometry. Do not load the
    # full road catalog or request traffic without a verifiable provider path.
    bus_legs = [leg for candidate in candidates for leg in candidate.get("legs") or []
                if leg.get("mode") == "bus"]
    if not any(isinstance(leg.get("path"), list) and len(leg["path"]) >= 2 for leg in bus_legs):
        return {"status": "unsupported", "source": "seoul_topis",
                "reason": "missing_bus_geometry" if bus_legs else "no_bus_leg",
                "candidate_road_observations": [], "external_api_calls": 0}
    key = os.environ.get("SEOUL_OPEN_API_KEY")
    folder = os.environ.get("ROUTE_TOPIS_ROAD_DATA_DIR")
    if not key or not folder:
        return {"status": "unavailable", "source": "seoul_topis", "candidate_road_observations": [],
                "external_api_calls": 0}
    try:
        collector, bus = _services(folder, key)
        result = await collector.collect_boarded(candidates, bus)
        return {"status": "available", **result}
    except TimeoutError:
        status = "timeout"
    except Exception:
        status = "failed"
    return {"status": status, "source": "seoul_topis", "candidate_road_observations": [],
            "external_api_calls": 0}
