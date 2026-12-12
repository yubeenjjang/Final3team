"""Offline-only audit of saved, anonymized return-route observations."""
from __future__ import annotations

import itertools
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "output"
GEOMETRIC = (
    ("12-11_gangnam_jamsil", "step09_1d3b_sample1_result.json"),
    ("12-11_gwanghwamun_hongik", "step09_1d3b_sample2_result.json"),
    ("12-11_festival_gwanghwamun_seoul", "festival_live_probe_result.json"),
    ("12-13_lantern_jamsil", "step09_1d7_sample1_result.json"),
    ("12-13_market_hongik", "step09_1d7_sample2_result.json"),
)
MIN_COVERAGE = 0.60
MAX_GAP = 0.20


def eligible(candidate: dict, signal: str) -> bool:
    if signal == "P":
        evidence = candidate["geometric_upper_P"]
        return (evidence.get("status") == "available"
                and evidence.get("p_partial_score") is not None
                and (evidence.get("provided_walk_distance_m") or 0) > 0
                and (evidence.get("provided_walk_minutes") or 0) > 0
                and (evidence.get("distance_coverage") or 0) >= MIN_COVERAGE
                and (evidence.get("time_coverage") or 0) >= MIN_COVERAGE)
    evidence = candidate["geometric_upper_S"]
    return (evidence.get("status") == "available"
            and evidence.get("s_partial_score") is not None
            and evidence.get("scored_point_count", 0) > 0
            and (evidence.get("population_observation_rate") or 0) >= MIN_COVERAGE)


def fair_pair(left: dict, right: dict, signal: str) -> bool:
    keys = ("distance_coverage", "time_coverage") if signal == "P" else ("population_observation_rate",)
    source = "geometric_upper_P" if signal == "P" else "geometric_upper_S"
    return all(abs(left[source][key] - right[source][key]) <= MAX_GAP + 1e-9 for key in keys)


def mode(candidate: dict) -> tuple[str, ...]:
    return tuple(sorted(set(candidate["modes"])))


def audit_request(label: str, filename: str) -> dict:
    source = json.loads((OUT / filename).read_text(encoding="utf-8"))
    candidates = source["candidates"]
    by_signal = {}
    for signal in ("P", "S"):
        passed = [item for item in candidates if eligible(item, signal)]
        pairs = [(a, b) for a, b in itertools.combinations(passed, 2) if fair_pair(a, b, signal)]
        same_mode = [(a, b) for a, b in pairs if mode(a) == mode(b)]
        by_signal[signal] = {
            "individual_geometric_candidates": len(passed),
            "fair_pair_count_any_mode": len(pairs),
            "fair_pair_candidate_count_any_mode": len({x["id"] for pair in pairs for x in pair}),
            "fair_pair_count_same_mode": len(same_mode),
            "fair_pair_candidate_count_same_mode": len({x["id"] for pair in same_mode for x in pair}),
        }
    area_pairs = [
        (a, b, set(a["area_codes"]) & set(b["area_codes"]))
        for a, b in itertools.combinations(candidates, 2)
    ]
    common_nonempty = [pair for pair in area_pairs if pair[2]]
    return {
        "request": label,
        "candidate_count": len(candidates),
        "integrated_geometric_candidates": source["all_fresh_upper_comparison"]["eligible_count"],
        "P": by_signal["P"],
        "S": by_signal["S"],
        "pairs_with_any_common_area_upper_bound": len(common_nonempty),
        "pairs_with_exactly_one_common_area_upper_bound": sum(len(pair[2]) == 1 for pair in common_nonempty),
        "all_candidate_common_areas": source["area_diagnostics"]["common_candidate_area_codes"],
        "citydata_calls": source["api_calls"]["seoul_citydata"],
        "note": "Area codes mix P/S targets; pairwise overlap is only an upper bound, not shared observed length or score.",
    }


def fresh_audit() -> dict:
    # 12/03 values survive only in the earlier report's derived table; its
    # area grades, candidate-area weights, and scores were not retained.
    december_03 = [
        {"id": "c1", "P_distance": 1.0, "P_time": 1.0, "S": .75},
        {"id": "c2", "P_distance": .8711, "P_time": .8711, "S": 1.0},
        {"id": "c3", "P_distance": .6196, "P_time": .60, "S": .6667},
    ]
    saved = json.loads((OUT / "step09_1b_live_probe_second_result.json").read_text(encoding="utf-8"))
    december_10 = [
        {"id": item["id"], "P_distance": item["P_distance_rate"],
         "P_time": item["P_time_rate"], "S": item["S_rate"]}
        for item in saved["candidates"]
    ]
    requests = []
    for label, rows in (("12-03", december_03), ("12-10", december_10)):
        counts = {}
        for signal, keys in (("P", ("P_distance", "P_time")), ("S", ("S",))):
            passed = [row for row in rows if all(row[key] is not None and row[key] >= MIN_COVERAGE for key in keys)]
            pairs = [(left["id"], right["id"]) for left, right in itertools.combinations(passed, 2)
                     if all(abs(left[key] - right[key]) <= MAX_GAP + 1e-9 for key in keys)]
            counts[signal] = {"individual_coverage_candidates": len(passed), "fair_pairs": pairs,
                              "winner": None, "winner_reason": "score_or_comparable_pair_unavailable"}
        requests.append({"request": label, "candidate_count": len(rows), "signals": counts})
    assert [item["signals"]["P"]["fair_pairs"] for item in requests] == [[("c1", "c2")], []]
    assert [item["signals"]["S"]["fair_pairs"] for item in requests] == [[("c1", "c3")], []]
    return {"kind": "historical_fresh_at_collection_time_not_geometric_upper",
            "requests": requests, "candidate_count": 6, "integrated_recommendations": 0,
            "december_03_source": "CROWD_V2_STEP09_1D_3_A_RECOMMENDATION_FAILURE_ANALYSIS.md",
            "december_10_source": "step09_1b_live_probe_second_result.json",
            "note": "12/03 candidate score and per-area vectors not retained; 12/10 has only one individual P/S eligible candidate."}


def main() -> None:
    requests = [audit_request(*entry) for entry in GEOMETRIC]
    assert sum(row["candidate_count"] for row in requests) == 70
    result = {
        "kind": "offline_saved_geometric_upper_bound",
        "requests": requests,
        "total_candidates": 70,
        "total_requests": 5,
        "actual_fresh_subset": fresh_audit(),
    }
    (OUT / "step09_1d7_type_comparison_audit_result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    for row in requests:
        print(row["request"], row["candidate_count"], row["integrated_geometric_candidates"],
              row["P"], row["S"], row["pairs_with_any_common_area_upper_bound"])


if __name__ == "__main__":
    main()
