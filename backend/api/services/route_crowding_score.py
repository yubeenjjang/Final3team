"""Evaluate observable crowd exposure without changing route order or calling providers.

Observations are keyed by (candidate_id, zero-based leg_index, signal). A caller must
establish location, line and direction matches before marking a signal available.
"""

from collections.abc import Mapping, Sequence
from math import isfinite
from typing import Any

ObservationKey = tuple[str, int, str]
Observation = Mapping[str, Any]
MIN_COVERAGE = 0.6
SCORE_VERSION = "crowd-v1"
_WEIGHTS = {"crowd": 50, "time": 30, "transfers": 20}
_RISKS: dict[str, dict[str, float]] = {
    "population": {"여유": 0.0, "보통": 1 / 3, "약간 붐빔": 2 / 3, "붐빔": 1.0},
    "road_traffic": {"원활": 0.0, "서행": 0.5, "정체": 1.0},
    "bus_onboard": {"여유": 0.0, "보통": 0.5, "혼잡": 1.0},
}
_SIGNALS = {"walk": ("population",), "bus": ("road_traffic", "bus_onboard"),
            "car": ("road_traffic",), "taxi": ("road_traffic",)}


def _positive_number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value):
        return None
    return float(value) if value > 0 else None


def evaluate_candidates(
    candidates: Sequence[Mapping[str, Any]],
    observations: Mapping[ObservationKey, Observation],
) -> list[dict[str, Any]]:
    """Attach `crowd_evidence`; a score is present only with enough fresh evidence.

    This function does not rank, fetch, or persist routes. Unobserved segments never
    receive a low crowd risk by default. Subway ride interiors have no live signal.
    """
    durations = [_positive_number(candidate.get("duration_min")) for candidate in candidates]
    fastest = min((value for value in durations if value is not None), default=None)
    evaluated = []
    for candidate, duration in zip(candidates, durations, strict=True):
        candidate_id = candidate.get("candidate_id")
        legs = candidate.get("legs")
        expected = observed = weighted_risk = 0.0
        evidence = []
        uses_mock = False
        if isinstance(candidate_id, str) and isinstance(legs, list):
            for index, leg in enumerate(legs):
                if not isinstance(leg, dict):
                    continue
                leg_duration = _positive_number(leg.get("duration_min"))
                if leg_duration is None:
                    continue
                for signal in _SIGNALS.get(leg.get("mode"), ()):
                    expected += leg_duration
                    item = observations.get((candidate_id, index, signal))
                    status = item.get("status") if item is not None else "unknown"
                    level = item.get("level") if item is not None else None
                    matched = item.get("match_status") == "unique" if item is not None else False
                    timestamp = item.get("observed_at") if item is not None else None
                    risk = _RISKS[signal].get(level) if isinstance(level, str) else None
                    usable = status == "available" and matched and isinstance(timestamp, str) and bool(timestamp) and risk is not None
                    if usable:
                        observed += leg_duration
                        weighted_risk += leg_duration * risk
                        uses_mock = uses_mock or item.get("is_mock") is True
                    evidence.append({"leg_index": index, "signal": signal,
                                     "status": "available" if usable else "unknown" if status == "available" else status,
                                     "source": item.get("source") if item is not None else None,
                                     "target_id": item.get("target_id") if item is not None else None,
                                     "observed_at": timestamp if usable else None,
                                     "level": level if usable else None})
        coverage = observed / expected if expected else 0.0
        transfers = candidate.get("transfers")
        comparable = (duration is not None and fastest is not None and expected > 0
                      and coverage >= MIN_COVERAGE and observed > 0
                      and isinstance(transfers, int) and not isinstance(transfers, bool) and transfers >= 0)
        score = None
        if comparable:
            crowd_risk = weighted_risk / observed
            score = round(_WEIGHTS["crowd"] * (1 - crowd_risk)
                          + _WEIGHTS["time"] * fastest / duration
                          + _WEIGHTS["transfers"] / (1 + transfers), 2)
        enriched = dict(candidate)
        enriched["crowd_evidence"] = {
            "status": "comparable" if comparable else "insufficient",
            "score_version": SCORE_VERSION, "score": score,
            "coverage": round(coverage, 3), "observed_signal_minutes": round(observed, 2),
            "expected_signal_minutes": round(expected, 2), "weights": _WEIGHTS.copy(),
            "is_mock": uses_mock, "signals": evidence,
        }
        evaluated.append(enriched)
    return evaluated
