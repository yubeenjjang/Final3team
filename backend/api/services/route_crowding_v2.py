"""Private crowd-v2 comparison over observed P/S evidence.

Lower scores are preferred. Missing access walks are excluded from the score;
only candidates with the same missing-access pattern may be compared.
"""

from collections.abc import Mapping, Sequence
from math import isfinite
from typing import Any, Literal
from api.services.route_decision_budget import checkpoint

SCORE_VERSION = "crowd-v2"
MIN_SIGNAL_COVERAGE = 0.60
MAX_COVERAGE_GAP = 0.20
MAX_EXTRA_MINUTES = 15.0
MAX_EXTRA_RATIO = 0.30
EXTENSION_WEIGHTS = {"P": 35.0, "S": 25.0, "R": 20.0, "T": 15.0, "F": 5.0}
PROVISIONAL_WEIGHTS = {"P": 43.75, "S": 31.25, "T": 18.75, "F": 6.25}


def _finite(value: object, *, minimum: float = 0.0) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value):
        return None
    return float(value) if value >= minimum else None


def _signature(candidate: Mapping[str, Any]) -> tuple[str, ...] | None:
    legs = candidate.get("legs")
    if not isinstance(legs, list):
        return None
    modes = [leg.get("mode") for leg in legs if isinstance(leg, Mapping)]
    if len(modes) != len(legs) or any(not isinstance(mode, str) for mode in modes):
        return None
    # Repeated subway legs are transfer detail, already represented by F.
    return tuple(sorted(set(modes)))


def _signal(item: Mapping[str, Any] | None, score_key: str, rate_key: str) -> tuple[float | None, float | None]:
    if not isinstance(item, Mapping) or item.get("status") != "available":
        return None, None
    score = _finite(item.get(score_key))
    rate = _finite(item.get(rate_key))
    if score is None or score > 100 or rate is None or rate > 1:
        return None, None
    return score, rate


