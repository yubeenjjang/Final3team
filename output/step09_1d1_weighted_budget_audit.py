"""Offline weighted P distance/time and S point budget audit; no service calls.

This is synthetic geometry, not a reconstruction of the stored Kakao routes.
"""

import itertools
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
BUDGET = 8
AREAS = tuple("abcdefghijkl")


def scenario(heavy: str, *, time_reverse: bool = False):
    rows = {name: {} for name in "ABC"}
    for code in "abcdefgh":
        weighted = code in heavy
        rows["A"][code] = (210 if weighted else 50,
                           (1 if weighted else 4.5) if time_reverse else (4.5 if weighted else 1),
                           4 if weighted else 1)
    for name, codes in (("B", "ij"), ("C", "kl")):
        rows[name] = {code: (100, 1, 1) for code in codes}
    return rows


def measure(rows, selected):
    coverage = {}
    for name, weights in rows.items():
        coverage[name] = {
            signal: round(sum(value[index] for code, value in weights.items() if code in selected)
                          / sum(value[index] for value in weights.values()), 4)
            for index, signal in enumerate(("P_distance", "P_time", "S_points"))
        }
    eligible = [name for name, signals in coverage.items() if all(value >= 0.6 for value in signals.values())]
    fair_pairs = sum(all(abs(coverage[a][signal] - coverage[b][signal]) <= 0.2 + 1e-9
                         for signal in ("P_distance", "P_time", "S_points"))
                     for a, b in itertools.combinations(eligible, 2))
    return {"selected": sorted(selected), "lookup_count": len(selected),
            "coverage": coverage, "eligible_candidates": eligible, "fair_pairs": fair_pairs,
            "minimum_coverage": min(value for signals in coverage.values() for value in signals.values()),
            "max_gap": max(max(coverage[name][signal] for name in coverage)
                           - min(coverage[name][signal] for name in coverage)
                           for signal in ("P_distance", "P_time", "S_points"))}


def objective(result):
    # Prefer all candidates observable before pairs among a selected subset.
    return (len(result["eligible_candidates"]), result["fair_pairs"],
            result["minimum_coverage"],
            sum(value for signals in result["coverage"].values() for value in signals.values()))


def best_subset(rows):
    return max((measure(rows, set(codes)) for codes in itertools.combinations(AREAS, BUDGET)),
               key=lambda row: (objective(row), tuple(row["selected"])))


def round_robin(rows):
    remaining = {name: list(weights) for name, weights in rows.items()}
    selected = set()
    while len(selected) < BUDGET:
        changed = False
        for name in sorted(remaining):
            if remaining[name]:
                selected.add(remaining[name].pop(0))
                changed = True
            if len(selected) == BUDGET:
                break
        if not changed:
            break
    return measure(rows, selected)


def run():
    cases = {
        "heavy_late": scenario("efgh"),
        "heavy_early": scenario("abcd"),
        "distance_time_conflict": scenario("efgh", time_reverse=True),
    }
    result = {"basis": "fixed synthetic weights; no actual route geometry or freshness",
              "budget": BUDGET, "external_api_calls": 0, "cases": {}}
    for name, rows in cases.items():
        result["cases"][name] = {
            "weights": rows,
            "current_budget_exceeded": measure(rows, set()),
            "simple_round_robin": round_robin(rows),
            "exact_offline_oracle": best_subset(rows),
        }
        assert all(row["lookup_count"] <= BUDGET for key, row in result["cases"][name].items()
                   if key != "weights")
    assert result["cases"]["heavy_late"]["simple_round_robin"]["eligible_candidates"] == ["B", "C"]
    assert result["cases"]["heavy_late"]["exact_offline_oracle"]["eligible_candidates"] == ["A", "B", "C"]
    assert result["cases"]["distance_time_conflict"]["exact_offline_oracle"]["eligible_candidates"] != ["A", "B", "C"]
    target = ROOT / "output" / "step09_1d1_weighted_budget_audit_result.json"
    target.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


if __name__ == "__main__":
    result = run()
    print(json.dumps({case: {method: {key: value for key, value in row.items() if key != "coverage"}
                             for method, row in methods.items() if method != "weights"}
                      for case, methods in result["cases"].items()}, ensure_ascii=False))
