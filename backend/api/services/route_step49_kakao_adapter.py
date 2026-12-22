"""STEP 49 — Kakao-to-STEP47 candidate binding & non-identifying diagnostics.

Bridges real normalized Kakao `/v2/routing/publictraffic` candidates into the
multi-source selection engine using existing official station & BIS masters:
- Never mutates raw provider fields or invents missing access walks, waiting
  times, or per-stop timestamps.
- Extracts walk `path` polylines for S-DoT proximity checks.
- Links subway legs to official station master (`seoul_metro_station_positions`),
  verified direction (1~8 Q3 / 9호선 2026), and Line 9 local/express type
  (including `vehicle_type` from Kakao `vehicles[0].type`).
- Links bus legs via `identify_bus_leg` (and geometry-verified unique gapped
  subsequence fallback) to BIS `route_id`, `board_stop_id`, and `board_ars_id`.
- Reports explicit identification uncertainty and non-identifying request
  diagnostics without storing raw polylines or provider bodies.
"""

from __future__ import annotations

import os
from collections import Counter
from collections.abc import Mapping
from functools import lru_cache
from math import isfinite
from pathlib import Path
from typing import Any

from api.providers.bus_crowding import MATCH_DISTANCE_M, route_number, stop_name
from api.services.bus_route_identity import (
    _position_on_path,
    diagnose_unmatched_stop_sequence,
    identify_bus_leg,
)
from api.services.bus_route_link_map import BusRouteLinkCatalog, load_bus_route_catalog
from api.services.metro_station_access import load_stations, match_station
from api.services.route_road_mapping import _point
from api.services.route_step46_open_data import (
    evaluate_line9_leg,
    is_line9_label,
)
from api.services.seoul_areas import point_distance_m
from api.services.route_decision_budget import checkpoint
from api.services.subway_onboard_reference import evaluate_leg as evaluate_q3_leg

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_ROAD_SOURCE_DIR = REPO_ROOT / "output" / "road_source"


@lru_cache(maxsize=2)
def _cached_bis_catalog(folder_str: str) -> BusRouteLinkCatalog | None:
    folder = Path(folder_str)
    if not (folder / "bus_routes.csv").is_file() or not (folder / "bus_stops.csv").is_file():
        return None
    try:
        return load_bus_route_catalog(folder)
    except (OSError, ValueError, KeyError):
        return None


def resolve_bis_catalog(road_source_dir: str | Path | None = None) -> BusRouteLinkCatalog | None:
    if road_source_dir is not None:
        return _cached_bis_catalog(str(Path(road_source_dir)))
    env = os.environ.get("ROUTE_ROAD_SOURCE_DIR")
    target = Path(env) if env else DEFAULT_ROAD_SOURCE_DIR
    return _cached_bis_catalog(str(target))


def _valid_path(raw: Any) -> list[tuple[float, float]]:
    if not isinstance(raw, list) or len(raw) < 2:
        return []
    pts = [_point(item) for item in raw]
    if any(p is None for p in pts):
        return []
    return pts  # type: ignore[return-value]


