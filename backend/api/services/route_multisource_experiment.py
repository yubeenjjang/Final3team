"""Offline, opt-in comparison of *different* route evidence without score mixing.

This module performs no collection and is not called by the production router.
Its proposal is always limited to one measured scope, never the whole trip.
"""

from __future__ import annotations

from math import isfinite
from typing import Any, Mapping


MAX_EXTRA_MINUTES = 15
MAX_EXTRA_RATIO = 0.30
MIN_COVERAGE = 0.60
MAX_COVERAGE_GAP = 0.20

# A boarding-station average is a historical first-station comparison, not
# exposure across the full subway leg. Bus code is ordinal, not a percent.
COMPARATORS = {
    "subway_boarding": ("historical", "percent_capacity", "boarding_station"),
    "bus_vehicle": ("live", "ordinal_crowding_code", "identified_vehicle"),
}
REFERENCE_ONLY = {"topis_road", "utic_incident", "sdot_flow", "orgn_ct_dong_origin"}


def compare_historical_day_ranges(
    candidates: list[Mapping[str, Any]],
    *,
    step45_dir: str | None = None,
) -> dict[str, Any]:
    """Strict first-boarding comparison across published day kinds and 30-min slots.

    Supports Seoul Metro 1~8 (2026 Q3) and Line 9 (2026 priority, local/express
    and direction separated) without ever mixing different operators or periods.
    This cannot imply a live train or lower crowding across the entire trip.
    """
    from api.services.route_step46_open_data import (
        LINE9_DAY_KINDS,
        evaluate_line9_leg,
        is_line9_label,
    )
    from api.services.subway_onboard_reference import evaluate_leg

    valid = [c for c in candidates if _number(c.get("duration_min")) and c["duration_min"] > 0]
    if not valid:
        return {"candidate_id": None, "scope": "historical_first_boarding",
                "reason": "no_valid_candidates", "compared_ids": [], "excluded": {}, "ranges": {},
                "whole_route": False}
    shortest = min(c["duration_min"] for c in valid)
    cohort = [c for c in valid if c["duration_min"] - shortest <= MAX_EXTRA_MINUTES
              and c["duration_min"] <= shortest * (1 + MAX_EXTRA_RATIO)]
    excluded: dict[str, str] = {}
    ranges: dict[str, dict[str, dict[str, Any]]] = {}
    day_sets: dict[str, tuple[str, ...]] = {}
    for candidate in cohort:
        cid = candidate["candidate_id"]
        first = next(((i, leg) for i, leg in enumerate(candidate.get("legs") or [])
                      if isinstance(leg, Mapping) and leg.get("mode") == "subway"), None)
        if first is None:
            excluded[cid] = "subway_not_applicable"
            continue
        index, leg = first
        is_line9 = is_line9_label(leg.get("line"))
        expected_days = LINE9_DAY_KINDS if is_line9 else ("평일", "토요일", "일요일")
        days = {}
        reading: dict[str, Any] = {}
        for day in expected_days:
            reading = (
                evaluate_line9_leg({**leg, "service_day_kind": day}, index, data_dir=step45_dir)
                if is_line9 else evaluate_leg({**leg, "service_day_kind": day}, index)
            )
            slots = reading.get("slots") or []
            if reading.get("status") != "partial" or not slots or any(
                    not _number(slot.get("value_pct")) or slot["value_pct"] <= 0 for slot in slots):
                break
            values = [slot["value_pct"] for slot in slots]
            days[day] = {"min": min(values), "max": max(values), "slot_count": len(values),
                         "source": reading["source"], "line": leg.get("line"),
                         "direction": reading.get("direction"), "board": reading.get("board_station"),
                         **({"train_type": reading["train_type"]} if reading.get("train_type") else {})}
        if len(days) == len(expected_days):
            ranges[cid] = days
            day_sets[cid] = expected_days
        else:
            excluded[cid] = reading.get("reason", "historical_profile_incomplete")
    sources = {
        tuple((day, ranges[c][day]["source"]) for day in day_sets[c])
        for c in ranges
    }
    if len(ranges) < 2:
        reason, winner = "fewer_than_two_complete_profiles", None
    elif len(sources) != 1:
        reason, winner = "different_source", None
    else:
        common_days = next(iter(day_sets.values()))
        winners = [cid for cid, days in ranges.items() if all(
            days[day]["max"] < other[day]["min"]
            for other_id, other in ranges.items() if other_id != cid
            for day in common_days)]
        winner = winners[0] if len(winners) == 1 else None
        reason = None if winner else "ranges_overlap_or_tie"
    resolved_sources = {
        ranges[c][day]["source"] for c in ranges for day in day_sets[c]
    }
    source_name = (
        next(iter(resolved_sources)) if len(resolved_sources) == 1 else "seoul_metro_2026_q3_historical"
    )
    return {"candidate_id": winner, "scope": "historical_first_boarding", "reason": reason,
            "compared_ids": sorted(ranges), "excluded": excluded, "ranges": ranges,
            "whole_route": False, "source": source_name,
            "unit": "percent_capacity", "conditional": True}


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value)


