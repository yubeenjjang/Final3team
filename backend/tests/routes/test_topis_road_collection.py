"""One shared lookup across candidates; all calls are mock XML callbacks."""

import asyncio
from datetime import datetime, timedelta, timezone

from api.services.topis_road_collection import TopisRoadCollector


NOW = datetime(2026, 12, 10, tzinfo=timezone.utc)
LINK = {"standard_link_id": "201", "service_link_id": "101", "start_node_id": "1",
        "end_node_id": "2", "road_grade": "일반도로", "path": [[37.5, 126.99], [37.5, 127.0]]}
XML = b"<TrafficInfo><RESULT><CODE>INFO-000</CODE></RESULT><row><LINK_ID>101</LINK_ID><PRCS_SPD>22</PRCS_SPD><PRCS_TRV_TIME>180</PRCS_TRV_TIME></row></TrafficInfo>"


def candidate(code, grade="일반도로"):
    return {"candidate_id": code, "legs": [{"mode": "bus", "duration_min": 8,
            "verified_road_grade": grade, "path": [[37.5, 126.99], [37.5, 127.0]]}]}


def test_shared_link_cache_and_coverage():
    calls = []
    quotas = []
    async def fetch(service_id):
        calls.append(service_id)
        return XML
    def acquire():
        quotas.append(1)
        return True
    async def check():
        collector = TopisRoadCollector([LINK], fetch, acquire)
        first, concurrent = await asyncio.gather(
            collector.collect([candidate("a"), candidate("b")], now=NOW),
            collector.collect([candidate("b")], now=NOW),
        )
        assert first["external_api_calls"] == 1 and calls == ["101"] and len(quotas) == 1
        assert concurrent["external_api_calls"] == 0
        assert [x["distance_coverage"] for x in first["candidate_road_observations"]] == [1, 1]
        assert all(x["road_congestion_score"] is None for x in first["candidate_road_observations"])
        second = await collector.collect([candidate("b")], now=NOW + timedelta(seconds=10))
        assert second["external_api_calls"] == 0 and calls == ["101"]
    asyncio.run(check())


def test_missing_grade_and_failure_do_not_retry():
    calls = []
    async def fail(service_id):
        calls.append(service_id)
        raise TimeoutError
    async def check():
        collector = TopisRoadCollector([LINK], fail, lambda: True)
        missing = await collector.collect([candidate("a", None)], now=NOW)
        assert missing["external_api_calls"] == 0 and calls == []
        first = await collector.collect([candidate("a")], now=NOW)
        second = await collector.collect([candidate("b")], now=NOW + timedelta(seconds=10))
        assert first["external_api_calls"] == 1 and second["external_api_calls"] == 0
        assert len(calls) == 1
        assert second["candidate_road_observations"][0]["distance_coverage"] == 0
    asyncio.run(check())


def test_nine_unique_links_stop_at_eight_requests():
    links = []
    routes = []
    for index in range(9):
        lng = 126.9 + index * 0.02
        links.append({**LINK, "standard_link_id": str(200 + index), "service_link_id": str(100 + index),
                      "path": [[37.5, lng], [37.5, lng + 0.001]]})
        routes.append({"candidate_id": str(index), "legs": [{"mode": "bus", "duration_min": 2,
                       "verified_road_grade": "일반도로", "path": links[-1]["path"]}]})
    calls = []
    async def fetch(service_id):
        calls.append(service_id)
        return f"<TrafficInfo><RESULT><CODE>INFO-000</CODE></RESULT><row><link_id>{service_id}</link_id><prcs_spd>22</prcs_spd><prcs_trv_time>10</prcs_trv_time></row></TrafficInfo>".encode()
    async def check():
        result = await TopisRoadCollector(links, fetch, lambda: True).collect(routes, now=NOW)
        assert result["unique_verified_links"] == 9
        assert result["selected_links"] == result["external_api_calls"] == len(calls) == 8
        assert result["link_budget_exceeded"] is True
        assert result["candidate_road_observations"][-1]["distance_coverage"] == 0
    asyncio.run(check())
