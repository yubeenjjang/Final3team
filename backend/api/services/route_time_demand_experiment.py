"""Offline, opt-in boarding-window and historical-demand route experiments.

These results are conditional alternatives, never current or whole-trip crowd.
No network request or production router imports this module.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from math import isfinite
from typing import Any, Mapping

from api.services.route_multisource_experiment import compare_candidates
from api.services.subway_onboard_reference import evaluate_leg


def _minutes(value: Any) -> float | None:
    if type(value) not in (int, float) or not isfinite(value) or value < 0:
        return None
    return float(value)


def boarding_windows(candidate: Mapping[str, Any], *, departure_at: datetime | None,
                     uncertainty_minutes: float = 0) -> list[dict[str, Any]]:
    """Derive bounded windows only from an explicit departure and ordered leg times.

    The end of a window includes caller-supplied, *documented* uncertainty; zero
    means the supplied leg durations are exact, not that a train will be caught.
    """
    legs = candidate.get("legs")
    if not isinstance(legs, list):
        return []
    if departure_at is None or departure_at.utcoffset() is None or _minutes(uncertainty_minutes) is None:
        return [{"leg_index": i, "reason": "departure_or_uncertainty_unverified"}
                for i, leg in enumerate(legs) if isinstance(leg, Mapping) and leg.get("mode") == "subway"]
    elapsed = 0.0
    results = []
    unknown = False
    for i, leg in enumerate(legs):
        if not isinstance(leg, Mapping):
            unknown = True
            continue
        duration = _minutes(leg.get("duration_min"))
        if leg.get("mode") == "subway":
            if unknown:
                results.append({"leg_index": i, "reason": "preceding_duration_missing"})
            else:
                begin = departure_at + timedelta(minutes=elapsed)
                end = begin + timedelta(minutes=uncertainty_minutes)
                results.append({"leg_index": i, "start": begin.isoformat(), "end": end.isoformat(),
                                "basis": "calculated_from_departure_and_ordered_legs",
                                "uncertainty_minutes": uncertainty_minutes})
        if duration is None:
            unknown = True
        else:
            elapsed += duration
    return results


def onboard_for_windows(candidate: Mapping[str, Any], *, departure_at: datetime | None,
                        uncertainty_minutes: float = 0,
                        step45_dir: str | None = None) -> list[dict[str, Any]]:
    """Use the official Q3 (1~8) or 2026 Line 9 lookup for every subway leg."""
    from api.services.route_step46_open_data import evaluate_line9_leg, is_line9_label

    windows = {row["leg_index"]: row for row in boarding_windows(
        candidate, departure_at=departure_at, uncertainty_minutes=uncertainty_minutes)}
    output = []
    for i, leg in enumerate(candidate.get("legs") or []):
        if not isinstance(leg, Mapping) or leg.get("mode") != "subway":
            continue
        window = windows[i]
        if "start" not in window:
            output.append({**window, "status": "unmatched"})
            continue
        enriched = dict(leg, boarding_window_start=window["start"],
                        boarding_window_end=window["end"])
        result = (
            evaluate_line9_leg(enriched, i, data_dir=step45_dir)
            if is_line9_label(leg.get("line")) else evaluate_leg(enriched, i)
        )
        output.append({**result, "window": window})
    return output


def _hour_column(hour: int) -> str:
    return f"{hour:02d}-{(hour + 1) % 24:02d}시간대"


def station_demand(station_flows: Mapping, *, line: str, station: str,
                   day_kind: str, hour: int, measure: str = "승차") -> dict[str, Any]:
    """Historical same-station gate demand relative to its own daily hours."""
    if not 0 <= hour <= 23 or measure not in ("승차", "하차"):
        return {"status": "invalid_selection"}
    prefix = (line, station, day_kind, measure)
    rows = {key[4]: value for key, value in station_flows.items() if key[:4] == prefix}
    selected = rows.get(_hour_column(hour))
    positive = [row["mean_count"] for row in rows.values() if row["mean_count"] >= 0]
    if selected is None or not positive or max(positive) == 0:
        return {"status": "unobserved"}
    # A within-station index cannot compare absolute densities across stations.
    return {"status": "historical", "source": selected["source"], "unit": "gate_passengers_per_hour",
            "line": line, "station": station, "day_kind": day_kind, "measure": measure,
            "hour": hour, "mean_count": selected["mean_count"], "days": selected["days"],
            "relative_to_station_peak": selected["mean_count"] / max(positive)}


def bus_stop_demand(bus_flows: Mapping, *, route: str, stop_id: str,
                    ars_id: str, hour: int, measure: str = "승차") -> dict[str, Any]:
    """Return a value only for a unique route/stop/ARS occurrence."""
    if not 0 <= hour <= 23 or measure not in ("승차", "하차"):
        return {"status": "invalid_selection"}
    matches = [(key, row) for key, row in bus_flows.items()
               if key[1] == route and key[2] == stop_id and key[3] == ars_id]
    if len(matches) != 1:
        return {"status": "ambiguous_or_unmatched", "matches": len(matches)}
    key, row = matches[0]
    value = row["slots"].get(f"{hour:02d}_{measure}")
    values = [v for k, v in row["slots"].items() if k.endswith("_" + measure) and v is not None]
    if value is None or not values or max(values) == 0:
        return {"status": "unobserved"}
    return {"status": "historical", "source": row["source"], "period": row["period"],
            "unit": "monthly_stop_passengers", "route": route, "stop_id": stop_id,
            "ars_id": ars_id, "hour": hour, "measure": measure, "count": value,
            "relative_to_stop_peak": value / max(values)}


def historical_time_choice(choices: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """Choose a lower past-demand time only at the same uniquely identified place.

    Candidate-route ranking is deliberately withheld for different stations or
    stops: a relative index is a time-selection hint, not comparable crowding.
    """
    rows = {cid: row for cid, row in choices.items() if row.get("status") == "historical"
            and isinstance(row.get("relative_to_station_peak", row.get("relative_to_stop_peak")), (int, float))}
    if len(rows) < 2:
        return {"candidate_id": None, "reason": "fewer_than_two_choices"}
    bases = {(row.get("source"), row.get("line"), row.get("station"), row.get("route"),
              row.get("stop_id"), row.get("ars_id"), row.get("day_kind"), row.get("period"),
              row.get("measure")) for row in rows.values()}
    if len(bases) != 1:
        return {"candidate_id": None, "reason": "different_place_or_period"}
    scores = {cid: row.get("relative_to_station_peak", row.get("relative_to_stop_peak"))
              for cid, row in rows.items()}
    best = min(scores.values())
    winners = [cid for cid, score in scores.items() if score == best]
    return {"candidate_id": winners[0] if len(winners) == 1 else None,
            "reason": "historical_time_preference" if len(winners) == 1 else "tie",
            "scope": "same_place_time_alternative", "indices": scores,
            "whole_route_crowding": False}


def compare_windowed_onboard(candidates: list[Mapping[str, Any]], *,
                             departure_at: datetime | None,
                             uncertainty_minutes: float = 0,
                             timing_verified: bool = False,
                             step45_dir: str | None = None) -> dict[str, Any]:
    """Conditional first-boarding comparison using real Q3 (1~8) or 2026 Line 9 values.

    Identical line, direction, day kind and historical source are required. For
    Line 9, local vs express within the same direction and window share the
    official 2026 Line 9 source and can be directly compared while preserving
    each candidate's ``train_type``. Transfer profiles are returned as separate
    evidence, never silently added to the first-station average.
    """
    from api.services.route_step46_open_data import LINE9_SOURCE

    evidence = {}
    legs = {}
    ranges = {}
    for candidate in candidates:
        cid = candidate["candidate_id"]
        kwargs = {"step45_dir": step45_dir} if step45_dir is not None else {}
        items = onboard_for_windows(candidate, departure_at=departure_at,
                                    uncertainty_minutes=uncertainty_minutes, **kwargs)
        legs[cid] = items
        if not items:
            continue
        first = items[0]
        slots = first.get("slots")
        if (not timing_verified or first.get("status") != "partial"
                or not isinstance(slots, list) or not slots):
            continue
        values = [slot.get("value_pct") for slot in slots]
        if any(value is None for value in values):
            continue
        raw_line = (candidate.get("legs") or [])[first["leg_index"]].get("line")
        norm_line = "9호선" if first.get("source") == LINE9_SOURCE else raw_line
        basis = (first.get("source"), first.get("day_kind"),
                 first.get("direction"), norm_line)
        if any(v is None for v in basis):
            continue
        ranges[cid] = {"basis": basis, "min": min(values), "max": max(values),
                       "slots": [slot["time_slot"] for slot in slots],
                       **({"train_type": first["train_type"]} if first.get("train_type") else {})}
        if len(slots) == 1:
            evidence[cid] = {"subway_boarding": {
                "kind": "historical", "unit": "percent_capacity", "scope": "boarding_station",
                "basis": "|".join(map(str, (*basis, slots[0]["time_slot"]))),
                "verified": True, "coverage": 1, "value": values[0]}}
    result = compare_candidates(candidates, evidence)
    cohort_ranges = {cid: row for cid, row in ranges.items() if cid in result["cohort"]}
    robust = None
    if len(cohort_ranges) >= 2 and len({row["basis"] for row in cohort_ranges.values()}) == 1:
        winners = [cid for cid, row in cohort_ranges.items()
                   if all(row["max"] < other["min"] for other_id, other in cohort_ranges.items()
                          if other_id != cid)]
        robust = winners[0] if len(winners) == 1 else None
    return {"proposal": result["proposals"]["subway_boarding"], "cohort": result["cohort"],
            "robust_window_candidate_id": robust, "ranges": cohort_ranges,
            "transfer_leg_evidence": legs, "whole_route_candidate_id": None}


def compare_total_duration_bounds(candidates: list[Mapping[str, Any]], *,
                                  departure_at: datetime | None,
                                  step45_dir: str | None = None) -> dict[str, Any]:
    """Shadow comparison over each possible first-boarding slot in total trip time.

    Supports both Seoul Metro 1~8 (2026 Q3) and Line 9 (2026 priority, local vs
    express and direction separated) while refusing cross-source mixing.
    The supplier total duration is an estimated upper bound, not proof of an
    actual boarding or a guaranteed arrival. No missing walk minutes are filled.
    """
    if departure_at is None or departure_at.utcoffset() is None:
        return {"candidate_id": None, "reason": "departure_unverified", "ranges": {},
                "scope": "historical_first_boarding_window", "whole_route": False}
    from api.services.route_step46_open_data import evaluate_line9_leg, is_line9_label
    from api.services.subway_onboard_reference import evaluate_leg

    valid = [c for c in candidates if _minutes(c.get("duration_min")) is not None
             and c["duration_min"] > 0]
    if not valid:
        return {"candidate_id": None, "reason": "no_valid_candidates", "ranges": {},
                "scope": "historical_first_boarding_window", "whole_route": False}
    shortest = min(c["duration_min"] for c in valid)
    cohort = [c for c in valid if c["duration_min"] - shortest <= 15
              and c["duration_min"] <= shortest * 1.30]
    ranges = {}
    excluded = {}
    for candidate in cohort:
        cid = candidate["candidate_id"]
        first = next(((index, leg) for index, leg in enumerate(candidate.get("legs") or [])
                      if isinstance(leg, Mapping) and leg.get("mode") == "subway"), None)
        if first is None:
            excluded[cid] = "subway_not_applicable"
            continue
        index, leg = first
        end = departure_at + timedelta(minutes=candidate["duration_min"])
        enriched = {**leg, "boarding_window_start": departure_at.isoformat(),
                    "boarding_window_end": end.isoformat()}
        reading = (
            evaluate_line9_leg(enriched, index, data_dir=step45_dir)
            if is_line9_label(leg.get("line")) else evaluate_leg(enriched, index)
        )
        slots = reading.get("slots") or []
        values = [slot.get("value_pct") for slot in slots]
        if reading.get("status") != "partial" or not slots or any(
                value is None or _minutes(value) is None or value <= 0 for value in values):
            excluded[cid] = reading.get("reason", "historical_window_incomplete")
            continue
        ranges[cid] = {"min": min(values), "max": max(values), "slots": [s["time_slot"] for s in slots],
                       "source": reading["source"], "day_kind": reading.get("day_kind"),
                       "line": reading.get("line", leg.get("line")),
                       "direction": reading.get("direction"),
                       "board": reading.get("board_station"),
                       **({"train_type": reading["train_type"]} if reading.get("train_type") else {})}
    winner = None
    reason = "fewer_than_two_complete_windows"
    common_source = None
    if len(ranges) >= 2:
        basis = {(r["source"], r["day_kind"]) for r in ranges.values()}
        if len(basis) != 1:
            reason = "different_day_or_source"
        else:
            common_source = next(iter(basis))[0]
            winners = [cid for cid, row in ranges.items() if all(
                row["max"] < other["min"] for other_id, other in ranges.items() if other_id != cid)]
            winner = winners[0] if len(winners) == 1 else None
            reason = None if winner else "ranges_overlap_or_tie"
    return {"candidate_id": winner, "reason": reason, "ranges": ranges, "excluded": excluded,
            "compared_ids": sorted(ranges), "scope": "historical_first_boarding_window",
            "source": common_source,
            "time_basis": "departure_to_provider_total_duration_estimate", "whole_route": False}