def _identify_bus_leg_with_gapped_path_fallback(
    leg: Mapping[str, Any],
    catalog: BusRouteLinkCatalog,
) -> dict[str, Any]:
    """Reuse strict BIS match first; if Kakao omits intermediate stops, allow a
    unique gapped ordered subsequence ONLY when geometry verifies endpoints and
    monotonic stop progress along the provider path.
    """
    strict = identify_bus_leg(leg, catalog)
    if strict["status"] == "identified":
        board_id = strict["board_stop_id"]
        return {
            **strict,
            "board_ars_id": catalog.stop_ars_ids.get(board_id),
            "alight_ars_id": catalog.stop_ars_ids.get(strict["alight_stop_id"]),
        }

    # Only consider gapped fallback when strict failed specifically on stop sequence.
    if strict["reason"] != "stop_sequence_unmatched":
        diag = diagnose_unmatched_stop_sequence(leg, catalog)
        return {**strict, "board_ars_id": None, "diagnostic": diag}

    line = route_number(leg.get("line"))
    raw_stops = leg.get("stops")
    path = _valid_path(leg.get("path"))
    if not line or not isinstance(raw_stops, list) or len(raw_stops) < 2 or not path:
        return {**strict, "board_ars_id": None, "diagnostic": diagnose_unmatched_stop_sequence(leg, catalog)}
    names = [stop_name(s.get("name")) if isinstance(s, Mapping) else "" for s in raw_stops]
    if not all(names) or len(set(names)) != len(names):
        return {**strict, "board_ars_id": None, "diagnostic": diagnose_unmatched_stop_sequence(leg, catalog)}

    routes = [rid for rid, rname in catalog.names.items() if route_number(rname) == line]
    candidates: list[tuple[str, list[tuple[int, str, int]]]] = []
    for route_id in routes:
        ordered = catalog.stops.get(route_id, [])
        official = [stop_name(catalog.stop_names.get(item[1])) for item in ordered]
        for start_idx, val in enumerate(official):
            if val != names[0]:
                continue
            cursor = start_idx
            picked = [ordered[start_idx]]
            for target in names[1:]:
                nxt = next((i for i in range(cursor + 1, len(official)) if official[i] == target), -1)
                if nxt < 0:
                    break
                cursor = nxt
                picked.append(ordered[nxt])
            if len(picked) == len(names) and picked[0][0] < picked[-1][0] and picked[0][2] <= picked[-1][2]:
                ids = [item[1] for item in picked]
                positions = [catalog.stop_locations.get(sid) for sid in ids]
                if any(p is None for p in positions):
                    continue
                if (point_distance_m(*positions[0], *path[0]) > MATCH_DISTANCE_M
                        or point_distance_m(*positions[-1], *path[-1]) > MATCH_DISTANCE_M):
                    continue
                progress = [_position_on_path(p, path) for p in positions]
                if any(dist > MATCH_DISTANCE_M for dist, _ in progress):
                    continue
                if any(nxt_p <= prev_p + 1 for (_, prev_p), (_, nxt_p) in zip(progress, progress[1:])):
                    continue
                candidates.append((route_id, picked))

    if len(candidates) != 1:
        reason = "ambiguous_gapped_bis_match" if len(candidates) > 1 else strict["reason"]
        return {
            "status": "unobserved",
            "reason": reason,
            "route_id": None,
            "stop_ids": [],
            "board_stop_id": None,
            "board_ars_id": None,
            "diagnostic": diagnose_unmatched_stop_sequence(leg, catalog),
        }

    route_id, picked = candidates[0]
    ids = [item[1] for item in picked]
    return {
        "status": "identified",
        "reason": None,
        "route_id": route_id,
        "stop_ids": ids,
        "board_stop_id": ids[0],
        "alight_stop_id": ids[-1],
        "board_ars_id": catalog.stop_ars_ids.get(ids[0]),
        "alight_ars_id": catalog.stop_ars_ids.get(ids[-1]),
        "basis": "unique_bis_gapped_subsequence_and_provider_path",
    }


