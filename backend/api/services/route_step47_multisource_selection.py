"""STEP 47 — Adaptive staged multi-evidence less-crowded candidate selector.

Reuses STEP 41~46 modules without score-mixing incompatible units:
- Stage 0: Detour budget (+15min AND +30% anchored on original fastest) +
  verified active exact-route/direction closure exclusion (UTIC / official).
- Stage 1 (Independent per-mode evidence, separating not_applicable /
  unobserved / normal / stale / failed / missing_period):
    * Tier 1 (live_primary): CityData live P/S, identified live bus vehicle.
    * Tier 2 (historical_onboard): Multi-leg subway exposure burden (including
      transfer legs & leg duration for 1~8 Q3 and 9호선 2026 일반·급행),
      STEP 45/46 total-duration window bounds, and conservative cross-operator
      (1~8 vs 9호선) capacity-tier comparison (160/car=100%, tier + >=15%p).
    * Tier 3 (supplementary_proxy): Verified reliable S-DoT sensor intensity
      for CityData-unobserved walk segments (excluding 161h outage and low-
      reliability sensors; never promoted to live CityData P coverage) and
      unique-ID historical bus stop boarding demand (OA-12913, strictly
      separate from live vehicle crowding).
    * Context (reference_only): TOPIS road flow, nearby UTIC incidents, and
      ORGN_CT administrative-dong origin demand (explicitly is_250m_grid=False,
      overflow-guarded against '#####.####').
- Stage 2: Hierarchical non-mixing selection with graceful degradation when
  upper tiers are unavailable, and explicit Pareto tradeoff alternatives when
  two decisive signals within the same highest tier disagree.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from threading import Lock
from math import isfinite
from pathlib import Path
from typing import Any
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile

from api.services.route_multisource_experiment import (
    MAX_EXTRA_MINUTES,
    MAX_EXTRA_RATIO,
    compare_candidates,
)
from api.services.route_decision_budget import checkpoint
from api.services.route_step46_open_data import (
    LINE9_SOURCE,
    _load_sdot_bundle_cached,
    _planar_distance_m,
    evaluate_line9_leg,
    is_line9_label,
    resolve_sdot_locations_path,
    resolve_step45_dir,
)
from api.services.route_time_demand_experiment import (
    boarding_windows,
    bus_stop_demand,
    compare_total_duration_bounds,
)
from api.services.seoul_areas import BOUNDARY_REVIEW_DISTANCE_M, classify_areas, load_catalog
from api.services.subway_onboard_reference import SOURCE as Q3_SOURCE
from api.services.subway_onboard_reference import evaluate_leg as evaluate_q3_leg

KST = timezone(timedelta(hours=9))
SDOT_OPERATING_HOURS_EXPECTED = 679  # 840 span hours (35d) - 161 global outage hours
SDOT_MIN_RELIABILITY = 0.70
SDOT_MIN_OBSERVED_DAYS = 3
CROSS_OPERATOR_MARGIN_PCT = 15.0

# Statutory Seoul/MOLIT subway capacity tiers (160 passengers/car = 100%).
CONGESTION_TIERS = (
    (80.0, "여유", 1),
    (130.0, "보통", 2),
    (150.0, "주의", 3),
    (float("inf"), "혼잡", 4),
)


def _num(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value)


def congestion_tier(value_pct: float) -> tuple[str, int]:
    for upper, label, rank in CONGESTION_TIERS:
        if value_pct <= upper:
            return label, rank
    return "혼잡", 4


# ---------------------------------------------------------------------------
# 1. S-DoT Expanded Intelligence (reliability, baseline intensity, CityData gap)
# ---------------------------------------------------------------------------


_SDOT_RELIABILITY_LOCK = Lock()


def sdot_sensor_reliability_catalog(
    data_dir_str: str | None = None,
    locations_str: str | None = None,
) -> dict[str, Any]:
    """Build per-sensor reliability, baseline intensity, and CityData-121 overlap."""
    ddir = str(resolve_step45_dir(data_dir_str))
    lpath = str(resolve_sdot_locations_path(locations_str))
    with _SDOT_RELIABILITY_LOCK:
        return _build_sdot_reliability(ddir, lpath)


SDOT_LOAD_ERRORS = (OSError, ValueError, BadZipFile)


def prewarm_sdot() -> dict[str, Any]:
    """Prime the same process-local catalog used by route evaluation."""
    directory = resolve_step45_dir()
    locations = resolve_sdot_locations_path()
    if not locations.is_file():
        raise FileNotFoundError("sdot_locations_unavailable")
    catalog = sdot_sensor_reliability_catalog(str(directory), str(locations))
    if catalog["total_active_sensors"] == 0:
        raise ValueError("sdot_no_matched_sensors")
    return catalog


@lru_cache(maxsize=2)
def _build_sdot_reliability(ddir: str, lpath: str) -> dict[str, Any]:
    try:
        bundle = _load_sdot_bundle_cached(ddir, lpath)
    except (BadZipFile, ParseError, KeyError, IndexError) as error:
        raise ValueError("sdot_bundle_invalid") from error
    areas = load_catalog()

    # Baseline stats per sensor across all valid (day_kind, hour) buckets.
    hourly_by_sensor: dict[str, list[float]] = defaultdict(list)
    for (code, _dk, _hr), stat in bundle["hourly_stats"].items():
        hourly_by_sensor[code].append(stat["mean_visitor_count"])

    sensors: dict[str, dict[str, Any]] = {}
    outside_reliable = 0
    for code, (hours_seen, region) in bundle["_sensor_activity"].items():
        loc = bundle["locations"].get(code)
        if not loc:
            continue
        point = (loc["latitude"], loc["longitude"])
        nearby_areas = areas.candidates_for(point, point, margin_m=BOUNDARY_REVIEW_DISTANCE_M)
        cls = classify_areas(*point, nearby_areas)
        area_status = (
            "single_area_inside" if len(cls.auto_areas) == 1 else
            "overlapping_areas" if cls.auto_areas else
            "boundary_ambiguous" if cls.near_boundary else "outside_121_areas"
        )
        rel = min(1.0, hours_seen / SDOT_OPERATING_HOURS_EXPECTED)
        vals = sorted(hourly_by_sensor.get(code, []))
        mean_val = sum(vals) / len(vals) if vals else 0.0
        p95_val = vals[min(len(vals) - 1, int(len(vals) * 0.95))] if vals else 0.0
        is_reliable = rel >= SDOT_MIN_RELIABILITY and mean_val > 0
        if area_status == "outside_121_areas" and is_reliable:
            outside_reliable += 1
        sensors[code] = {
            "sensor_code": code,
            "address": loc["address"],
            "latitude": loc["latitude"],
            "longitude": loc["longitude"],
            "region_type": region,
            "citydata_overlap": area_status,
            "observed_operating_hours": hours_seen,
            "expected_operating_hours": SDOT_OPERATING_HOURS_EXPECTED,
            "reliability_ratio": round(rel, 4),
            "reliable": is_reliable,
            "baseline_mean": round(mean_val, 2),
            "baseline_p95": round(p95_val, 2),
        }

    return {
        "source": bundle["source"],
        "total_active_sensors": len(sensors),
        "reliable_sensors": sum(1 for s in sensors.values() if s["reliable"]),
        "outside_citydata_sensors": sum(1 for s in sensors.values() if s["citydata_overlap"] == "outside_121_areas"),
        "outside_citydata_reliable_sensors": outside_reliable,
        "global_missing_hours_excluded": bundle["missing_hours_count"],
        "missing_period_treated_as_zero": False,
        "sensors": sensors,
        "hourly_stats": bundle["hourly_stats"],
    }


def _candidate_walk_points(candidate: Mapping[str, Any]) -> list[tuple[float, float]]:
    pts: list[tuple[float, float]] = []
    for raw in candidate.get("walk_points") or []:
        if isinstance(raw, (list, tuple)) and len(raw) == 2 and _num(raw[0]) and _num(raw[1]):
            pts.append((float(raw[0]), float(raw[1])))
    for leg in candidate.get("legs") or []:
        if not isinstance(leg, Mapping):
            continue
        for raw in leg.get("walk_points") or []:
            if isinstance(raw, (list, tuple)) and len(raw) == 2 and _num(raw[0]) and _num(raw[1]):
                pts.append((float(raw[0]), float(raw[1])))
        if leg.get("mode") == "walk":
            for raw in leg.get("path") or []:
                if isinstance(raw, (list, tuple)) and len(raw) == 2 and _num(raw[0]) and _num(raw[1]):
                    pts.append((float(raw[0]), float(raw[1])))
            for stop in leg.get("stops") or []:
                if isinstance(stop, Mapping) and _num(stop.get("lat")) and _num(stop.get("lng")):
                    pts.append((float(stop["lat"]), float(stop["lng"])))
    return pts


def evaluate_sdot_walk_proxy(
    candidates: list[Mapping[str, Any]],
    *,
    departure_at: datetime | None,
    step45_dir: str | Path | None = None,
    sdot_locations_path: str | Path | None = None,
    radius_m: float = 200.0,
    min_reliability: float = SDOT_MIN_RELIABILITY,
    min_observed_days: int = SDOT_MIN_OBSERVED_DAYS,
) -> dict[str, Any]:
    """CityData-unobserved walk supplement using verified reliable S-DoT sensors.

    Uses per-sensor baseline-relative intensity (hour_mean / sensor_baseline_mean)
    to handle Wi-Fi MAC AP radius variance across sensors. Missing 161 outage
    hours are excluded, never treated as 0 crowding.
    """
    base_result: dict[str, Any] = {
        "candidate_id": None,
        "scope": "sdot_sensor_point_proxy",
        "kind": "historical_sensor_proxy",
        "unit": "baseline_relative_intensity",
        "proximity_search_radius_m": radius_m,
        "not_sensor_observation_radius": True,
        "not_absolute_walk_crowding": True,
        "cannot_claim_lower_absolute_pedestrians": True,
        "walk_coverage_upgraded": False,
        "not_live_pedestrian_census": True,
        "missing_period_treated_as_zero": False,
        "compared_ids": [],
        "excluded": {},
        "details": {},
        "reason": None,
    }
    if departure_at is None or departure_at.utcoffset() is None:
        return {**base_result, "reason": "departure_unverified"}
    if not any(c.get("sdot_sensor_code") or _candidate_walk_points(c) for c in candidates):
        return {**base_result, "reason": "walk_coordinates_missing"}

    try:
        catalog = sdot_sensor_reliability_catalog(
            str(resolve_step45_dir(step45_dir)),
            str(resolve_sdot_locations_path(sdot_locations_path)),
        )
    except SDOT_LOAD_ERRORS:
        return {**base_result, "reason": "sdot_bundle_unavailable"}

    dt_kst = departure_at.astimezone(KST)
    day_kind = "weekend" if dt_kst.weekday() >= 5 else "weekday"
    hour = dt_kst.hour
    sensors = catalog["sensors"]
    hourly_stats = catalog["hourly_stats"]

    scores: dict[str, float] = {}
    details: dict[str, dict[str, Any]] = {}
    excluded: dict[str, str] = {}

    for candidate in candidates:
        cid = candidate["candidate_id"]
        modes = set(candidate.get("modes") or [])
        legs = candidate.get("legs") or []
        has_walk = ("walk" in modes) or any(
            isinstance(leg, Mapping) and leg.get("mode") == "walk" for leg in legs
        ) or bool(candidate.get("walk_points") or candidate.get("sdot_sensor_code"))
        if not has_walk:
            excluded[cid] = "walk_not_applicable"
            continue

        matched_code = None
        matched_dist = None
        explicit_code = candidate.get("sdot_sensor_code")
        if explicit_code is not None:
            norm = str(explicit_code).strip().lstrip("0") or "0"
            if norm in sensors:
                matched_code, matched_dist = norm, 0.0
        else:
            pts = _candidate_walk_points(candidate)
            if not pts:
                excluded[cid] = "walk_coordinates_missing"
                continue
            best_dist = float("inf")
            for code, info in sensors.items():
                d = min(_planar_distance_m(info["latitude"], info["longitude"], lat, lng) for lat, lng in pts)
                if d <= radius_m and d < best_dist:
                    best_dist = d
                    matched_code = code
                    matched_dist = round(d, 1)

        if matched_code is None:
            excluded[cid] = "no_sdot_sensor_within_radius"
            continue

        sinfo = sensors[matched_code]
        if sinfo["reliability_ratio"] < min_reliability or not sinfo["reliable"]:
            excluded[cid] = "sdot_sensor_unreliable"
            details[cid] = {
                "status": "unreliable_sensor_excluded",
                "sensor_code": matched_code,
                "reliability_ratio": sinfo["reliability_ratio"],
            }
            continue

        stat = hourly_stats.get((matched_code, day_kind, hour))
        if stat is None or stat["observed_days"] < min_observed_days:
            excluded[cid] = "sdot_insufficient_observed_days"
            details[cid] = {
                "status": "insufficient_observed_days",
                "sensor_code": matched_code,
                "observed_days": stat["observed_days"] if stat else 0,
            }
            continue

        intensity = round(stat["mean_visitor_count"] / sinfo["baseline_mean"], 4)
        scores[cid] = intensity
        details[cid] = {
            "status": "available",
            "sensor_code": matched_code,
            "distance_m": matched_dist,
            "address": sinfo["address"],
            "region_type": sinfo["region_type"],
            "citydata_overlap": sinfo["citydata_overlap"],
            "reliability_ratio": sinfo["reliability_ratio"],
            "day_kind": day_kind,
            "hour": hour,
            "mean_visitor_count": stat["mean_visitor_count"],
            "baseline_mean": sinfo["baseline_mean"],
            "baseline_relative_intensity": intensity,
            "observed_days": stat["observed_days"],
            "global_missing_hours_excluded": catalog["global_missing_hours_excluded"],
        }

    winner = None
    reason = None
    comparison_mode = None
    if len(scores) < 2:
        reason = "fewer_than_two_reliable_sdot_candidates"
    else:
        sensor_codes = {details[cid]["sensor_code"] for cid in scores}
        best = min(scores.values())
        winners = [cid for cid, val in scores.items() if val == best]
        if len(winners) != 1:
            reason = "tie"
        elif len(sensor_codes) == 1:
            winner = winners[0]
            comparison_mode = "same_sensor_baseline"
        else:
            # Cross-sensor ratios cannot claim lower absolute pedestrian counts.
            # Only emit indirect surge guidance when the lowest sensor is near/below
            # its normal baseline (<=1.25x) while every competing sensor is surging (>=2.0x).
            other_vals = [val for cid, val in scores.items() if cid != winners[0]]
            if best <= 1.25 and all(v >= 2.0 for v in other_vals):
                winner = winners[0]
                comparison_mode = "cross_sensor_relative_surge_guidance"
            else:
                reason = "cross_sensor_surge_separation_insufficient"
                comparison_mode = "cross_sensor_reference_only"

    return {
        **base_result,
        "candidate_id": winner,
        "sdot_comparison_mode": comparison_mode,
        "compared_ids": sorted(scores),
        "values": scores,
        "excluded": excluded,
        "details": details,
        "reason": reason,
        "day_kind": day_kind,
        "hour": hour,
    }


# ---------------------------------------------------------------------------
# 2. Subway Multi-Leg Exposure Burden & Cross-Operator Comparison
# ---------------------------------------------------------------------------


def _evaluate_subway_leg_stops(
    leg: Mapping[str, Any],
    leg_index: int,
    window: Mapping[str, Any],
    *,
    step45_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Evaluate boarding station and (when ordered stops exist) traversed stops."""
    enriched = {
        **leg,
        "boarding_window_start": window["start"],
        "boarding_window_end": window["end"],
    }
    is_l9 = is_line9_label(leg.get("line"))
    primary = (
        evaluate_line9_leg(enriched, leg_index, data_dir=step45_dir)
        if is_l9 else evaluate_q3_leg(enriched, leg_index)
    )
    if primary.get("status") != "partial":
        return {"status": "unmatched", "leg_index": leg_index, "reason": primary.get("reason"), "raw": primary}

    slots = primary.get("slots") or []
    vals = [s.get("value_pct") for s in slots]
    if not slots or any(not _num(v) or v <= 0 for v in vals):
        return {"status": "unmatched", "leg_index": leg_index, "reason": "missing_slot_value", "raw": primary}

    # Evaluate traversed stations (stops[:-1]) to capture in-leg stress when available.
    stops = leg.get("stops") or []
    station_readings: list[dict[str, Any]] = [{
        "station": primary.get("board_station"),
        "mean_pct": round(sum(vals) / len(vals), 2),
        "min_pct": min(vals),
        "max_pct": max(vals),
    }]
    if isinstance(stops, list) and len(stops) >= 3:
        for pos in range(1, len(stops) - 1):
            sub_leg = {
                **enriched,
                "stops": stops[pos:],
                "onboard_direction": primary.get("direction"),
                **({"train_type": primary["train_type"]} if primary.get("train_type") else {}),
            }
            sub = (
                evaluate_line9_leg(sub_leg, leg_index, data_dir=step45_dir)
                if is_l9 else evaluate_q3_leg(sub_leg, leg_index)
            )
            sub_slots = sub.get("slots") or []
            sub_vals = [s.get("value_pct") for s in sub_slots]
            if sub.get("status") != "partial" or not sub_slots or not all(_num(v) and v > 0 for v in sub_vals):
                return {
                    "status": "unmatched",
                    "leg_index": leg_index,
                    "reason": "traversed_station_unmatched",
                    "station_index": pos,
                }
            station_readings.append({
                "station": sub.get("board_station"),
                "mean_pct": round(sum(sub_vals) / len(sub_vals), 2),
                "min_pct": min(sub_vals),
                "max_pct": max(sub_vals),
            })

    leg_mean_pct = round(sum(r["mean_pct"] for r in station_readings) / len(station_readings), 2)
    leg_min_pct = min(r["min_pct"] for r in station_readings)
    leg_max_pct = max(r["max_pct"] for r in station_readings)
    boarding_pct = station_readings[0]["mean_pct"]
    dur = leg.get("duration_min")
    dur_val = float(dur) if _num(dur) and dur > 0 else None

    return {
        "status": "verified",
        "leg_index": leg_index,
        "source": primary["source"],
        "line": primary.get("line", leg.get("line")),
        "train_type": primary.get("train_type"),
        "direction": primary.get("direction"),
        "day_kind": primary.get("day_kind"),
        "holiday_merged": bool(primary.get("holiday_merged", False)),
        "board_station": primary.get("board_station"),
        "alight_station": primary.get("alight_station"),
        "duration_min": dur_val,
        "traversed_station_count": len(station_readings),
        "station_readings": station_readings,
        "boarding_station_pct": boarding_pct,
        "leg_mean_pct": leg_mean_pct,
        "leg_min_pct": leg_min_pct,
        "leg_max_pct": leg_max_pct,
        "leg_min_burden_bound": round(dur_val * leg_min_pct, 2) if dur_val is not None else None,
        "leg_max_burden_bound": round(dur_val * leg_max_pct, 2) if dur_val is not None else None,
        "boarding_proxy_burden": round(dur_val * boarding_pct, 2) if dur_val is not None else None,
        "leg_exposure_burden": round(dur_val * leg_mean_pct, 2) if dur_val is not None else None,
        "segment_times_verified": len(station_readings) == 1,
        "window": window,
    }


