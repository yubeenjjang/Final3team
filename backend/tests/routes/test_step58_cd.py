"""STEP 58-1C/D local cache and unchanged 3-second API contract coverage."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest

from api.services import real_routes
from api.services import route_step46_open_data as open_data
from api.services import route_step47_multisource_selection as selection
from tests.routes.test_p9_real_routes import _BODY, _RETURN, _TOKEN, _body, _poll, routes


def test_sdot_cold_retry_and_single_initialization(tmp_path, monkeypatch):
    csv = tmp_path / "S_DOT_PEOPLE_fixture.csv"
    locations = tmp_path / "locations.xlsx"
    locations.touch()
    monkeypatch.setattr(open_data, "load_sdot_locations", lambda _: {
        "10": {"address": "fixture", "latitude": 37.57, "longitude": 126.98},
    })

    with pytest.raises(FileNotFoundError, match="no_sdot_csv_files"):
        selection.sdot_sensor_reliability_catalog(str(tmp_path), str(locations))
    header = ",".join(open_data.SDOT_EXPECTED_HEADER)
    csv.write_text(
        header + "\n"
        "12,SDOT001,0010,2026-11-02_11:10:00,fixture,gu,dong,\n"
        "bad,SDOT001,0010,2026-11-02_12:10:00,raw-region,gu,dong,\n",
        encoding="cp949",
    )
    parses = []
    original = open_data._parse_sdot_csv

    def count(path, **kwargs):
        parses.append(Path(path).name)
        return original(path, **kwargs)

    monkeypatch.setattr(open_data, "_parse_sdot_csv", count)
    barrier = Barrier(4)

    def load(_):
        barrier.wait(timeout=10)
        return selection.sdot_sensor_reliability_catalog(str(tmp_path), str(locations))

    with ThreadPoolExecutor(4) as pool:
        first, *remaining = pool.map(load, range(4))
    assert all(result is first for result in remaining)
    assert parses == [csv.name]
    assert first["sensors"]["10"]["observed_operating_hours"] == 2
    assert first["sensors"]["10"]["region_type"] == "raw-region"
    assert first["hourly_stats"]["10", "weekday", 11]["mean_visitor_count"] == 12
    audit = open_data.audit_sdot_bundle(tmp_path, locations)
    assert (audit["total_valid_rows"], audit["total_rejected_rows"]) == (1, 1)
    assert "_sensor_activity" not in audit


def test_a04_a05_ready_keeps_primary_candidates_without_additional_query(routes):
    assert real_routes._SYNC_WAIT_S == 3
    response = routes.client.post(_RETURN, json=_BODY)
    ready = _body(response, 200)
    final = _body(routes.client.get(
        f"{_RETURN}/{ready['route_request_id']}",
        headers={_TOKEN: response.headers[_TOKEN]},
    ), 200)
    assert ready["route_status"] == final["route_status"] == "ready"
    assert ready["route_candidates"] == final["route_candidates"]
    assert ready["nearby_crowd_decision"] == final["nearby_crowd_decision"]
    assert routes.quota.calls == ["tmap"]
    assert len(routes.tmap.queries) == 1
    assert not routes.kakao.queries


def test_a05_secondary_inflight_at_default_deadline_has_no_route_or_retry(routes):
    from threading import Event

    assert real_routes._SYNC_WAIT_S == 3
    routes.tmap.error = "temporary"
    routes.kakao.gate = Event()
    queued = _body(routes.client.post(_RETURN, json=_BODY), 202)
    assert routes.kakao.entered.is_set()
    routes.kakao.gate.set()
    routes.finish(queued["route_request_id"])
    final = _poll(routes, queued)
    assert final["route_status"] == "unavailable"
    assert final["error"]["code"] == "ROUTE_SECONDARY_SYNC_ONLY"
    assert "route_candidates" not in final
    assert _poll(routes, queued) == final
    assert _body(routes.client.post(_RETURN, json=_BODY), 202) == queued
    assert routes.quota.calls == ["tmap", "kakao"]
    assert len(routes.tmap.queries) == len(routes.kakao.queries) == 1
