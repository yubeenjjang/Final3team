"""Shared UTIC snapshot supplies reference information without another request."""

import asyncio
from datetime import datetime, timedelta, timezone

from api.providers.traffic_incidents import Incident, IncidentReading, MemoryUticSnapshotStore
from api.services.route_traffic_context import route_reference_incidents

NOW = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)
ROUTE = {"legs": [{"mode": "bus", "path": [[37.5, 127.0], [37.5, 127.01]]}]}


def test_nearby_incident_is_reference_only_and_old_snapshot_is_hidden():
    store = MemoryUticSnapshotStore()
    event = Incident("construction", "주변 공사", 37.5002, 127.005, NOW - timedelta(minutes=2),
                     NOW + timedelta(minutes=10), "police_incident", "123")
    asyncio.run(store.save(IncidentReading("police_incident", NOW, [event])))
    result = asyncio.run(route_reference_incidents(ROUTE, store, now=NOW))
    assert result["status"] == "available"
    assert result["items"][0]["impact"] == "nearby_unverified"
    assert result["items"][0]["distance_m"] < 200
    assert "score" not in result
    future = Incident("control", "아직 시작하지 않은 통제", 37.5002, 127.005,
                      NOW + timedelta(minutes=1), NOW + timedelta(minutes=10), "police_incident", "124")
    asyncio.run(store.save(IncidentReading("police_incident", NOW, [event, future])))
    assert [item["title"] for item in asyncio.run(route_reference_incidents(ROUTE, store, now=NOW))["items"]] == ["주변 공사"]
    stale = asyncio.run(route_reference_incidents(ROUTE, store, now=NOW + timedelta(minutes=3)))
    assert stale["status"] == "stale" and stale["items"] == []


def test_missing_and_failed_snapshot_are_distinct():
    assert asyncio.run(route_reference_incidents(ROUTE, None, now=NOW))["status"] == "unknown"

    class FailedStore:
        async def read(self):
            raise OSError("mock store failure")

    assert asyncio.run(route_reference_incidents(ROUTE, FailedStore(), now=NOW))["status"] == "failed"

    class SlowStore:
        async def read(self):
            await asyncio.sleep(1)

    assert asyncio.run(route_reference_incidents(ROUTE, SlowStore(), now=NOW))["status"] == "timeout"


def test_batch_isolates_candidates_and_expires_details():
    from api.services.route_traffic_context import prepare_incidents, selected_incidents

    class Snapshot:
        reads = 0

        async def read(self):
            self.reads += 1
            return IncidentReading("police_incident", NOW, [
                Incident(kind, kind, 37.5002, 127.005, None, NOW + timedelta(seconds=10),
                         "police_incident", "not-retained")
                for kind in ("construction", "accident", "control")])

    store = Snapshot()
    results = asyncio.run(prepare_incidents([
        dict(ROUTE, candidate_id="a"),
        dict(candidate_id="b", legs=[dict(mode="car", path=[[37.6,127], [37.6,127.01]])]),
        dict(candidate_id="c", legs=[dict(mode="walk", path=ROUTE["legs"][0]["path"])]),
    ], store, now=NOW))
    assert store.reads == 1 and len(results["a"]["items"]) == 3
    assert results["b"]["items"] == [] and results["c"]["status"] == "unsupported"
    assert "not-retained" not in repr(results) and "path" not in repr(results)
    assert not selected_incidents(results["a"], now=NOW + timedelta(seconds=10))["items"]
    assert selected_incidents(results["a"], now=NOW + timedelta(seconds=121))["status"] == "stale"
    assert len(results["a"]["items"]) == 3


def test_segment_filter_rejects_invalid_gaps_and_far_points():
    store = MemoryUticSnapshotStore()
    items = [Incident("accident", str(i), lat, 127.005, None, None, "police_incident", None)
             for i, lat in enumerate([37.50179, 37.50181])]
    asyncio.run(store.save(IncidentReading("police_incident", NOW, items)))
    result = asyncio.run(route_reference_incidents(ROUTE, store, now=NOW))
    assert [row["title"] for row in result["items"]] == ["0"]
    broken = {"legs": [{"mode": "bus", "path": [[37.5, 127], None, [37.5, 127.01]]}]}
    assert asyncio.run(route_reference_incidents(broken, store, now=NOW))["status"] == "unsupported"
