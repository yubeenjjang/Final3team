"""Road link observations from the Seoul citydata response for one approved area."""

import asyncio
import os
from dataclasses import dataclass
from datetime import datetime
from math import isfinite
from urllib.parse import quote
from xml.etree import ElementTree

import httpx2

from api.services.site_metrics import measure_provider

from api.providers.quota import QuotaGuard
from api.providers.route_base import KST
from api.providers.tourapi import _KeyRedactor

_BASE_URL = httpx2.URL(scheme="http", host="openapi.seoul.go.kr", port=8088)
_LEVELS = {"원활", "서행", "정체"}


@dataclass(frozen=True)
class RoadLink:
    link_id: str
    name: str
    level: str
    speed_kmh: float
    coordinates: list[list[float]]  # GeoJSON [longitude, latitude]


@dataclass(frozen=True)
class RoadReading:
    area_code: str
    observed_at: datetime  # citydata road section time, not a per-link measurement time
    links: list[RoadLink]


def parse_road_response(body: bytes, area_code: str) -> RoadReading:
    root = ElementTree.fromstring(body)
    if root.tag != "SeoulRtd.citydata" or root.findtext("./RESULT/RESULT.CODE") != "INFO-000":
        raise ValueError("invalid citydata response")
    city = root.find("./CITYDATA")
    if city is None or city.findtext("AREA_CD") != area_code:
        raise ValueError("area code mismatch")
    road = city.find("ROAD_TRAFFIC_STTS")
    if road is None:
        raise ValueError("road section missing")
    raw_time = road.findtext("./AVG_ROAD_DATA/ROAD_TRAFFIC_TIME")
    if not raw_time:
        raise ValueError("road section time missing")
    observed_at = datetime.strptime(raw_time, "%Y-%m-%d %H:%M").replace(tzinfo=KST)
    links = []
    for item in road.findall("./ROAD_TRAFFIC_STTS"):
        link_id = item.findtext("LINK_ID")
        name = item.findtext("ROAD_NM") or "이름 없는 도로"
        level = item.findtext("IDX")
        raw_speed = item.findtext("SPD")
        raw_path = item.findtext("XYLIST")
        if not link_id or not link_id.isdecimal() or level not in _LEVELS or not raw_speed or not raw_path:
            raise ValueError("invalid road link")
        speed = float(raw_speed)
        if not isfinite(speed) or speed < 0 or speed > 200:
            raise ValueError("invalid road speed")
        coordinates = []
        for point in raw_path.split("|"):
            lng_text, lat_text = point.split("_")
            lng, lat = float(lng_text), float(lat_text)
            if not isfinite(lng) or not isfinite(lat) or not (126 <= lng <= 128 and 37 <= lat <= 38):
                raise ValueError("invalid road coordinate")
            coordinates.append([lng, lat])
        if len(coordinates) < 2:
            raise ValueError("road link has no line")
        links.append(RoadLink(link_id, name, level, speed, coordinates))
    if not links:
        raise ValueError("no road links")
    return RoadReading(area_code, observed_at, links)


class SeoulRoadTraffic:
    def __init__(self, *, transport: httpx2.AsyncBaseTransport | None = None) -> None:
        self._transport = transport

    async def fetch(self, area_code: str, quota: QuotaGuard) -> RoadReading:
        key = os.environ.get("SEOUL_OPEN_API_KEY")
        if not key:
            raise ValueError("Seoul API key unavailable")
        acquired = await asyncio.to_thread(quota.try_acquire, "seoul_citydata")
        if not acquired:
            raise ValueError("Seoul API quota exhausted")
        encoded = quote(key, safe="")
        redactor = _KeyRedactor(key, encoded)
        with redactor.protect_logs():
            url = _BASE_URL.copy_with(path=f"/{encoded}/xml/citydata/1/1/{area_code}")
            async with httpx2.AsyncClient(transport=self._transport, trust_env=False, timeout=3.0) as client:
                with measure_provider("seoul_road"):
                    response = await client.get(url, follow_redirects=False)
        if response.status_code != 200 or len(response.content) > 2_000_000:
            raise ValueError("invalid Seoul road response")
        return parse_road_response(response.content, area_code)