def compare_candidates(
    candidates: list[Mapping[str, Any]], evidence: Mapping[str, Mapping[str, Mapping[str, Any]]],
    *, citydata_decision: Mapping[str, Any] | None = None,
    baseline_minutes: float | None = None, max_extra_minutes: float = MAX_EXTRA_MINUTES,
    max_extra_ratio: float = MAX_EXTRA_RATIO,
) -> dict[str, Any]:
    """Return scoped candidate proposals for independently comparable signals.

    `basis` is a caller-verified cohort key: same source version, day kind and
    30-minute slot for subway; same measurement window for bus. The caller must
    verify route/station/vehicle identity before marking evidence `verified`.
    """
    ids = [c.get("candidate_id") for c in candidates]
    if any(not isinstance(i, str) or not i for i in ids) or len(set(ids)) != len(ids):
        raise ValueError("invalid_candidate_ids")
    if any(not _number(c.get("duration_min")) or c["duration_min"] <= 0 for c in candidates):
        raise ValueError("invalid_duration")
    if not candidates:
        return {"cohort": [], "costs": {}, "proposals": {}, "references": {}, "whole_route_candidate_id": None}
    shortest = min(c["duration_min"] for c in candidates) if baseline_minutes is None else baseline_minutes
    if not _number(shortest) or shortest <= 0 or any(
            not _number(v) or v < 0 for v in (max_extra_minutes, max_extra_ratio)):
        raise ValueError("invalid_experimental_budget")
    cohort = [c["candidate_id"] for c in candidates if
              c["duration_min"] - shortest <= max_extra_minutes and
              c["duration_min"] <= shortest * (1 + max_extra_ratio)]
    costs = {c["candidate_id"]: {"extra_minutes": c["duration_min"] - shortest,
                                  "transfers": c.get("transfers")}
             for c in candidates}
    result: dict[str, Any] = {"cohort": cohort, "costs": costs, "proposals": {},
                              "references": {}, "whole_route_candidate_id": None}

    # Reuse the operational P/S decision verbatim. It has already checked
    # freshness, coverage, fairness and the fixed all-pairs detour cohort.
    if citydata_decision is not None:
        cid = citydata_decision.get("candidate_id")
        valid = (citydata_decision.get("scope") == "observed_segments"
                 and isinstance(cid, str) and cid in cohort)
        result["proposals"]["citydata_observed_segments"] = {
            "candidate_id": cid if valid else None, "scope": "observed_segments" if valid else "withheld",
            "basis": "live_citydata_P_S", "reason": citydata_decision.get("message", "판정 근거 없음"),
        }

    for signal, (kind, unit, scope) in COMPARATORS.items():
        rows = {}
        excluded = {}
        for cid in cohort:
            row = evidence.get(cid, {}).get(signal)
            if not isinstance(row, Mapping):
                excluded[cid] = "missing"
            elif (row.get("kind"), row.get("unit"), row.get("scope")) != (kind, unit, scope):
                excluded[cid] = "incompatible_measurement"
            elif row.get("verified") is not True or not isinstance(row.get("basis"), str) or not row["basis"]:
                excluded[cid] = "identity_or_time_unverified"
            elif not _number(row.get("coverage")) or not MIN_COVERAGE <= row["coverage"] <= 1:
                excluded[cid] = "insufficient_coverage"
            elif not _number(row.get("value")) or row["value"] <= 0:
                excluded[cid] = "missing_value"
            elif signal == "bus_vehicle" and row["value"] not in (3, 4, 5, 6):
                excluded[cid] = "unknown_bus_code"
            else:
                rows[cid] = row
        bases = {row["basis"] for row in rows.values()}
        coverage = [row["coverage"] for row in rows.values()]
        if len(rows) < 2:
            reason = "fewer_than_two_verified_candidates"
        elif len(bases) != 1:
            reason = "different_time_or_source_basis"
        elif max(coverage) - min(coverage) > MAX_COVERAGE_GAP:
            reason = "coverage_gap"
        else:
            reason = None
        winner = None
        if reason is None:
            minimum = min(row["value"] for row in rows.values())
            winners = [cid for cid, row in rows.items() if row["value"] == minimum]
            if len(winners) == 1:
                winner = winners[0]
            else:
                reason = "tie"
        result["proposals"][signal] = {
            "candidate_id": winner, "scope": scope, "kind": kind, "unit": unit,
            "basis": next(iter(bases)) if len(bases) == 1 else None,
            "compared_ids": sorted(rows) if reason in (None, "tie") else [],
            "excluded": excluded, "values": {cid: row["value"] for cid, row in rows.items()},
            "reason": reason, "conditional": True,
        }
    for cid in ids:
        result["references"][cid] = {
            name: ("reference_only" if evidence.get(cid, {}).get(name) else "missing")
            for name in REFERENCE_ONLY
        }
    return result
