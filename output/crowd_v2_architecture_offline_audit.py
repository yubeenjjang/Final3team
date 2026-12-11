"""Offline audit of three retained, deidentified route probes; no provider calls."""
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parent
SAMPLES = (
    "step09_1d3b_sample1_result.json",
    "step09_1d3b_sample2_result.json",
    "festival_live_probe_result.json",
)


def scoped_comparison(a, b):
    """Design gate for side-by-side information, never a route recommendation."""
    if not a.get("fresh") or not b.get("fresh"):
        return "information_only"
    if a.get("metric") != b.get("metric") or a.get("unit") != b.get("unit"):
        return "information_only"
    if a.get("source") != b.get("source") or a.get("source_time") != b.get("source_time"):
        return "information_only"
    if not a.get("verified_segment_ids") or not b.get("verified_segment_ids"):
        return "information_only"
    if not set(a["verified_segment_ids"]).intersection(b["verified_segment_ids"]):
        return "information_only"
    return "scope_limited_comparison_no_rank"


def main():
    rows = []
    for name in SAMPLES:
        data = json.loads((ROOT / name).read_text(encoding="utf-8"))
        candidates = data["candidates"]
        assert len(candidates) == data["candidate_count"]
        rows.append({
            "sample": name,
            "candidates": len(candidates),
            "access_missing": sum(bool(c["geometric_upper_P"].get("first_access_walk_missing") and c["geometric_upper_P"].get("last_access_walk_missing")) for c in candidates),
            "bus_containing": sum("bus" in c["modes"] for c in candidates),
            "all_fresh_geometric_eligible": data["all_fresh_upper_comparison"]["eligible_count"],
            "fresh_p_s_saved": sum(c.get("fresh_P") is not None and c.get("fresh_S") is not None for c in candidates),
            "area_code_only_candidates": sum(bool(c.get("area_codes")) for c in candidates),
            "verified_common_geometry_saved": False,
        })
    totals = {key: sum(row[key] for row in rows) for key in ("candidates", "access_missing", "bus_containing", "all_fresh_geometric_eligible", "fresh_p_s_saved")}
    assert totals == {"candidates": 41, "access_missing": 41, "bus_containing": 34, "all_fresh_geometric_eligible": 1, "fresh_p_s_saved": 0}

    base = {"fresh": True, "metric": "citydata_p", "unit": "level", "source": "citydata", "source_time": "fixed_t", "verified_segment_ids": ["seg1"]}
    tests = {
        "same_verified_segment": scoped_comparison(base, dict(base)),
        "different_segment": scoped_comparison(base, dict(base, verified_segment_ids=["seg2"])),
        "stale": scoped_comparison(base, dict(base, fresh=False)),
        "different_metric": scoped_comparison(base, dict(base, metric="topis_speed")),
        "different_timestamp": scoped_comparison(base, dict(base, source_time="other_t")),
        "area_only": scoped_comparison(base, dict(base, verified_segment_ids=[])),
    }
    assert list(tests.values()) == ["scope_limited_comparison_no_rank"] + ["information_only"] * 5
    print(json.dumps({"saved_probe_audit": rows, "totals": totals, "fixed_mock_gates": tests, "actual_C_comparable_count": None}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
