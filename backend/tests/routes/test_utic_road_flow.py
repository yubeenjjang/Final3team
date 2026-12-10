"""Synthetic road observations only; no UTIC request is made."""

import asyncio
from datetime import datetime, timedelta, timezone

from api.services.utic_road_flow import RoadFlowCache, map_bus_candidates, normalize_records, resolve_standard_link_segments


NOW = datetime(2026, 12, 10, 3, tzinfo=timezone.utc)


def row(**changes):
    value = {"standard_link_id": "101", "speed_kmh": 22, "observed_at": NOW.isoformat()}
    value.update(changes)
    return value


def route():
    return [{"candidate_id": "bus", "legs": [{"mode": "bus", "duration_min": 8,
            "path": [[37.5, 126.99], [37.5, 127.0]]}]}]


PROOF = {"standard_link_id": "101",
         "start_node_id": "1", "end_node_id": "2", "road_grade": "ground"}


def test_normalization_rejects_stale_invalid_and_conflicting_links():
    assert normalize_records([row()], now=NOW)["101"]["speed_kmh"] == 22
    assert normalize_records([row(observed_at=(NOW - timedelta(minutes=16)).isoformat())], now=NOW) == {}
    assert normalize_records([row(speed_kmh=float("nan"))], now=NOW) == {}
    assert normalize_records([row(), row(speed_kmh=23), row()], now=NOW) == {}


def test_verified_identity_direction_grade_and_coverage():
    obs = normalize_records([row()], now=NOW)
    result = map_bus_candidates(route(), obs, {"bus": [[PROOF]]})[0]
    assert result["distance_coverage"] == result["time_coverage"] == 1
    assert result["observed_duration_min"] == 8
    assert result["observations"][0]["speed_kmh"] == 22
    assert result["road_congestion_score"] is None and not result["included_in_score"]
    for proof, reason in [(None, "unverified_link_identity"),
                          ({**PROOF, "end_node_id": None}, "unverified_link_identity"),
                          ({**PROOF, "road_grade": None}, "unverified_link_identity")]:
        item = map_bus_candidates(route(), obs, {"bus": [[proof]]})[0]
        assert item["distance_coverage"] == item["time_coverage"] == 0
        assert item["unobserved_reasons"][reason] == 1


def test_authoritative_map_resolver_checks_direction_grade_and_ambiguity():
    link = {**PROOF, "path": [[37.5, 126.99], [37.5, 127.0]]}
    candidate = route()
    assert resolve_standard_link_segments(candidate, [link])["bus"] == [[None]]
    candidate[0]["legs"][0]["verified_road_grade"] = "ground"
    proof = resolve_standard_link_segments(candidate, [link])
    assert proof["bus"] == [[PROOF]]
    assert map_bus_candidates(candidate, normalize_records([row()], now=NOW), proof)[0]["distance_coverage"] == 1
    for links in ([{**link, "path": list(reversed(link["path"]))}],
                  [{**link, "road_grade": "elevated"}], [link, {**link, "standard_link_id": "102"}]):
        assert resolve_standard_link_segments(candidate, links)["bus"] == [[None]]


def test_cache_deduplicates_and_never_serves_stale_after_failure():
    calls = []
    async def fetch():
        calls.append(1)
        await asyncio.sleep(0)
        if len(calls) > 1:
            raise TimeoutError
        return [row()]

    async def check():
        cache = RoadFlowCache(fetch)
        first = await asyncio.gather(cache.get(now=NOW), cache.get(now=NOW))
        assert len(calls) == 1 and all("101" in part for part in first)
        assert await cache.get(now=NOW + timedelta(seconds=61)) == {}
        assert len(calls) == 2
        assert await cache.get(now=NOW + timedelta(seconds=62)) == {}
        assert len(calls) == 2
    asyncio.run(check())
