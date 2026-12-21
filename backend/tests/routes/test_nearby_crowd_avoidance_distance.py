from types import SimpleNamespace

from api.services import route_nearby_crowd as nearby


def test_avoidance_requires_improvement_over_baseline(monkeypatch):
    area = SimpleNamespace(code="crowded")
    monkeypatch.setattr(nearby.metro_map, "load_catalog", lambda: SimpleNamespace(areas=[area]))
    monkeypatch.setattr(
        nearby.metro_map, "_map_area",
        lambda point, areas: ([area], 0, None) if point["lng"] < 0.001 else ([], None, "outside_area"),
    )
    monkeypatch.setattr(nearby, "has_verified_festival_walk", lambda *args: True)
    nearby._AREA_MAP_CACHE.clear()

    def route(cid, points):
        return {"candidate_id": cid, "legs": [{"mode": "walk", "path": points}]}

    baseline = route("base", [[37.0, 0.0], [37.0, 0.0008]])
    better = route("better", [[37.0, 0.0008], [37.0, 0.002]])
    worse = route("worse", [[37.0, 0.0], [37.0, 0.0006]])
    connected = [{"candidate_id": "base", "duration_min": 10, "level": "붐빔"}]
    observed = {("subway", "1"): (area, {"level": "붐빔"})}

    def decision(alternative):
        rows = [dict(connected[0]), {
            "candidate_id": alternative["candidate_id"], "duration_min": 11,
            "reason": "outside_observed_area", "facility": {"mode": "subway"},
            "unmapped_candidate": alternative,
        }]
        return nearby._try_crowd_zone_avoidance(
            rows, connected, observed, "visit", 37.0, 0.0, None, 10,
            {"base": baseline, alternative["candidate_id"]: alternative},
        )

    assert decision(better)["recommended_candidate_id"] == "better"
    assert decision(worse) is None
