"""Offline coverage gate audit. Historic figures remain historic, not live data."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
saved = json.loads((ROOT / "step09_1b_live_probe_second_result.json").read_text(encoding="utf-8"))

# 12/03 figures are transcribed from STEP 09-1D-3-A's saved actual report.
# P/S crowd scores and original geometry were not retained for this request.
historical = [
    {"id": "c1", "P_time": 1.0, "P_distance": 1.0, "S": 0.75, "P_score": None, "S_score": None},
    {"id": "c2", "P_time": 0.8711, "P_distance": 0.8711, "S": 1.0, "P_score": None, "S_score": None},
    {"id": "c3", "P_time": 0.60, "P_distance": 0.6196, "S": 4 / 6, "P_score": None, "S_score": None},
]
live10 = [
    {"id": row["id"], "P_time": row["P_time_rate"], "P_distance": row["P_distance_rate"],
     "S": row["S_rate"], "P_score": row["p_score"], "S_score": row["s_score"]}
    for row in saved["candidates"]
]


def gate(rows, threshold, gap):
    eligible = [row for row in rows if all(isinstance(row[key], (int, float)) and row[key] >= threshold
                                             for key in ("P_time", "P_distance", "S"))
                and isinstance(row["P_score"], (int, float))
                and isinstance(row["S_score"], (int, float))]
    structural = [row for row in rows if all(isinstance(row[key], (int, float)) and row[key] >= threshold
                                               for key in ("P_time", "P_distance", "S"))]
    def balanced(group):
        return len(group) >= 2 and all(max(row[key] for row in group) - min(row[key] for row in group) <= gap + 1e-9
                                       for key in ("P_time", "P_distance", "S"))
    return {"threshold": threshold, "gap": gap,
            "coverage_eligible_ids": [row["id"] for row in structural],
            "coverage_gate_pass": balanced(structural),
            "score_observed_ids": [row["id"] for row in eligible],
            "score_gate_pass": balanced(eligible),
            "whole_route_walk_known": False}


scenarios = [(0.6, 0.2), (0.6, 0.25), (0.6, 0.4), (0.7, 0.2), (0.7, 0.25),
             (0.5, 0.2), (0.5, 0.4)]

# Synthetic scores illustrate sensitivity only. No real candidate recommendation.
synthetic = {"a": {"P": 20, "S": 20, "T": 80, "F": 33.33},
             "b": {"P": 60, "S": 60, "T": 0, "F": 0}}
weights = {"75_25_current": {"P": 0.4375, "S": 0.3125, "T": 0.1875, "F": 0.0625},
           "70_30_hypothetical": {"P": 0.4083333333, "S": 0.2916666667, "T": 0.225, "F": 0.075},
           "60_40_hypothetical": {"P": 0.35, "S": 0.25, "T": 0.30, "F": 0.10}}
mock_scores = {name: {candidate: round(sum(weights[metric] * value for metric, value in values.items()), 2)
                            for candidate, values in synthetic.items()}
               for name, weights in weights.items()}
result = {"kind": "offline_saved_actual_coverage_and_separate_synthetic_scores",
          "service_api_calls": 0,
          "saved_actual_requests": {
              "2026-12-03_report_3_candidates": [gate(historical, *pair) for pair in scenarios],
              "2026-12-10_saved_json_3_candidates": [gate(live10, *pair) for pair in scenarios]},
          "synthetic_weight_example": {"components": synthetic, "scores": mock_scores,
                                       "winner": {name: min(scores, key=scores.get)
                                                  for name, scores in mock_scores.items()}},
          "not_calculable": ["actual_weighted_winner_2026-12-03", "whole_route_P_coverage",
                             "metro_onboard_actual_candidate_score", "S_DoT_route_coverage",
                             "UTIC_verified_bus_coverage", "population_recommendation_success_rate"]}
(ROOT / "step09_1d5_offline_policy_audit_result.json").write_text(
    json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print(json.dumps({"actual_12_03": result["saved_actual_requests"]["2026-12-03_report_3_candidates"],
                  "actual_12_10": result["saved_actual_requests"]["2026-12-10_saved_json_3_candidates"],
                  "mock_winners": result["synthetic_weight_example"]["winner"]}, ensure_ascii=False))