def _enrich_subway_leg(
    leg: Mapping[str, Any],
    leg_index: int,
    *,
    step45_dir: str | Path | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Bind subway leg to official station master, direction, and Line 9 train type."""
    enriched = dict(leg)
    stops = leg.get("stops")
    path = _valid_path(leg.get("path"))
    stations = load_stations()

    # Bind official station_id for board & alight when coordinates exist on stop or leg path.
    station_matches: dict[str, Any] = {}
    if isinstance(stops, list) and len(stops) >= 2:
        for role, stop_idx, path_pt in (
            ("board", 0, path[0] if path else None),
            ("alight", -1, path[-1] if path else None),
        ):
            raw_stop = stops[stop_idx]
            if not isinstance(raw_stop, Mapping):
                continue
            probe = dict(raw_stop)
            if (probe.get("lat") is None or probe.get("lng") is None) and path_pt is not None:
                probe["lat"], probe["lng"] = path_pt[0], path_pt[1]
            station_matches[role] = match_station(probe, leg.get("line"), stations)
    if station_matches:
        verified_stops = [dict(stop) if isinstance(stop, Mapping) else stop for stop in stops]
        for role, stop_idx in (("board", 0), ("alight", -1)):
            matched = station_matches.get(role, {})
            if matched.get("status") == "matched" and isinstance(verified_stops[stop_idx], dict):
                verified_stops[stop_idx]["station_id"] = matched["station_id"]
                verified_stops[stop_idx]["station_id_verified"] = True
        enriched["stops"] = verified_stops

    # Map Kakao `vehicle_type` ("급행"/"일반") into `train_type` for Line 9 without overwriting explicit field.
    is_l9 = is_line9_label(leg.get("line"))
    if is_l9 and enriched.get("train_type") is None and isinstance(leg.get("vehicle_type"), str):
        vtype = leg["vehicle_type"].strip()
        if vtype in ("급행", "일반"):
            enriched["train_type"] = vtype

    # Evaluate direction / train_type / official table match (day-agnostic probe).
    probe_result = (
        evaluate_line9_leg(enriched, leg_index, data_dir=step45_dir)
        if is_l9 else evaluate_q3_leg(enriched, leg_index)
    )
    verified_dir = probe_result.get("direction") if probe_result.get("status") == "partial" else None
    if verified_dir and not enriched.get("onboard_direction"):
        enriched["onboard_direction"] = verified_dir
    if is_l9 and probe_result.get("train_type") and not enriched.get("train_type"):
        enriched["train_type"] = probe_result["train_type"]

    binding_meta = {
        "leg_index": leg_index,
        "line": probe_result.get("line", leg.get("line")),
        "is_line9": is_l9,
        "status": "linked" if probe_result.get("status") == "partial" else "unlinked",
        "direction": verified_dir,
        "direction_basis": probe_result.get("direction_basis"),
        "train_type": probe_result.get("train_type"),
        "train_type_basis": probe_result.get("train_type_basis"),
        "board_station": probe_result.get("board_station"),
        "alight_station": probe_result.get("alight_station"),
        "station_master": {
            role: {
                "status": m.get("status"),
                "station_id": m.get("station_id"),
                "reason": m.get("reason"),
            }
            for role, m in station_matches.items()
        },
        "uncertainty_reason": None if probe_result.get("status") == "partial" else probe_result.get("reason"),
    }
    return enriched, binding_meta


def enrich_candidate_for_selection(
    candidate: Mapping[str, Any],
    *,
    bis_catalog: BusRouteLinkCatalog | None = None,
    step45_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Return a non-mutating enriched copy of a real/normalized candidate plus binding audit."""
    raw_legs = candidate.get("legs") or []
    enriched_legs: list[dict[str, Any]] = []
    modes: set[str] = set(candidate.get("modes") or [])
    walk_points: list[tuple[float, float]] = []
    subway_bindings: list[dict[str, Any]] = []
    bus_bindings: list[dict[str, Any]] = []

    for idx, leg in enumerate(raw_legs):
        checkpoint()
        if not isinstance(leg, Mapping):
            continue
        mode = leg.get("mode")
        if isinstance(mode, str):
            modes.add(mode)
        if mode == "walk":
            pts = _valid_path(leg.get("path"))
            walk_points.extend(pts)
            enriched_legs.append(dict(leg))
        elif mode == "subway":
            sub_leg, sub_meta = _enrich_subway_leg(leg, idx, step45_dir=step45_dir)
            enriched_legs.append(sub_leg)
            subway_bindings.append(sub_meta)
        elif mode == "bus":
            bus_leg = dict(leg)
            if bus_leg.get("board_stop_id") and bus_leg.get("board_ars_id"):
                bus_meta = {
                    "leg_index": idx,
                    "status": "identified",
                    "route_id": bus_leg.get("route_id"),
                    "board_stop_id": bus_leg["board_stop_id"],
                    "board_ars_id": bus_leg["board_ars_id"],
                    "basis": "caller_supplied_ids",
                    "uncertainty_reason": None,
                }
            elif bis_catalog is not None:
                ident = _identify_bus_leg_with_gapped_path_fallback(leg, bis_catalog)
                if ident["status"] == "identified":
                    bus_leg["bis_route_id"] = ident["route_id"]
                    bus_leg["board_stop_id"] = ident["board_stop_id"]
                    bus_leg["alight_stop_id"] = ident["alight_stop_id"]
                    if ident.get("board_ars_id"):
                        bus_leg["board_ars_id"] = ident["board_ars_id"]
                bus_meta = {
                    "leg_index": idx,
                    "status": ident["status"],
                    "route_id": ident.get("route_id"),
                    "board_stop_id": ident.get("board_stop_id"),
                    "board_ars_id": ident.get("board_ars_id"),
                    "basis": ident.get("basis"),
                    "uncertainty_reason": ident.get("reason"),
                    **({"diagnostic": ident["diagnostic"]} if ident.get("diagnostic") else {}),
                }
            else:
                bus_meta = {
                    "leg_index": idx,
                    "status": "unobserved",
                    "route_id": None,
                    "board_stop_id": None,
                    "board_ars_id": None,
                    "basis": None,
                    "uncertainty_reason": "bis_catalog_unavailable",
                }
            enriched_legs.append(bus_leg)
            bus_bindings.append(bus_meta)
        else:
            enriched_legs.append(dict(leg))

    first_walk_present = bool(enriched_legs and enriched_legs[0].get("mode") == "walk")
    last_walk_present = bool(enriched_legs and enriched_legs[-1].get("mode") == "walk")
    all_leg_durations = bool(enriched_legs) and all(
        isinstance(leg.get("duration_min"), (int, float))
        and not isinstance(leg.get("duration_min"), bool)
        and isfinite(leg["duration_min"])
        and leg["duration_min"] >= 0
        for leg in enriched_legs
    )
    # Kakao omits waiting/transfer durations and often first/last access walks;
    # never fabricate them as exact boarding clocks.
    timing_uncertainties: list[str] = ["waiting_and_transfer_time_unprovided"]
    if not first_walk_present:
        timing_uncertainties.append("first_access_walk_missing")
    if not last_walk_present:
        timing_uncertainties.append("last_access_walk_missing")
    if not all_leg_durations:
        timing_uncertainties.append("leg_duration_missing")

    # Preserve existing explicit walk_points if caller provided them; else expose Kakao walk path.
    existing_wp = candidate.get("walk_points")
    final_walk_points = existing_wp if existing_wp else ([[lat, lng] for lat, lng in walk_points] if walk_points else None)

    return {
        **candidate,
        "modes": sorted(modes),
        "legs": enriched_legs,
        **({"walk_points": final_walk_points} if final_walk_points is not None else {}),
        "_step49_binding": {
            "provider_field_audit": {
                "first_access_walk_present": first_walk_present,
                "last_access_walk_present": last_walk_present,
                "all_leg_durations_present": all_leg_durations,
                "walk_path_point_count": len(walk_points),
                "waiting_time_verified": False,
                "per_stop_timestamps_present": False,
                "timing_uncertainties": timing_uncertainties,
            },
            "subway_legs": subway_bindings,
            "bus_legs": bus_bindings,
        },
    }


def enrich_candidates_for_selection(
    candidates: list[Mapping[str, Any]],
    *,
    bis_catalog: BusRouteLinkCatalog | None = None,
    road_source_dir: str | Path | None = None,
    step45_dir: str | Path | None = None,
) -> list[dict[str, Any]]:
    checkpoint()
    needs_bis = bis_catalog is None and any(
        isinstance(leg, Mapping) and leg.get("mode") == "bus"
        and not (leg.get("board_stop_id") and leg.get("board_ars_id"))
        for c in candidates if isinstance(c, Mapping)
        for leg in (c.get("legs") or [])
    )
    catalog = bis_catalog if bis_catalog is not None else (resolve_bis_catalog(road_source_dir) if needs_bis else None)
    enriched = []
    for candidate in candidates:
        checkpoint()
        if isinstance(candidate, Mapping) and isinstance(candidate.get("candidate_id"), str):
            enriched.append(enrich_candidate_for_selection(
                candidate, bis_catalog=catalog, step45_dir=step45_dir))
    return enriched


def build_request_diagnostics(
    enriched_candidates: list[Mapping[str, Any]],
    selection: Mapping[str, Any],
) -> dict[str, Any]:
    """Build non-identifying per-request linkage & selection diagnostics (zero raw paths)."""
    subway_total = subway_linked = line9_total = line9_typed = 0
    bus_total = bus_bis_linked = bus_ars_linked = 0
    walk_with_path = 0
    subway_reasons: Counter[str] = Counter()
    bus_reasons: Counter[str] = Counter()

    for c in enriched_candidates:
        binding = c.get("_step49_binding") or {}
        audit = binding.get("provider_field_audit") or {}
        if audit.get("walk_path_point_count", 0) > 0 or c.get("walk_points"):
            walk_with_path += 1
        for sl in binding.get("subway_legs") or []:
            subway_total += 1
            if sl.get("status") == "linked":
                subway_linked += 1
            elif sl.get("uncertainty_reason"):
                subway_reasons[str(sl["uncertainty_reason"])] += 1
            if sl.get("is_line9"):
                line9_total += 1
                if sl.get("train_type"):
                    line9_typed += 1
        for bl in binding.get("bus_legs") or []:
            bus_total += 1
            if bl.get("status") == "identified":
                bus_bis_linked += 1
                if bl.get("board_ars_id"):
                    bus_ars_linked += 1
            elif bl.get("uncertainty_reason"):
                bus_reasons[str(bl["uncertainty_reason"])] += 1

    signals = selection.get("signals") or {}
    eligible_count = len(selection.get("feasible_cohort") or [])
    per_signal_counts = {
        name: {
            "compared_count": len(sig.get("compared_ids") or []),
            "eligible_count": eligible_count,
            "candidate_id": sig.get("candidate_id"),
            "reason": sig.get("reason"),
            "excluded_reasons": dict(Counter((sig.get("excluded") or {}).values())),
        }
        for name, sig in signals.items()
        if isinstance(sig, Mapping)
    }

    return {
        "total_candidates": len(enriched_candidates),
        "eligible_cohort_count": eligible_count,
        "excluded_closure_count": len(selection.get("excluded_closures") or {}),
        "linkage": {
            "walk_path_candidates": walk_with_path,
            "subway_legs_total": subway_total,
            "subway_legs_linked": subway_linked,
            "subway_link_rate": round(subway_linked / subway_total, 4) if subway_total else None,
            "line9_legs_total": line9_total,
            "line9_train_type_verified": line9_typed,
            "bus_legs_total": bus_total,
            "bus_bis_identified": bus_bis_linked,
            "bus_ars_linked": bus_ars_linked,
            "bus_bis_link_rate": round(bus_bis_linked / bus_total, 4) if bus_total else None,
            "subway_unlinked_reasons": dict(subway_reasons),
            "bus_unlinked_reasons": dict(bus_reasons),
        },
        "selection_summary": {
            "selection_status": selection.get("selection_status"),
            "recommendation_level": selection.get("recommendation_level"),
            "selected_candidate_id": selection.get("selected_candidate_id"),
            "selection_tier": selection.get("selection_tier"),
            "selection_basis": selection.get("selection_basis"),
            "comparison_coverage": selection.get("comparison_coverage"),
            "uncompared_eligible_ids": selection.get("uncompared_eligible_ids"),
            "reason": selection.get("reason"),
        },
        "per_signal": per_signal_counts,
    }