def evaluate_crowd_v2(
    candidates: Sequence[Mapping[str, Any]],
    walk_evidence: Sequence[Mapping[str, Any]],
    station_evidence: Sequence[Mapping[str, Any]],
    road_evidence: Sequence[Mapping[str, Any]] = (),
    *,
    evidence_kind: Literal["observed", "synthetic", "unknown"] = "unknown",
) -> dict[str, Any]:
    """Return a private comparison and copied candidate order, preserving input.

    An insufficient comparison never exports candidate totals. Synthetic
    fixtures may exercise the policy but remain explicitly marked synthetic.
    """
    original = [dict(candidate) for candidate in candidates]
    if evidence_kind not in ("observed", "synthetic"):
        return _insufficient(original, "unverified_evidence_origin", evidence_kind)
    if evidence_kind == "observed" and any(
        item.get("is_mock") is True for item in (*original, *walk_evidence, *station_evidence, *road_evidence)
    ):
        return _insufficient(original, "synthetic_evidence_claimed_as_observed", evidence_kind)
    ids = [candidate.get("candidate_id") for candidate in original]
    if not ids or any(not isinstance(value, str) or not value for value in ids) or len(set(ids)) != len(ids):
        return _insufficient(original, "invalid_candidate_ids", evidence_kind)
    walks = {item.get("candidate_id"): item for item in walk_evidence}
    stations = {item.get("candidate_id"): item for item in station_evidence}
    roads = {item.get("candidate_id"): item for item in road_evidence}
    durations = [_finite(candidate.get("duration_min"), minimum=0.000001) for candidate in original]
    fastest = min((duration for duration in durations if duration is not None), default=None)
    if fastest is None:
        return _insufficient(original, "invalid_duration", evidence_kind)

    assessed = []
    for index, (candidate, duration) in enumerate(zip(original, durations, strict=True)):
        checkpoint()
        candidate_id = ids[index]
        walk = walks.get(candidate_id)
        station = stations.get(candidate_id)
        road = roads.get(candidate_id)
        signature = _signature(candidate)
        reasons = []
        if duration is None:
            reasons.append("invalid_duration")
        transfers = candidate.get("transfers")
        if isinstance(transfers, bool) or not isinstance(transfers, int) or transfers < 0:
            reasons.append("invalid_transfers")
        if signature != ("subway", "walk"):
            reasons.append("unsupported_mode_composition")
        if signature and "bus" in signature:
            reasons.append("road_score_unverified")
        if isinstance(road, Mapping) and (road.get("R") is not None or road.get("included_in_score") is True):
            reasons.append("road_score_must_be_excluded")
        p, p_rate = _signal(walk, "p_partial_score", "time_coverage")
        p_distance_rate = _finite(walk.get("distance_coverage")) if isinstance(walk, Mapping) else None
        if (p is None or p_rate is None or p_rate < MIN_SIGNAL_COVERAGE
                or p_distance_rate is None or p_distance_rate > 1
                or p_distance_rate < MIN_SIGNAL_COVERAGE):
            reasons.append("insufficient_walk_observation")
        missing_first = bool(walk.get("first_access_walk_missing")) if isinstance(walk, Mapping) else False
        missing_last = bool(walk.get("last_access_walk_missing")) if isinstance(walk, Mapping) else False
        if isinstance(walk, Mapping) and walk.get("whole_route_coverage_known") is False and not (missing_first or missing_last):
            reasons.append("unknown_walk_coverage")
        s, s_rate = _signal(station, "s_partial_score", "population_observation_rate")
        if (s is None or s_rate is None or s_rate < MIN_SIGNAL_COVERAGE
                or not isinstance(station, Mapping)
                or isinstance(station.get("scored_point_count"), bool)
                or not isinstance(station.get("scored_point_count"), int)
                or station["scored_point_count"] <= 0):
            reasons.append("insufficient_station_observation")
        if duration is not None and (duration - fastest > MAX_EXTRA_MINUTES + 1e-9
                                     or duration > fastest * (1 + MAX_EXTRA_RATIO) + 1e-9):
            reasons.append("excessive_detour")
        t = min(100.0, max(0.0, (duration - fastest) / fastest * 100)) if duration is not None else None
        f = min(100.0, transfers / 3 * 100) if "invalid_transfers" not in reasons else None
        components = {"P": p, "S": s, "R": None, "T": t, "F": f}
        total = (sum(PROVISIONAL_WEIGHTS[key] * components[key] / 100 for key in PROVISIONAL_WEIGHTS)
                 if not reasons else None)
        assessed.append({"candidate_id": candidate_id, "original_index": index, "signature": signature,
                         "eligible": not reasons, "reasons": reasons, "components": components,
                         "coverage": {"P_time": p_rate, "P_distance": p_distance_rate, "S": s_rate},
                         "first_access_walk_missing": missing_first,
                         "last_access_walk_missing": missing_last,
                         "coverage_scope": "provided_walk_only" if missing_first or missing_last else "whole_route",
                         "score_unrounded": total,
                         "score": round(total, 2) if total is not None else None,
                         "duration_min": duration, "transfers": transfers})

    eligible = [item for item in assessed if item["eligible"]]
    if len(eligible) < 2:
        return _insufficient(original, "fewer_than_two_comparable_candidates", evidence_kind, assessed)
    signatures = {item["signature"] for item in eligible}
    if len(signatures) != 1:
        return _insufficient(original, "different_mode_composition", evidence_kind, assessed)
    access_patterns = {(item["first_access_walk_missing"], item["last_access_walk_missing"]) for item in eligible}
    if len(access_patterns) != 1:
        return _insufficient(original, "different_access_walk_coverage", evidence_kind, assessed)
    for key in ("P_time", "P_distance", "S"):
        values = [item["coverage"][key] for item in eligible]
        if max(values) - min(values) > MAX_COVERAGE_GAP + 1e-9:
            return _insufficient(original, "coverage_gap", evidence_kind, assessed)

    ordered_eligible = sorted(eligible, key=lambda item: (item["score_unrounded"], item["duration_min"],
                                                          item["transfers"], item["original_index"]))
    return {"crowd_comparison_status": "compared", "score_version": SCORE_VERSION,
            "reason": ("observed_segments_with_missing_access_walk" if any(next(iter(access_patterns)))
                       else "provisional_same_mode_population_comparison"),
            "evidence_kind": evidence_kind, "is_mock": evidence_kind == "synthetic",
            "weights": PROVISIONAL_WEIGHTS.copy(), "extension_weights": EXTENSION_WEIGHTS.copy(),
            "recommended_candidate_id": ordered_eligible[0]["candidate_id"],
            "ranked_comparable_candidate_ids": [item["candidate_id"] for item in ordered_eligible],
            "candidate_order": ids, "candidates": original, "evaluations": assessed}


def _insufficient(candidates, reason, evidence_kind, assessed=None):
    for item in assessed or []:
        item["score"] = None
        item["score_unrounded"] = None
    return {"crowd_comparison_status": "insufficient", "score_version": SCORE_VERSION,
            "reason": reason, "evidence_kind": evidence_kind,
            "is_mock": evidence_kind == "synthetic", "weights": PROVISIONAL_WEIGHTS.copy(),
            "extension_weights": EXTENSION_WEIGHTS.copy(), "recommended_candidate_id": None,
            "ranked_comparable_candidate_ids": [],
            "candidate_order": [item.get("candidate_id") for item in candidates],
            "candidates": candidates, "evaluations": assessed or []}