def evaluate_subway_multi_leg_exposure(
    candidate: Mapping[str, Any],
    *,
    departure_at: datetime | None,
    uncertainty_minutes: float = 0.0,
    timing_verified: bool = False,
    step45_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Compute multi-leg (including transfers) subway congestion exposure burden."""
    legs = candidate.get("legs") or []
    subway_indices = [i for i, leg in enumerate(legs) if isinstance(leg, Mapping) and leg.get("mode") == "subway"]
    if not subway_indices:
        return {"status": "not_applicable", "reason": "no_subway_leg", "legs": []}
    if not timing_verified or departure_at is None or departure_at.utcoffset() is None:
        return {"status": "unobserved", "reason": "boarding_timing_unverified", "legs": []}

    windows = {
        row["leg_index"]: row
        for row in boarding_windows(candidate, departure_at=departure_at, uncertainty_minutes=uncertainty_minutes)
    }
    evaluated = []
    for idx in subway_indices:
        win = windows.get(idx, {})
        if "start" not in win:
            evaluated.append({"status": "unmatched", "leg_index": idx, "reason": win.get("reason", "window_missing")})
            continue
        evaluated.append(_evaluate_subway_leg_stops(legs[idx], idx, win, step45_dir=step45_dir))

    verified = [e for e in evaluated if e["status"] == "verified"]
    if len(verified) != len(subway_indices) or any(e["duration_min"] is None for e in verified):
        return {
            "status": "partial_or_unmatched",
            "reason": "incomplete_subway_leg_exposure",
            "verified_legs": len(verified),
            "total_subway_legs": len(subway_indices),
            "legs": evaluated,
        }

    total_dur = sum(e["duration_min"] for e in verified)
    total_burden = round(sum(e["leg_exposure_burden"] for e in verified), 2)
    min_bound = round(sum(e["leg_min_burden_bound"] for e in verified), 2)
    max_bound = round(sum(e["leg_max_burden_bound"] for e in verified), 2)
    boarding_burden = round(sum(e["boarding_proxy_burden"] for e in verified), 2)
    weighted_avg = round(total_burden / total_dur, 2)
    peak_pct = max(e["leg_max_pct"] for e in verified)
    tier_label, tier_rank = congestion_tier(weighted_avg)
    sources = sorted({e["source"] for e in verified})
    day_kinds = sorted({e["day_kind"] for e in verified if e.get("day_kind")})

    return {
        "status": "verified",
        "sources": sources,
        "single_source": sources[0] if len(sources) == 1 else None,
        "day_kinds": day_kinds,
        "holiday_merged": any(e.get("holiday_merged") for e in verified),
        "total_subway_legs": len(verified),
        "has_transfer_subway": len(verified) >= 2,
        "total_subway_duration_min": round(total_dur, 2),
        "min_exposure_bound": min_bound,
        "max_exposure_bound": max_bound,
        "boarding_proxy_burden": boarding_burden,
        "total_exposure_burden": total_burden,
        "duration_weighted_avg_pct": weighted_avg,
        "peak_station_pct": peak_pct,
        "comfort_tier": tier_label,
        "comfort_tier_rank": tier_rank,
        "segment_times_verified": all(e["segment_times_verified"] for e in verified),
        "exposure_basis": "leg_duration_bound_and_station_proxy_without_segment_times",
        "legs": evaluated,
    }


def _normalized_day_group(day_kinds: list[str]) -> str | None:
    if not day_kinds:
        return None
    if all(d == "평일" for d in day_kinds):
        return "weekday"
    if all(d in ("토요일", "일요일", "휴일") for d in day_kinds):
        return "weekend_holiday"
    return None


def compare_subway_exposure(
    candidates: list[Mapping[str, Any]],
    *,
    departure_at: datetime | None,
    uncertainty_minutes: float = 0.0,
    timing_verified: bool = False,
    allow_cross_operator: bool = True,
    cross_operator_margin_pct: float = CROSS_OPERATOR_MARGIN_PCT,
    step45_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Compare subway candidates via multi-leg exposure burden (same or cross-operator).

    - Same-operator (1~8 Q3 or 9호선 2026 일반·급행): compares total_exposure_burden
      (Σ leg_duration_min × leg_mean_pct) directly across verified legs including
      transfers.
    - Cross-operator (1~8 Q3 vs 9호선 2026): grounded in the shared statutory
      160 persons/car = 100% standard, requires BOTH strict statutory comfort-tier
      separation AND a conservative >=15%p margin on duration-weighted average %.
    """
    profiles: dict[str, dict[str, Any]] = {}
    excluded: dict[str, str] = {}
    for candidate in candidates:
        cid = candidate["candidate_id"]
        prof = evaluate_subway_multi_leg_exposure(
            candidate,
            departure_at=departure_at,
            uncertainty_minutes=uncertainty_minutes,
            timing_verified=timing_verified,
            step45_dir=step45_dir,
        )
        if prof["status"] == "verified":
            profiles[cid] = prof
        else:
            excluded[cid] = prof.get("reason", prof["status"])

    if len(profiles) < 2:
        return {
            "candidate_id": None,
            "scope": "subway_multi_leg_exposure",
            "reason": "fewer_than_two_verified_subway_candidates",
            "compared_ids": sorted(profiles),
            "excluded": excluded,
            "profiles": profiles,
            "cross_operator": False,
        }

    single_sources = {p["single_source"] for p in profiles.values()}
    day_groups = {_normalized_day_group(p["day_kinds"]) for p in profiles.values()}
    if len(day_groups) != 1 or None in day_groups:
        return {
            "candidate_id": None,
            "scope": "subway_multi_leg_exposure",
            "reason": "different_day_kind",
            "compared_ids": sorted(profiles),
            "excluded": excluded,
            "profiles": profiles,
            "cross_operator": False,
        }

    # Case A: Same operator source (all Q3 1~8 or all Line 9 2026) -> direct exposure burden.
    if len(single_sources) == 1 and None not in single_sources:
        same_source = next(iter(single_sources))
        # Ensure exact day_kind match for Q3 (Saturday vs Sunday separated).
        if same_source == Q3_SOURCE and len({tuple(p["day_kinds"]) for p in profiles.values()}) != 1:
            return {
                "candidate_id": None,
                "scope": "subway_multi_leg_exposure",
                "reason": "different_q3_day_kind",
                "compared_ids": sorted(profiles),
                "excluded": excluded,
                "profiles": profiles,
                "cross_operator": False,
            }
        burdens = {cid: p["total_exposure_burden"] for cid, p in profiles.items()}
        board_burdens = {cid: p["boarding_proxy_burden"] for cid, p in profiles.items()}
        bounds = {cid: [p["min_exposure_bound"], p["max_exposure_bound"]] for cid, p in profiles.items()}
        # 1) Strict bound dominance: invariant to ANY unknown per-station travel time split.
        strict_winners = [
            cid for cid, p in profiles.items()
            if all(p["max_exposure_bound"] < other["min_exposure_bound"]
                   for other_id, other in profiles.items() if other_id != cid)
        ]
        if len(strict_winners) == 1:
            winner = strict_winners[0]
            method = "strict_time_split_invariant_bound_dominance"
            reason = None
        else:
            # 2) Concordant proxy: uniform-station proxy AND boarding-station proxy must agree.
            best_mean = min(burdens.values())
            mean_winners = [cid for cid, b in burdens.items() if b == best_mean]
            best_board = min(board_burdens.values())
            board_winners = [cid for cid, b in board_burdens.items() if b == best_board]
            if len(mean_winners) == 1 and mean_winners == board_winners:
                winner = mean_winners[0]
                method = "concordant_station_proxy_unverified_segment_times"
                reason = None
            else:
                winner = None
                method = "ambiguous_segment_time_split"
                reason = "tie" if len(mean_winners) > 1 else "segment_time_split_sensitive_conflict"
        return {
            "candidate_id": winner,
            "scope": "subway_multi_leg_exposure",
            "source": same_source,
            "unit": "capacity_pct_minutes_bound_or_proxy",
            "comparison_method": method,
            "segment_times_verified": all(p["segment_times_verified"] for p in profiles.values()),
            "compared_ids": sorted(profiles),
            "values": burdens,
            "exposure_bounds": bounds,
            "boarding_proxy_values": board_burdens,
            "weighted_avg_pct": {cid: p["duration_weighted_avg_pct"] for cid, p in profiles.items()},
            "excluded": excluded,
            "profiles": profiles,
            "cross_operator": False,
            "reason": reason,
        }

    # Case B: Cross-operator (1~8 Q3 vs 9호선 2026) -> experimental tier + margin check.
    if not allow_cross_operator:
        return {
            "candidate_id": None,
            "scope": "cross_operator_subway_capacity_tier",
            "reason": "cross_operator_disabled",
            "compared_ids": sorted(profiles),
            "excluded": excluded,
            "profiles": profiles,
            "cross_operator": True,
        }
    if day_groups != {"weekday"}:
        return {
            "candidate_id": None,
            "scope": "cross_operator_subway_capacity_tier",
            "reason": "cross_operator_holiday_definition_mismatch",
            "compared_ids": sorted(profiles),
            "excluded": excluded,
            "profiles": profiles,
            "cross_operator": True,
            "is_official_threshold": False,
        }

    avg_pcts = {cid: p["duration_weighted_avg_pct"] for cid, p in profiles.items()}
    winners = [
        cid for cid, prof in profiles.items()
        if all(
            prof["comfort_tier_rank"] < other["comfort_tier_rank"]
            and prof["duration_weighted_avg_pct"] + cross_operator_margin_pct <= other["duration_weighted_avg_pct"]
            for other_id, other in profiles.items() if other_id != cid
        )
    ]
    winner = winners[0] if len(winners) == 1 else None
    return {
        "candidate_id": winner,
        "scope": "cross_operator_subway_capacity_tier",
        "source": "standardized_160_per_car_capacity_pct",
        "unit": "statutory_capacity_tier_and_experimental_margin",
        "compared_ids": sorted(profiles),
        "values": avg_pcts,
        "comfort_tiers": {cid: p["comfort_tier"] for cid, p in profiles.items()},
        "excluded": excluded,
        "profiles": profiles,
        "cross_operator": True,
        "experimental_margin_pct": cross_operator_margin_pct,
        "cross_operator_margin_pct": cross_operator_margin_pct,
        "is_official_threshold": False,
        "operator_period_mismatch_acknowledged": True,
        "cross_operator_caveat": (
            "1~8호선(서울교통공사 2026 Q3)과 9호선(서울시메트로9호선 2026.07, 6량 편성)은 "
            "1량 160명=100% 기준을 공유하나 조사기간·운영사·측정표본이 다릅니다. "
            f"{cross_operator_margin_pct:g}%p 격차는 공식 검증 기준이 아닌 실험용 안전 여백이며 평일 비교에만 조건부 적용합니다."
        ),
        "reason": None if winner else "cross_operator_margin_insufficient",
    }


# ---------------------------------------------------------------------------
# 3. Bus Dual-Track Evaluation (Live Vehicle vs Historical OA-12913 Stop Demand)
# ---------------------------------------------------------------------------


def evaluate_bus_dual_track(
    candidates: list[Mapping[str, Any]],
    live_bus_evidence: Mapping[str, Mapping[str, Any]] | None,
    *,
    now: datetime,
    bus_flows: Mapping | None = None,
    hour: int | None = None,
) -> dict[str, Any]:
    """Keep live bus vehicle crowding strictly separate from historical OA-12913 demand."""
    # Track A: Live identified vehicle crowding (code 3 < 4 < 5 < 6, <=120s fresh, 0 = missing).
    live_input: dict[str, dict[str, Any]] = {}
    live_status: dict[str, str] = {}
    for candidate in candidates:
        cid = candidate["candidate_id"]
        modes = set(candidate.get("modes") or [])
        legs = candidate.get("legs") or []
        has_bus = ("bus" in modes) or any(isinstance(leg, Mapping) and leg.get("mode") == "bus" for leg in legs)
        if not has_bus:
            live_status[cid] = "not_applicable"
            continue
        row = (live_bus_evidence or {}).get(cid)
        if not isinstance(row, Mapping):
            live_status[cid] = "unobserved"
            continue
        cloned = dict(row)
        if cloned.get("status") in ("failed", "timeout", "missing", "stale"):
            cloned["verified"] = False
            live_status[cid] = str(cloned["status"])
        else:
            try:
                obs = datetime.fromisoformat(str(cloned["observed_at"]))
                age = (now - obs).total_seconds()
                fresh = 0 <= age <= 120
            except (KeyError, TypeError, ValueError):
                fresh = False
            if not fresh:
                cloned["verified"] = False
                live_status[cid] = "stale"
            elif cloned.get("value") == 0:
                cloned["verified"] = False
                live_status[cid] = "unobserved_code_zero"
            else:
                live_status[cid] = "available" if cloned.get("verified") is True else "unverified"
        live_input[cid] = {"bus_vehicle": cloned}

    live_comp = compare_candidates(candidates, live_input)["proposals"]["bus_vehicle"]
    live_track = {**live_comp, "statuses": live_status}

    # Track B: Historical unique-ID bus stop demand (OA-12913), NEVER equated with vehicle crowding.
    # Require concordant dominance on BOTH absolute monthly hour boardings AND relative_to_stop_peak
    # so different stops' self-normalized ratios never claim false crowding superiority.
    hist_scores: dict[str, float] = {}
    hist_counts: dict[str, float] = {}
    hist_details: dict[str, dict[str, Any]] = {}
    hist_excluded: dict[str, str] = {}
    if bus_flows is not None and hour is not None and 0 <= hour <= 23:
        for candidate in candidates:
            cid = candidate["candidate_id"]
            bus_legs = [
                leg for leg in (candidate.get("legs") or [])
                if isinstance(leg, Mapping) and leg.get("mode") == "bus"
            ]
            if not bus_legs:
                hist_excluded[cid] = "bus_not_applicable"
                continue
            first_bus = bus_legs[0]
            route_no = first_bus.get("line") or first_bus.get("route_number")
            stop_id = first_bus.get("board_stop_id") or first_bus.get("stop_id")
            ars_id = first_bus.get("board_ars_id") or first_bus.get("ars_id")
            if not all(isinstance(x, str) and x.strip() for x in (route_no, stop_id, ars_id)):
                hist_excluded[cid] = "bus_stop_identity_unverified"
                continue
            reading = bus_stop_demand(
                bus_flows, route=route_no.strip(), stop_id=stop_id.strip(), ars_id=ars_id.strip(), hour=hour
            )
            if reading.get("status") != "historical":
                hist_excluded[cid] = str(reading.get("status", "unobserved"))
                continue
            hist_scores[cid] = round(reading["relative_to_stop_peak"], 4)
            hist_counts[cid] = round(float(reading["count"]), 2)
            hist_details[cid] = reading

    hist_winner = None
    hist_reason = None
    if bus_flows is None or hour is None:
        hist_reason = "bus_flows_or_hour_unavailable"
    elif len(hist_scores) < 2:
        hist_reason = "fewer_than_two_verified_bus_stops"
    else:
        best_ratio = min(hist_scores.values())
        ratio_winners = [cid for cid, val in hist_scores.items() if val == best_ratio]
        best_count = min(hist_counts.values())
        count_winners = [cid for cid, val in hist_counts.items() if val == best_count]
        if len(ratio_winners) == 1 and ratio_winners == count_winners:
            candidate_win = count_winners[0]
            other_counts = [v for cid, v in hist_counts.items() if cid != candidate_win]
            if all(best_count <= 0.75 * oc for oc in other_counts):
                hist_winner = candidate_win
                hist_reason = None
            else:
                hist_reason = "bus_demand_volume_gap_insufficient"
        elif len(ratio_winners) > 1 or len(count_winners) > 1:
            hist_reason = "tie"
        else:
            hist_reason = "bus_demand_volume_vs_peak_ratio_conflict"

    historical_track = {
        "candidate_id": hist_winner,
        "scope": "bus_stop_historical_demand_guidance",
        "kind": "historical_stop_demand",
        "unit": "concordant_monthly_boardings_and_peak_ratio",
        "not_vehicle_crowding": True,
        "compared_ids": sorted(hist_scores),
        "values": hist_scores,
        "monthly_boardings": hist_counts,
        "excluded": hist_excluded,
        "details": hist_details,
        "reason": hist_reason,
    }
    return {"live_vehicle": live_track, "historical_stop_demand": historical_track}


# ---------------------------------------------------------------------------
# 4. Stage 0 + Stage 1 + Stage 2 Adaptive Staged Multi-Evidence Selector
# ---------------------------------------------------------------------------


def _build_decision_badge(
    *,
    crowd_recommendation_mode: str,
    feasible_count: int,
    compared_count: int,
    selected_id: str | None,
    costs: Mapping[str, Mapping[str, Any]],
    parity_levels: list[str],
    reason: str | None,
) -> dict[str, Any]:
    extra_min = (costs.get(selected_id) or {}).get("extra_minutes") if selected_id else None
    extra_txt = (
        f"최단 대비 +{extra_min:g}분" if isinstance(extra_min, (int, float)) and extra_min > 0
        else "최단 시간" if selected_id else ""
    )
    scope_txt = f"적격 {feasible_count}개 중 {compared_count}개 비교" if feasible_count and compared_count else ""

    if crowd_recommendation_mode == "live_observed_advantage":
        parts = [p for p in (scope_txt, "출발·도착 도보·차내 혼잡 제외", extra_txt) if p]
        return {
            "title": "실시간 혼잡 적음",
            "summary": "확인된 역 주변·제공 구간 실시간 혼잡이 가장 낮은 후보예요." + (f" ({' · '.join(parts)})" if parts else ""),
            "is_live": True,
            "is_historical": False,
            "is_indirect_proxy": False,
        }
    if crowd_recommendation_mode == "historical_subway_conditional":
        return {
            "title": "과거 차내 기준 제안",
            "summary": "실시간 혼잡 차이가 뚜렷하지 않아 공식 과거 지하철 차내 평균이 낮은 후보를 제안해요. 현재 열차 혼잡이 아닙니다."
            + (f" ({scope_txt})" if scope_txt else ""),
            "is_live": False,
            "is_historical": True,
            "is_indirect_proxy": False,
        }
    if crowd_recommendation_mode == "live_parity_fastest_fallback":
        level_txt = ", ".join(parity_levels) if parity_levels else "비슷한 수준"
        return {
            "title": "혼잡 비슷 · 빠른 경로",
            "summary": f"확인된 역 주변 실시간 혼잡이 후보마다 비슷해요({level_txt}). 가장 빠른 후보를 안내하며 구간별 정보를 볼 수 있어요.",
            "is_live": True,
            "is_historical": False,
            "is_indirect_proxy": False,
        }
    if crowd_recommendation_mode == "tradeoff_alternatives":
        return {
            "title": "대안 비교",
            "summary": "실시간·수단별 혼잡 근거가 달라 단일 순위 대신 대안을 나란히 안내해요.",
            "is_live": False,
            "is_historical": False,
            "is_indirect_proxy": False,
        }
    if crowd_recommendation_mode == "indirect_proxy_guidance":
        return {
            "title": "간접 지표 참고 안내",
            "summary": "지점 센서 또는 과거 정류장 승하차 통계 기반 간접 참고 정보예요. 실시간 혼잡 우위가 아닙니다.",
            "is_live": False,
            "is_historical": True,
            "is_indirect_proxy": True,
        }
    return {
        "title": "부분 정보 안내",
        "summary": "혼잡을 비교할 수 있는 구간 근거가 부족해 확인된 구간 정보만 제공해요."
        + (f" (사유: {reason})" if reason else ""),
        "is_live": False,
        "is_historical": False,
        "is_indirect_proxy": False,
    }


def build_crowd_decision_view(
    staged: Mapping[str, Any],
    *,
    is_mock: bool = False,
) -> dict[str, Any]:
    """Build the canonical STEP 57 UI/Chatbot decision contract (de-identified, no geometry)."""
    mode = staged.get("crowd_recommendation_mode") or "insufficient_observation"
    proxy_only = mode == "indirect_proxy_guidance" or staged.get("selection_tier") == "tier3_supplementary_proxy"
    selected_id = None if proxy_only else staged.get("selected_candidate_id")
    if proxy_only:
        mode = "insufficient_observation"
    badge = (None if proxy_only else staged.get("badge")) or _build_decision_badge(
        crowd_recommendation_mode=mode,
        feasible_count=len(staged.get("feasible_cohort") or []),
        compared_count=len(staged.get("compared_ids") or []),
        selected_id=selected_id,
        costs=staged.get("costs") or {},
        parity_levels=[],
        reason=staged.get("reason"),
    )
    sanitized_reasons = {
        cid: ("missing_station_endpoint" if reason == "missing_path_endpoint" else str(reason).replace("path", "geometry"))
        for cid, reason in (staged.get("uncompared_reasons") or {}).items()
    }
    return {
        "schema_version": "crowd-d-v1",
        "is_mock": bool(is_mock),
        "crowd_recommendation_mode": mode,
        "selection_status": "withheld" if proxy_only else staged.get("selection_status", "withheld"),
        "recommendation_level": "withheld" if proxy_only else staged.get("recommendation_level", "withheld"),
        "selected_candidate_id": selected_id,
        "fastest_candidate_id": staged.get("fastest_candidate_id"),
        "selection_tier": None if proxy_only else staged.get("selection_tier"),
        "selection_basis": [] if proxy_only else list(staged.get("selection_basis") or []),
        "confidence": None if proxy_only else staged.get("confidence"),
        "indirect_proxy_guidance": (staged.get("recommendation_contract") or {}).get("indirect_proxy_guidance"),
        "badge": badge,
        "feasible_cohort": list(staged.get("feasible_cohort") or []),
        "compared_ids": list(staged.get("compared_ids") or []),
        "uncompared_eligible_ids": list(staged.get("uncompared_eligible_ids") or []),
        "uncompared_reasons": sanitized_reasons,
        "comparison_coverage": staged.get("comparison_coverage", "none"),
        "cohort_coverage_ratio": staged.get("cohort_coverage_ratio", 0.0),
        "comparison_scopes": dict(staged.get("comparison_scopes") or {}),
        "applicability": dict(staged.get("applicability") or {}),
        "unobserved_risks": dict(staged.get("unobserved_risks") or {}),
        "pareto_alternatives": [] if proxy_only else list(staged.get("pareto_alternatives") or []),
        "excluded_closures": dict(staged.get("excluded_closures") or {}),
        "reason": "proxy_reference_only" if proxy_only else staged.get("reason"),
        "secondary_notes": list(staged.get("secondary_notes") or []),
        "limitations": list(staged.get("limitations") or []),
        "whole_route_crowding_claim": False,
        "operational_recommendation_unchanged": True,
    }


def select_less_crowded_candidate(
    candidates: list[Mapping[str, Any]],
    *,
    departure_at: datetime | None = None,
    now: datetime | None = None,
    citydata_decision: Mapping[str, Any] | None = None,
    live_bus_evidence: Mapping[str, Mapping[str, Any]] | None = None,
    incidents: list[Mapping[str, Any]] | None = None,
    road_context: Mapping[str, Mapping[str, Any]] | None = None,
    bus_flows: Mapping | None = None,
    orgn_ct_context: Mapping[str, Mapping[str, Any]] | None = None,
    timing_verified: bool = False,
    uncertainty_minutes: float = 0.0,
    allow_cross_operator: bool = True,
    enabled_sources: set[str] | None = None,
    step45_dir: str | Path | None = None,
    sdot_locations_path: str | Path | None = None,
    max_extra_minutes: float = MAX_EXTRA_MINUTES,
    max_extra_ratio: float = MAX_EXTRA_RATIO,
) -> dict[str, Any]:
    """Adaptive staged less-crowded selector without arbitrary score mixing.

    `enabled_sources` supports clean leave-one-source-out ablation experiments:
    default includes {"citydata", "bus_live", "subway_q3", "subway_line9",
    "cross_operator", "subway_bounds", "sdot", "bus_csv", "utic_closure",
    "topis_road", "orgn_ct"}.
    """
    checkpoint()
    active = set(enabled_sources) if enabled_sources is not None else {
        "citydata", "bus_live", "subway_q3", "subway_line9", "cross_operator",
        "subway_bounds", "sdot", "bus_csv", "utic_closure", "topis_road", "orgn_ct",
    }
    clock = now or departure_at or datetime(2026, 12, 14, 20, 0, tzinfo=KST)
    if clock.utcoffset() is None:
        raise ValueError("timezone_required")

    valid = [c for c in candidates if isinstance(c.get("candidate_id"), str) and _num(c.get("duration_min")) and c["duration_min"] > 0]
    if not valid:
        return {
            "selection_status": "withheld",
            "crowd_recommendation_mode": "insufficient_observation",
            "recommendation_level": "withheld",
            "recommendation_contract": {
                "whole_route_recommendation": None,
                "mode_conditional_recommendation": None,
                "indirect_proxy_guidance": None,
            },
            "selected_candidate_id": None,
            "fastest_candidate_id": None,
            "selection_tier": None,
            "confidence": None,
            "selection_basis": [],
            "badge": _build_decision_badge(
                crowd_recommendation_mode="insufficient_observation",
                feasible_count=0,
                compared_count=0,
                selected_id=None,
                costs={},
                parity_levels=[],
                reason="no_valid_candidates",
            ),
            "pareto_alternatives": [],
            "feasible_cohort": [],
            "compared_ids": [],
            "uncompared_eligible_ids": [],
            "uncompared_reasons": {},
            "comparison_coverage": "none",
            "cohort_coverage_ratio": 0.0,
            "excluded_closures": {},
            "reason": "no_valid_candidates",
            "whole_route_crowding_claim": False,
            "operational_recommendation_unchanged": True,
            "limitations": ["유효한 경로 후보가 없어 혼잡 비교를 보류했습니다."],
        }

    shortest = min(c["duration_min"] for c in valid)
    costs = {
        c["candidate_id"]: {
            "duration_min": c["duration_min"],
            "extra_minutes": round(c["duration_min"] - shortest, 2),
            "transfers": c.get("transfers"),
        }
        for c in valid
    }
    detour_cohort = [
        c for c in valid
        if c["duration_min"] - shortest <= max_extra_minutes
        and c["duration_min"] <= shortest * (1 + max_extra_ratio)
    ]

    # Stage 0: Verified active exact-route/direction closure exclusion (UTIC / official).
    excluded_closures: dict[str, str] = {}
    event_states: dict[str, str] = {}
    for candidate in detour_cohort:
        checkpoint()
        cid = candidate["candidate_id"]
        event_states[cid] = "unknown"
        if "utic_closure" not in active:
            continue
        for inc in incidents or []:
            if inc.get("candidate_id") != cid:
                continue
            try:
                start = datetime.fromisoformat(str(inc["start"]))
                end = datetime.fromisoformat(str(inc["end"]))
                obs = datetime.fromisoformat(str(inc["observed_at"]))
                is_active = start <= clock < end and 0 <= (clock - obs).total_seconds() <= 120
            except (KeyError, TypeError, ValueError):
                continue
            if not is_active or inc.get("verified") is not True or not inc.get("source"):
                if event_states[cid] == "unknown":
                    event_states[cid] = "unverified_or_stale"
                continue
            if inc.get("status") == "normal" and inc.get("exact_route_match") is True and cid not in excluded_closures:
                event_states[cid] = "confirmed_normal"
            elif (inc.get("status") == "closure" and inc.get("exact_route_match") is True
                  and inc.get("direction_match") is True):
                excluded_closures[cid] = "verified_active_closure"
                event_states[cid] = "affected"
            elif event_states[cid] == "unknown":
                event_states[cid] = "nearby_reference"

    feasible = [c for c in detour_cohort if c["candidate_id"] not in excluded_closures]
    feasible_ids = [c["candidate_id"] for c in feasible]
    if not feasible:
        return {
            "selection_status": "withheld",
            "crowd_recommendation_mode": "insufficient_observation",
            "recommendation_level": "withheld",
            "recommendation_contract": {
                "whole_route_recommendation": None,
                "mode_conditional_recommendation": None,
                "indirect_proxy_guidance": None,
            },
            "selected_candidate_id": None,
            "fastest_candidate_id": None,
            "selection_tier": None,
            "confidence": None,
            "selection_basis": [],
            "badge": _build_decision_badge(
                crowd_recommendation_mode="insufficient_observation",
                feasible_count=0,
                compared_count=0,
                selected_id=None,
                costs=costs,
                parity_levels=[],
                reason="all_eligible_candidates_excluded_by_closure",
            ),
            "pareto_alternatives": [],
            "feasible_cohort": [],
            "compared_ids": [],
            "comparison_scopes": {},
            "uncompared_eligible_ids": [],
            "uncompared_reasons": {},
            "cohort_coverage_ratio": 0.0,
            "comparison_coverage": "none",
            "excluded_closures": excluded_closures,
            "costs": costs,
            "applicability": {},
            "unobserved_risks": {},
            "reason": "all_eligible_candidates_excluded_by_closure",
            "whole_route_crowding_claim": False,
            "operational_recommendation_unchanged": True,
            "limitations": ["검증된 활성 통제로 비교 가능한 우회 적격 후보가 남아 있지 않습니다."],
        }

    fastest_cand = min(
        feasible,
        key=lambda c: (
            c["duration_min"],
            c["transfers"] if _num(c.get("transfers")) and c["transfers"] >= 0 else 0,
        ),
    )
    fastest_id = fastest_cand["candidate_id"]

    # Filter subway candidates according to enabled_sources for clean ablation.
    def _filter_subway_candidates(rows: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
        out = []
        for c in rows:
            new_legs = []
            for leg in c.get("legs") or []:
                if isinstance(leg, Mapping) and leg.get("mode") == "subway":
                    if is_line9_label(leg.get("line")) and "subway_line9" not in active:
                        continue
                    if not is_line9_label(leg.get("line")) and "subway_q3" not in active:
                        continue
                new_legs.append(leg)
            out.append({**c, "legs": new_legs})
        return out

    subway_candidates = _filter_subway_candidates(feasible)
    checkpoint()

    # --- Tier 1: Live Direct Signals ---
    city_sig: dict[str, Any] = {
        "candidate_id": None,
        "scope": "citydata_observed_segments",
        "status": "unobserved",
        "reason": "citydata_unavailable",
        "compared_ids": [],
        "excluded": {},
    }
    city_parity_sig: dict[str, Any] | None = None
    city_conflict: dict[str, Any] | None = None
    if "citydata" in active and isinstance(citydata_decision, Mapping):
        subset = citydata_decision.get("subset_comparison")
        cd_cid = citydata_decision.get("candidate_id")
        if excluded_closures and (cd_cid or (isinstance(subset, Mapping) and subset.get("candidate_id"))):
            city_sig["reason"] = "citydata_revalidation_required_after_closure"
        elif isinstance(subset, Mapping):
            sub_status = subset.get("status")
            sub_compared = [cid for cid in (subset.get("compared_ids") or []) if cid in feasible_ids]
            sub_excluded = dict(subset.get("excluded_reasons") or {})
            if sub_status == "advantage" and isinstance(subset.get("candidate_id"), str) and subset["candidate_id"] in feasible_ids:
                city_sig = {
                    "candidate_id": subset["candidate_id"],
                    "scope": "observed_segments",
                    "status": "available",
                    "basis": list(subset.get("basis") or []),
                    "compared_ids": sub_compared,
                    "excluded": sub_excluded,
                    "access_walk_missing": bool(subset.get("access_walk_missing")),
                    "reason": citydata_decision.get("message", "관측 구간 우위"),
                }
            elif sub_status == "conflict":
                city_conflict = dict(subset)
                city_sig = {
                    "candidate_id": None,
                    "scope": "observed_segments",
                    "status": "conflict",
                    "basis": list(subset.get("basis") or []),
                    "compared_ids": sub_compared,
                    "excluded": sub_excluded,
                    "reason": subset.get("reason") or "citydata_station_vs_walk_conflict",
                }
            elif (sub_status == "parity" and sub_compared and subset.get("parity_levels")
                  and set(subset["parity_levels"]) <= {"여유", "보통"}):
                city_parity_sig = {
                    "parity": True,
                    "basis": list(subset.get("basis") or ["S"]),
                    "compared_ids": sub_compared,
                    "excluded": sub_excluded,
                    "parity_levels": list(subset.get("parity_levels") or []),
                    "access_walk_missing": bool(subset.get("access_walk_missing")),
                    "reason": subset.get("reason") or "equal_distribution",
                }
                city_sig = {
                    "candidate_id": None,
                    "scope": "observed_segments",
                    "status": "parity",
                    "basis": list(subset.get("basis") or ["S"]),
                    "compared_ids": sub_compared,
                    "excluded": sub_excluded,
                    "parity_levels": list(subset.get("parity_levels") or []),
                    "reason": "live_parity_confirmed",
                }
            else:
                city_sig["reason"] = subset.get("reason") or citydata_decision.get("message", "citydata_withheld")
                city_sig["excluded"] = sub_excluded
        elif (citydata_decision.get("scope") == "observed_segments"
                and isinstance(cd_cid, str) and cd_cid in feasible_ids and not excluded_closures):
            city_sig = {
                "candidate_id": cd_cid,
                "scope": "observed_segments",
                "status": "available",
                "compared_ids": [cid for cid in (citydata_decision.get("eligible_ids") or feasible_ids) if cid in feasible_ids],
                "excluded": {},
                "reason": citydata_decision.get("message", "관측 구간 우위"),
            }
        else:
            city_sig["reason"] = citydata_decision.get("message", "citydata_withheld")

    hour_kst = departure_at.astimezone(KST).hour if departure_at and departure_at.utcoffset() is not None else None
    bus_eval = evaluate_bus_dual_track(
        feasible,
        live_bus_evidence if "bus_live" in active else None,
        now=clock,
        bus_flows=bus_flows if "bus_csv" in active else None,
        hour=hour_kst,
    )
    checkpoint()

    # --- Tier 2: Verified Historical Subway Onboard Signals ---
    subway_exposure = compare_subway_exposure(
        subway_candidates,
        departure_at=departure_at,
        uncertainty_minutes=uncertainty_minutes,
        timing_verified=timing_verified,
        allow_cross_operator=allow_cross_operator and ("cross_operator" in active),
        step45_dir=step45_dir,
    )
    checkpoint()
    subway_bounds = (
        compare_total_duration_bounds(
            subway_candidates,
            departure_at=departure_at,
            step45_dir=str(resolve_step45_dir(step45_dir)) if step45_dir is not None else None,
        )
        if "subway_bounds" in active else
        {"candidate_id": None, "reason": "disabled_in_ablation", "scope": "historical_first_boarding_window"}
    )
    checkpoint()

    # --- Tier 3: Supplementary Verified Proxies (CityData-unobserved supplement / bus CSV) ---
    sdot_proxy = (
        evaluate_sdot_walk_proxy(
            feasible,
            departure_at=departure_at,
            step45_dir=step45_dir,
            sdot_locations_path=sdot_locations_path,
        )
        if "sdot" in active else
        {"candidate_id": None, "scope": "sdot_sensor_point_proxy", "reason": "disabled_in_ablation",
         "walk_coverage_upgraded": False}
    )
    checkpoint()

    # Per-candidate mode applicability & unobserved transit risk (never treat unobserved as zero).
    applicability: dict[str, dict[str, str]] = {}
    unobserved_risks: dict[str, dict[str, Any]] = {}
    cd_signals = (citydata_decision or {}).get("signals") if isinstance(citydata_decision, Mapping) else None
    for c in feasible:
        checkpoint()
        cid = c["candidate_id"]
        legs = c.get("legs") or []
        modes = set(c.get("modes") or []) | {
            leg.get("mode") for leg in legs if isinstance(leg, Mapping) and isinstance(leg.get("mode"), str)
        }
        has_walk = "walk" in modes
        has_subway = "subway" in modes
        has_bus = "bus" in modes
        subway_legs = [leg for leg in legs if isinstance(leg, Mapping) and leg.get("mode") == "subway"]
        bus_legs = [leg for leg in legs if isinstance(leg, Mapping) and leg.get("mode") == "bus"]
        transit_min = sum(
            float(leg["duration_min"]) for leg in (*subway_legs, *bus_legs)
            if _num(leg.get("duration_min")) and leg["duration_min"] > 0
        )
        bus_live_st = bus_eval["live_vehicle"]["statuses"].get(cid, "not_applicable" if not has_bus else "unobserved")
        bus_unobserved_live = has_bus and bus_live_st != "available"
        unobs_live_min = sum(
            float(leg["duration_min"]) for leg in bus_legs
            if bus_unobserved_live and _num(leg.get("duration_min")) and leg["duration_min"] > 0
        )

        if not has_subway:
            s_app = "not_applicable"
        elif isinstance(cd_signals, Mapping) and cid in cd_signals:
            s_cov = (cd_signals[cid].get("S") or {}).get("coverage") or []
            s_app = "available" if (s_cov and min(s_cov) >= 0.60) else "unobserved"
        elif cid in city_sig.get("compared_ids", []):
            s_app = "available"
        else:
            s_app = "unobserved"

        if not has_walk:
            p_app = "not_applicable"
        elif isinstance(cd_signals, Mapping) and cid in cd_signals:
            p_cov = (cd_signals[cid].get("P") or {}).get("coverage") or []
            p_app = "available_provided_only" if (p_cov and min(p_cov) >= 0.60) else "unobserved"
        else:
            p_app = "unobserved"

        if not has_subway:
            sub_hist_app = "not_applicable"
        elif cid in (subway_exposure.get("profiles") or {}):
            sub_hist_app = "verified_exposure"
        elif cid in (subway_bounds.get("ranges") or {}):
            sub_hist_app = "window_bounds"
        else:
            sub_hist_app = "unobserved"

        if not has_bus:
            bus_hist_app = "not_applicable"
        elif cid in (bus_eval["historical_stop_demand"].get("compared_ids") or []):
            bus_hist_app = "historical_proxy"
        else:
            bus_hist_app = "unobserved"

        unobs_live_modes: list[str] = []
        if bus_unobserved_live:
            unobs_live_modes.append("bus_live")
        if has_subway and s_app == "unobserved":
            unobs_live_modes.append("subway_station_live")

        unobs_hist_modes: list[str] = []
        if has_bus:
            unobs_hist_modes.append("bus_onboard")
        if has_subway and sub_hist_app == "unobserved":
            unobs_hist_modes.append("subway_historical")

        unobs_ratio = round(unobs_live_min / transit_min, 4) if transit_min > 0 else 0.0
        risk_level = (
            "high" if (bus_unobserved_live or unobs_ratio >= 0.30) else
            "medium" if (unobs_live_modes or unobs_hist_modes) else
            "low"
        )
        applicability[cid] = {
            "citydata_station": s_app,
            "citydata_walk": p_app,
            "bus_vehicle_live": bus_live_st,
            "subway_historical": sub_hist_app,
            "bus_stop_historical_demand": bus_hist_app,
        }
        unobserved_risks[cid] = {
            "unobserved_live_modes": unobs_live_modes,
            "unobserved_historical_modes": unobs_hist_modes,
            "unobserved_transit_minutes": round(unobs_live_min, 2),
            "total_transit_minutes": round(transit_min, 2),
            "unobserved_transit_ratio": unobs_ratio,
            "risk_level": risk_level,
        }

    # Reference-only context (TOPIS road & ORGN_CT non-250m-grid dong demand).
    references = {}
    for cid in feasible_ids:
        orgn_row = (orgn_ct_context or {}).get(cid) if "orgn_ct" in active else None
        orgn_state = "missing"
        if isinstance(orgn_row, Mapping):
            orgn_state = (
                "overflow_masked_partial_reference_only"
                if orgn_row.get("has_total_overflow_masking")
                else "dong_origin_reference_only_not_250m_grid"
            )
        references[cid] = {
            "event_state": event_states.get(cid, "unknown"),
            "topis_road": "reference_only" if ("topis_road" in active and (road_context or {}).get(cid)) else "missing",
            "orgn_ct_dong_origin": orgn_state,
        }

    def _passes_proposal_guards(
        winner_id: str,
        sig_compared: list[str],
        layer_kind: str,
    ) -> tuple[bool, str | None]:
        if sig_compared and len(feasible_ids) >= 2 and fastest_id not in sig_compared:
            return False, "fastest_route_not_in_compared_subset"
        if layer_kind in ("live", "historical") and sig_compared:
            win_risk = unobserved_risks.get(winner_id)
            if win_risk:
                mode_key = "unobserved_live_modes" if layer_kind == "live" else "unobserved_historical_modes"
                bus_tag = "bus_live" if layer_kind == "live" else "bus_onboard"
                if bus_tag in win_risk[mode_key]:
                    for other in sig_compared:
                        if other != winner_id and other in unobserved_risks and bus_tag not in unobserved_risks[other][mode_key]:
                            return False, "unobserved_mode_risk_reversal_blocked"
                for other in sig_compared:
                    if other != winner_id and other in unobserved_risks:
                        if win_risk["unobserved_transit_ratio"] > unobserved_risks[other]["unobserved_transit_ratio"] + 0.15:
                            return False, "unobserved_mode_risk_reversal_blocked"
        return True, None

    # Stage 2: Hierarchical non-mixing selection (Layer 1 -> Layer 2 -> Layer 3).
    tiers: list[tuple[str, str, str, list[tuple[str, Mapping[str, Any]]]]] = [
        ("tier1_live_primary", "high", "live", [
            ("citydata_observed_segments", city_sig),
            ("bus_vehicle_live", bus_eval["live_vehicle"]),
        ]),
        ("tier2_historical_onboard", "conditional_medium", "historical", [
            ("subway_multi_leg_exposure", subway_exposure),
            *([] if subway_exposure.get("candidate_id") else [("subway_first_boarding_window", subway_bounds)]),
        ]),
        ("tier3_supplementary_proxy", "conditional_low", "proxy", [
            ("sdot_sensor_point_proxy", sdot_proxy),
            ("bus_stop_historical_demand", bus_eval["historical_stop_demand"]),
        ]),
    ]

    selection_status = "withheld"
    selected_id: str | None = None
    selected_tier: str | None = None
    confidence: str | None = None
    selection_basis: list[str] = []
    pareto_alternatives: list[dict[str, Any]] = []
    reason: str | None = (
        city_sig["reason"] if city_sig["status"] == "unobserved"
        and city_sig["reason"] != "citydata_unavailable" else "no_verified_comparable_signal"
    )
    secondary_notes: list[str] = []
    crowd_recommendation_mode = "insufficient_observation"
    winning_signals: list[tuple[str, Mapping[str, Any]]] = []

    if city_conflict is not None:
        selection_status = "tradeoff_alternatives"
        selected_tier = "tier1_live_primary"
        confidence = "high"
        selection_basis = ["citydata_observed_segments"]
        reason = city_conflict.get("reason") or "citydata_station_vs_walk_conflict"
        crowd_recommendation_mode = "tradeoff_alternatives"
        axes_cands = city_conflict.get("conflict_axes") or {}
        for axis_key, cid in axes_cands.items():
            if isinstance(cid, str) and cid in feasible_ids:
                pareto_alternatives.append({
                    "signal": f"citydata_{axis_key.lower()}",
                    "scope": "station_surroundings" if axis_key == "S" else "provided_walk",
                    "candidate_id": cid,
                    "extra_minutes": costs[cid]["extra_minutes"],
                    "transfers": costs[cid]["transfers"],
                })
        winning_signals = [("citydata_observed_segments", city_sig)]
    else:
        blocked_reason: str | None = None
        for tier_name, tier_conf, layer_kind, signals in tiers:
            checkpoint()
            # Layer 3A (Live Parity Fastest Fallback) supersedes Tier 3 indirect proxy
            # when CityData live stations/walks confirmed parity including fastest_id.
            if (tier_name == "tier3_supplementary_proxy"
                    and city_parity_sig is not None
                    and fastest_id in city_parity_sig["compared_ids"]):
                selection_status = "selected"
                selected_id = fastest_id
                selected_tier = "tier1_live_parity"
                confidence = "high"
                selection_basis = [
                    f"citydata_live_parity_{ax.lower()}" for ax in city_parity_sig["basis"]
                ] or ["citydata_live_parity"]
                reason = "live_parity_fastest_fallback"
                crowd_recommendation_mode = "live_parity_fastest_fallback"
                winning_signals = [("citydata_observed_segments", city_sig)]
                break

            decisive = [
                (sig_name, sig) for sig_name, sig in signals
                if isinstance(sig.get("candidate_id"), str) and sig["candidate_id"] in feasible_ids
            ]
            if not decisive:
                continue
            chosen_ids = {sig["candidate_id"] for _, sig in decisive}
            if len(chosen_ids) == 1:
                candidate_win = next(iter(chosen_ids))
                # Each decisive signal must independently support the proposal.
                ok, guard_reason = True, None
                for _, signal in decisive:
                    signal_ids = [cid for cid in signal.get("compared_ids") or [] if cid in feasible_ids]
                    ok, guard_reason = _passes_proposal_guards(candidate_win, signal_ids, layer_kind)
                    if not ok:
                        break
                if not ok:
                    blocked_reason = guard_reason
                    secondary_notes.append(f"{tier_name}:{guard_reason}")
                    continue
                selected_tier = tier_name
                confidence = tier_conf
                selected_id = candidate_win
                selection_status = "selected"
                selection_basis = [sig_name for sig_name, _ in decisive]
                reason = None
                winning_signals = list(decisive)
                if tier_name == "tier1_live_primary":
                    crowd_recommendation_mode = "live_observed_advantage"
                elif tier_name == "tier2_historical_onboard":
                    crowd_recommendation_mode = "historical_subway_conditional"
                else:
                    crowd_recommendation_mode = "indirect_proxy_guidance"
                break
            else:
                selected_tier = tier_name
                confidence = tier_conf
                selection_status = "tradeoff_alternatives"
                selected_id = None
                selection_basis = [sig_name for sig_name, _ in decisive]
                reason = "same_tier_multimodal_tradeoff"
                crowd_recommendation_mode = "tradeoff_alternatives"
                winning_signals = list(decisive)
                for sig_name, sig in decisive:
                    cid = sig["candidate_id"]
                    pareto_alternatives.append({
                        "signal": sig_name,
                        "scope": sig.get("scope"),
                        "candidate_id": cid,
                        "extra_minutes": costs[cid]["extra_minutes"],
                        "transfers": costs[cid]["transfers"],
                        "values": sig.get("values"),
                    })
                break

        if (selection_status == "withheld"
                and city_parity_sig is not None
                and fastest_id in city_parity_sig["compared_ids"]
                and blocked_reason is None):
            selection_status = "selected"
            selected_id = fastest_id
            selected_tier = "tier1_live_parity"
            confidence = "high"
            selection_basis = [
                f"citydata_live_parity_{ax.lower()}" for ax in city_parity_sig["basis"]
            ] or ["citydata_live_parity"]
            reason = "live_parity_fastest_fallback"
            crowd_recommendation_mode = "live_parity_fastest_fallback"
            winning_signals = [("citydata_observed_segments", city_sig)]
        elif selection_status == "withheld" and blocked_reason:
            reason = blocked_reason

    # Record cross-tier disagreement; do NOT blindly ignore severe transit burden on Tier 1 winner.
    comparison_signals = list(winning_signals)

    if selected_tier in ("tier1_live_primary", "tier1_live_parity") and selected_id is not None:
        sub_sig = subway_exposure if subway_exposure.get("candidate_id") else subway_bounds
        sub_cid = sub_sig.get("candidate_id")
        if sub_cid and sub_cid != selected_id:
            secondary_notes.append(f"historical_subway_prefers_{sub_cid}_over_live_{selected_id}")
            win_prof = (subway_exposure.get("profiles") or {}).get(selected_id)
            alt_prof = (subway_exposure.get("profiles") or {}).get(sub_cid)
            win_range = (subway_bounds.get("ranges") or {}).get(selected_id)
            alt_range = (subway_bounds.get("ranges") or {}).get(sub_cid)
            severe_conflict = False
            if win_prof and alt_prof:
                severe_conflict = (
                    (win_prof.get("comfort_tier_rank", 0) >= 4 or win_prof.get("peak_station_pct", 0) > 150.0)
                    and alt_prof.get("comfort_tier_rank", 4) <= 2
                )
            elif win_range and alt_range:
                severe_conflict = win_range.get("max", 0) > 150.0 and alt_range.get("max", 200) <= 130.0
            historical_ids = [cid for cid in sub_sig.get("compared_ids") or [] if cid in feasible_ids]
            historical_valid, _ = _passes_proposal_guards(sub_cid, historical_ids, "historical")
            direct_conflict = (
                selected_tier == "tier1_live_primary" and selected_id in historical_ids
                and len(historical_ids) >= 2 and historical_valid
                and any(sub_cid in (signal.get("compared_ids") or []) for _, signal in winning_signals)
            )
            if severe_conflict or direct_conflict:
                selection_status = "tradeoff_alternatives"
                crowd_recommendation_mode = "tradeoff_alternatives"
                reason = (
                    "cross_tier_major_transit_burden_conflict" if severe_conflict
                    else "cross_tier_evidence_conflict"
                )
                live_sig_name = selection_basis[0] if selection_basis else "tier1_live_primary"
                sub_sig_name = "subway_multi_leg_exposure" if subway_exposure.get("candidate_id") else "subway_first_boarding_window"
                pareto_alternatives = [
                    {
                        "signal": live_sig_name,
                        "scope": winning_signals[0][1].get("scope") if winning_signals else "live",
                        "candidate_id": selected_id,
                        "extra_minutes": costs[selected_id]["extra_minutes"],
                        "transfers": costs[selected_id]["transfers"],
                    },
                    {
                        "signal": sub_sig_name,
                        "scope": sub_sig.get("scope"),
                        "candidate_id": sub_cid,
                        "extra_minutes": costs[sub_cid]["extra_minutes"],
                        "transfers": costs[sub_cid]["transfers"],
                        "values": sub_sig.get("values") or sub_sig.get("ranges"),
                    },
                ]
                selection_basis = [live_sig_name, sub_sig_name]
                comparison_signals.append((sub_sig_name, sub_sig))
                selected_id = None

    # Compute exact cohort coverage vs signal-compared subset for fairness transparency.
    compared_union: set[str] = set()
    uncompared_reasons: dict[str, str] = {}
    for _sig_name, sig in comparison_signals:
        if sig.get("compared_ids"):
            compared_union.update(sig["compared_ids"])
        elif sig.get("scope") == "observed_segments":
            compared_union.update(
                (citydata_decision or {}).get("eligible_ids") or feasible_ids
            )
        for cid, exc_reason in (sig.get("excluded") or {}).items():
            if cid in feasible_ids and cid not in uncompared_reasons:
                uncompared_reasons[cid] = str(exc_reason)
    compared_ids = sorted(cid for cid in compared_union if cid in feasible_ids)
    comparison_scopes = {
        name: sorted(
            cid for cid in (
                sig.get("compared_ids") or
                ((citydata_decision or {}).get("eligible_ids") or feasible_ids)
                if sig.get("scope") == "observed_segments" else sig.get("compared_ids") or []
            ) if cid in feasible_ids
        )
        for name, sig in comparison_signals
    }
    uncompared_eligible_ids = [cid for cid in feasible_ids if cid not in compared_union]
    for cid in uncompared_eligible_ids:
        if cid not in uncompared_reasons:
            uncompared_reasons[cid] = (
                "unobserved_mode_excluded" if unobserved_risks[cid]["unobserved_live_modes"]
                else "insufficient_comparable_evidence"
            )
    cohort_coverage_ratio = round(len(compared_ids) / len(feasible_ids), 4) if feasible_ids and compared_ids else 0.0
    comparison_coverage = (
        "none" if not compared_ids else
        "full_eligible_cohort" if not uncompared_eligible_ids else "subset_of_eligible_cohort"
    )

    # Explicit 3-level return contract + 4-state Alternative D mode.
    if selection_status == "selected" and selected_id is not None:
        if selected_tier == "tier3_supplementary_proxy":
            recommendation_level = "indirect_proxy_guidance"
        elif selected_tier == "tier1_live_parity":
            recommendation_level = "live_parity_fastest_fallback"
        else:
            recommendation_level = "mode_conditional_recommendation"
    elif selection_status == "tradeoff_alternatives":
        recommendation_level = "tradeoff_alternatives"
    else:
        recommendation_level = "withheld"

    badge = _build_decision_badge(
        crowd_recommendation_mode=crowd_recommendation_mode,
        feasible_count=len(feasible_ids),
        compared_count=len(compared_ids),
        selected_id=selected_id,
        costs=costs,
        parity_levels=(city_parity_sig or {}).get("parity_levels") or [],
        reason=reason,
    )

    recommendation_contract = {
        "whole_route_recommendation": None,
        "mode_conditional_recommendation": (
            {
                "candidate_id": selected_id,
                "tier": selected_tier,
                "basis": selection_basis,
                "compared_ids": compared_ids,
                "eligible_cohort_ids": feasible_ids,
                "uncompared_eligible_ids": uncompared_eligible_ids,
                "uncompared_reasons": uncompared_reasons,
                "comparison_coverage": comparison_coverage,
                "covers_full_cohort": comparison_coverage == "full_eligible_cohort",
            }
            if recommendation_level in ("mode_conditional_recommendation", "live_parity_fastest_fallback") else None
        ),
        "indirect_proxy_guidance": (
            {
                "candidate_id": selected_id,
                "tier": selected_tier,
                "basis": selection_basis,
                "is_indirect_proxy": True,
                "not_live_crowding": True,
                "compared_ids": compared_ids,
                "eligible_cohort_ids": feasible_ids,
                "uncompared_eligible_ids": uncompared_eligible_ids,
                "uncompared_reasons": uncompared_reasons,
                "comparison_coverage": comparison_coverage,
            }
            if recommendation_level == "indirect_proxy_guidance" else None
        ),
    }

    limitations = [
        "서로 다른 측정 단위를 가중합하지 않고 적용 가능한 수단별 검증 신호로 단계별 비교했습니다.",
        "전체 경로 실시간 혼잡 보장이 아니며 기존 운영 추천 기준과 Auto-Healing은 유지됩니다.",
    ]
    if comparison_coverage == "subset_of_eligible_cohort":
        limitations.append(
            f"우회 적격 후보 {len(feasible_ids)}개 중 {len(compared_ids)}개만 해당 수단 근거로 비교됐으며, 미비교 후보({', '.join(uncompared_eligible_ids)})를 포함한 전체 경로 우위가 아닙니다."
        )
    if crowd_recommendation_mode == "historical_subway_conditional":
        limitations.append("공식 과거 지하철 통계 기준 조건부 제안이며 실시간 열차 혼잡도가 아닙니다.")
    if crowd_recommendation_mode == "live_parity_fastest_fallback":
        limitations.append("관측된 역 주변 실시간 혼잡 수준이 비교 후보 간 비슷해 가장 빠른 경로를 안내합니다.")
    if selected_tier == "tier3_supplementary_proxy":
        limitations.append(
            "지점 센서(S-DoT 200m 근접 검색, 관측 반경 아님) 또는 과거 정류장 승하차(OA-12913) 기반 간접 참고 안내이며 실시간 보행·차내 밀도와 다릅니다."
        )
    if subway_exposure.get("cross_operator") and "subway_multi_leg_exposure" in selection_basis:
        limitations.append(str(subway_exposure.get("cross_operator_caveat", "")))

    return {
        "selection_status": selection_status,
        "crowd_recommendation_mode": crowd_recommendation_mode,
        "recommendation_level": recommendation_level,
        "recommendation_contract": recommendation_contract,
        "selected_candidate_id": selected_id,
        "fastest_candidate_id": fastest_id,
        "selection_tier": selected_tier,
        "confidence": confidence,
        "selection_basis": selection_basis,
        "badge": badge,
        "pareto_alternatives": pareto_alternatives,
        "reason": reason,
        "secondary_notes": secondary_notes,
        "feasible_cohort": feasible_ids,
        "compared_ids": compared_ids,
        "comparison_scopes": comparison_scopes,
        "uncompared_eligible_ids": uncompared_eligible_ids,
        "uncompared_reasons": uncompared_reasons,
        "cohort_coverage_ratio": cohort_coverage_ratio,
        "comparison_coverage": comparison_coverage,
        "excluded_closures": excluded_closures,
        "costs": costs,
        "applicability": applicability,
        "unobserved_risks": unobserved_risks,
        "signals": {
            "citydata_observed_segments": city_sig,
            "bus_vehicle_live": bus_eval["live_vehicle"],
            "subway_multi_leg_exposure": subway_exposure,
            "subway_first_boarding_window": subway_bounds,
            "sdot_sensor_point_proxy": sdot_proxy,
            "bus_stop_historical_demand": bus_eval["historical_stop_demand"],
        },
        "references": references,
        "whole_route_crowding_claim": False,
        "operational_recommendation_unchanged": True,
        "limitations": limitations,
    }


def run_source_ablation(
    candidates: list[Mapping[str, Any]],
    **kwargs: Any,
) -> dict[str, Any]:
    """Leave-one-source-out ablation to measure each source's true selection impact."""
    all_sources = {
        "citydata", "bus_live", "subway_q3", "subway_line9", "cross_operator",
        "subway_bounds", "sdot", "bus_csv", "utic_closure", "topis_road", "orgn_ct",
    }
    full = select_less_crowded_candidate(candidates, enabled_sources=all_sources, **kwargs)
    ablations = {}
    for dropped in sorted(all_sources):
        res = select_less_crowded_candidate(
            candidates, enabled_sources=all_sources - {dropped}, **kwargs
        )
        changed = (
            res["selection_status"] != full["selection_status"]
            or res["selected_candidate_id"] != full["selected_candidate_id"]
            or res["selection_tier"] != full["selection_tier"]
            or res["selection_basis"] != full["selection_basis"]
        )
        ablations[f"without_{dropped}"] = {
            "changed": changed,
            "selection_status": res["selection_status"],
            "selected_candidate_id": res["selected_candidate_id"],
            "selection_tier": res["selection_tier"],
            "selection_basis": res["selection_basis"],
            "reason": res["reason"],
        }
    return {
        "full": {
            "selection_status": full["selection_status"],
            "selected_candidate_id": full["selected_candidate_id"],
            "selection_tier": full["selection_tier"],
            "selection_basis": full["selection_basis"],
            "pareto_alternatives": full["pareto_alternatives"],
        },
        "ablations": ablations,
    }
