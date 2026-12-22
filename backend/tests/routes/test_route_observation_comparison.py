from datetime import datetime, timedelta, timezone

import pytest

from api.services.route_observation_comparison import compare_observed_segments

NOW = datetime(2026, 12, 13, tzinfo=timezone.utc)


def evidence(candidate, levels, *, age=0):
    rows = [dict(source="seoul_citydata", area_id=str(i), status="available", level=level,
                 observed_at=(NOW - timedelta(minutes=age)).isoformat(),
                 distance_m=50, estimated_minutes=1) for i, level in enumerate(levels)]
    return dict(candidate_id=candidate, provided_walk_distance_m=100, provided_walk_minutes=2,
                distance_coverage=1, areas=rows, first_access_walk_missing=True,
                last_access_walk_missing=True)


def compare(walks, stations=()):
    return compare_observed_segments(["a", "b"], walks, stations, now=NOW, evidence_kind="synthetic")


def test_independent_opposite_and_counted_in_walk():
    a = evidence("a", ["여유"] * 2)
    b = evidence("b", ["보통"] * 2)
    stations = [dict(candidate_id=i, target_point_count=1,
                     points=[dict(row, status="deduplicated", reason="counted_in_walk")])
                for i, row in [("a", b["areas"][0]), ("b", a["areas"][0])]]
    result = compare([a, b], stations)
    assert result["pairs"] == [dict(left="a", right="b", P="left_lower", S="right_lower", conflict=True)]
    assert result["scope"] == "observed_segments_only"


@pytest.mark.parametrize("levels,relation", [(["보통", "보통"], "equal"),
                                             (["여유", "붐빔"], "crossing")])
def test_distribution_order(levels, relation):
    assert compare([evidence("a", levels), evidence("b", ["보통"] * 2)])["pairs"][0]["P"] == relation


@pytest.mark.parametrize("age,expected", [(45, "equal"), (46, "insufficient_coverage"),
                                          (-1, "insufficient_coverage")])
def test_freshness(age, expected):
    result = compare([evidence("a", ["보통"] * 2, age=age), evidence("b", ["보통"] * 2)])
    assert result["pairs"][0]["P"] == expected
    assert result["pairs"][0]["S"] == "insufficient_coverage"


def test_coverage_threshold_and_gap():
    a, b = (evidence(i, ["보통"] * 2) for i in ("a", "b"))
    for distance, expected in [(80, "equal"), (79, "coverage_gap"), (59, "insufficient_coverage")]:
        for row in a["areas"]:
            row["distance_m"] = distance / 2
        assert compare([a, b])["pairs"][0]["P"] == expected
    a["distance_coverage"] = None
    assert not compare([a, b])["candidates"]["a"]["P"]["coverage"]


def test_missing_and_duplicate_ids():
    a = evidence("a", ["붐빔"] * 2)
    assert compare([a])["candidates"]["b"]["P"]["denominator"] is None
    with pytest.raises(ValueError):
        compare([a, a])
