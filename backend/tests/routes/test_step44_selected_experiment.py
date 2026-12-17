from api.services.route_public_context import selected_experimental_evidence
from api.services.route_public_context import initial_experimental_evidence
from tests.routes.test_p9_real_routes import routes  # noqa: F401


def test_selected_experiment_keeps_operational_decision_and_ids():
    candidates = [
        {"candidate_id": "c1", "duration_min": 25, "transfers": 0, "legs": [
            {"mode": "walk", "duration_min": 4},
            {"mode": "subway", "duration_min": 10, "line": "1호선",
             "stops": [{"name": "서울역"}, {"name": "시청"}]}]},
        {"candidate_id": "c2", "duration_min": 28, "transfers": 1, "legs": [
            {"mode": "bus", "duration_min": 8, "line": "101"}]},
    ]
    result = selected_experimental_evidence(candidates, "c1")
    assert result["candidate_id"] == "c1"
    assert result["candidate_ids"] == ["c1", "c2"]
    assert result["onboard"]["proposal"]["candidate_id"] is None
    assert result["boarding_time_status"] == "unverified_access_or_wait_time"
    assert result["operational_recommendation_unchanged"] is True


def test_selected_experiment_rejects_foreign_candidate():
    import pytest
    with pytest.raises(ValueError, match="candidate_id_mismatch"):
        selected_experimental_evidence([{"candidate_id": "c1"}], "c2")


def test_real_route_selected_api_experiment_is_opt_in(routes, monkeypatch):
    from tests.routes.test_p9_real_routes import _BODY, _RETURN, _TOKEN
    from tests.routes.test_route_v2_api import _setup
    _setup(routes, monkeypatch)
    monkeypatch.setenv("APP_ENV", "local")
    ready = routes.client.post(_RETURN, json={**_BODY, "request_id": "step44-opt-in"})
    assert ready.status_code == 200
    assert "multisource_initial_experiment" not in ready.json()
    monkeypatch.setenv("ROUTE_MULTISOURCE_EXPERIMENT_ENABLED", "true")
    first = routes.client.post(_RETURN, json={**_BODY, "request_id": "step45-first"})
    assert first.status_code == 200
    assert first.json()["multisource_initial_experiment"]["candidate_ids"] == ["c1", "c2"]
    assert first.json()["multisource_initial_experiment"]["whole_route_crowding_claim"] is False
    url = f"{_RETURN}/{ready.json()['route_request_id']}"
    headers = {_TOKEN: ready.headers["X-Route-Access-Token"]}
    ordinary = routes.client.get(url, params={"candidate_id": "c1"}, headers=headers)
    assert ordinary.status_code == 200
    assert "multisource_experiment" not in ordinary.json()
    trial = routes.client.get(url, params={"candidate_id": "c1", "multisource_experiment": "true"}, headers=headers)
    assert trial.status_code == 200
    body = trial.json()
    assert body["multisource_experiment"]["candidate_id"] == "c1"
    assert body["multisource_experiment"]["operational_recommendation_unchanged"] is True
    assert body["recommended_candidate_id"] == ordinary.json()["recommended_candidate_id"]
    monkeypatch.setenv("APP_ENV", "prod")
    production = routes.client.get(url, params={"candidate_id": "c1", "multisource_experiment": "true"}, headers=headers)
    assert production.status_code == 200
    assert "multisource_experiment" not in production.json()


def test_initial_experiment_strict_history_and_operational_conflict(monkeypatch):
    def fake(leg, index):
        low = leg["line"] == "1호선"
        return {"status": "partial", "source": "q3", "direction": "상선",
                "board_station": "역", "slots": [{"time_slot": str(i), "value_pct": value}
                for i, value in enumerate(([40, 42] if low else [70, 75]))]}
    monkeypatch.setattr("api.services.subway_onboard_reference.evaluate_leg", fake)
    routes = [{"candidate_id": cid, "duration_min": duration, "transfers": 0,
               "legs": [{"mode": "subway", "line": line}]}
              for cid, duration, line in (("c1", 20, "1호선"), ("c2", 23, "2호선"))]
    result = initial_experimental_evidence(routes)
    # The legacy first-boarding winner is retained as evidence, but this
    # incomplete leg cannot outrank the staged comparison in the display contract.
    assert result["historical_first_boarding"]["candidate_id"] == "c1"
    assert result["experimental_candidate_id"] is None
    assert result["scope"] == "withheld"
    assert result["reason"] == "staged_selection_withheld"
    assert result["costs"]["c2"]["extra_minutes"] == 3
    assert result["whole_route_crowding_claim"] is False
    conflict = initial_experimental_evidence(routes, {"scope": "observed_segments", "candidate_id": "c2"})
    assert conflict["experimental_candidate_id"] is None
    assert conflict["reason"] == "live_historical_conflict"
