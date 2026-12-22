"""Offline historical station demand and verified disruption experiments."""
import csv
from collections import defaultdict
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path
from math import isfinite

from api.services.route_multisource_experiment import compare_candidates


def _project_staged_summary(staged: dict) -> dict:
    return {
        "selection_status": staged["selection_status"],
        "crowd_recommendation_mode": staged.get("crowd_recommendation_mode"),
        "recommendation_level": staged.get("recommendation_level"),
        "recommendation_contract": staged.get("recommendation_contract"),
        "selected_candidate_id": staged["selected_candidate_id"],
        "fastest_candidate_id": staged.get("fastest_candidate_id"),
        "selection_tier": staged["selection_tier"],
        "confidence": staged["confidence"],
        "selection_basis": staged["selection_basis"],
        "badge": staged.get("badge"),
        "feasible_cohort": staged.get("feasible_cohort", []),
        "compared_ids": staged.get("compared_ids", []),
        "comparison_scopes": staged.get("comparison_scopes", {}),
        "uncompared_eligible_ids": staged.get("uncompared_eligible_ids", []),
        "uncompared_reasons": staged.get("uncompared_reasons", {}),
        "cohort_coverage_ratio": staged.get("cohort_coverage_ratio", 0.0),
        "comparison_coverage": staged.get("comparison_coverage", "none"),
        "applicability": staged.get("applicability", {}),
        "unobserved_risks": staged.get("unobserved_risks", {}),
        "excluded_closures": staged.get("excluded_closures", {}),
        "pareto_alternatives": staged["pareto_alternatives"],
        "reason": staged["reason"],
        "secondary_notes": staged.get("secondary_notes", []),
        "limitations": staged.get("limitations", []),
        "whole_route_crowding_claim": False,
    }


def initial_experimental_evidence(candidates, citydata_decision=None, *, departure_at=None, step45_dir=None,
                                  public_data_dir=None, road_source_dir=None, crowd_decision=None):
    """Development-only first-response comparison on the original candidate set."""
    from api.services.route_multisource_experiment import compare_historical_day_ranges
    from api.services.route_step46_open_data import LINE9_SOURCE
    from api.services.route_step47_multisource_selection import (
        build_crowd_decision_view,
        select_less_crowded_candidate,
    )
    from api.services.route_step49_kakao_adapter import (
        build_request_diagnostics,
        enrich_candidates_for_selection,
    )
    from api.services.route_time_demand_experiment import compare_total_duration_bounds

    raw_rows = [c for c in candidates if isinstance(c.get("candidate_id"), str)]
    rows = enrich_candidates_for_selection(
        raw_rows, road_source_dir=road_source_dir, step45_dir=step45_dir
    )
    day_profile = compare_historical_day_ranges(rows, step45_dir=step45_dir)
    window = compare_total_duration_bounds(rows, departure_at=departure_at, step45_dir=step45_dir)
    historical = window if window.get("candidate_id") else day_profile
    durations = [c["duration_min"] for c in rows if isinstance(c.get("duration_min"), (int, float))
                 and c["duration_min"] > 0]
    shortest = min(durations) if durations else None
    cost = {c["candidate_id"]: {"duration_min": c.get("duration_min"),
                                "transfers": c.get("transfers"),
                                "extra_minutes": c["duration_min"] - shortest
                                if shortest is not None and isinstance(c.get("duration_min"), (int, float)) else None}
            for c in rows}
    city = citydata_decision if isinstance(citydata_decision, dict) else {}
    historical_id = historical.get("candidate_id")
    city_id = city.get("candidate_id") if city.get("scope") == "observed_segments" else None
    conflict = bool(city_id and historical_id and city_id != historical_id)
    is_line9 = historical.get("source") == LINE9_SOURCE
    line9_types = {}
    for cid, entry in (historical.get("ranges") or {}).items():
        if isinstance(entry, dict) and entry.get("train_type"):
            line9_types[cid] = entry["train_type"]
        elif isinstance(entry, dict):
            first_day = next(iter(entry.values()), None)
            if isinstance(first_day, dict) and first_day.get("train_type"):
                line9_types[cid] = first_day["train_type"]
    bus_flows = None
    if public_data_dir:
        try:
            _, bus = cached_public_flows(str(public_data_dir))
            bus_flows = bus if bus else None
        except (OSError, UnicodeError, ValueError, csv.Error):
            bus_flows = None
    staged = select_less_crowded_candidate(
        rows,
        departure_at=departure_at,
        citydata_decision=city or None,
        bus_flows=bus_flows,
        step45_dir=step45_dir,
    )
    staged_summary = _project_staged_summary(staged)
    crowd_decision = crowd_decision if crowd_decision is not None else build_crowd_decision_view(staged)
    diagnostics = build_request_diagnostics(rows, staged)
    # The legacy first-boarding field is displayed before staged_selection by
    # older clients. Never publish a competing candidate ID through that field.
    staged_id = (
        staged.get("selected_candidate_id")
        if staged.get("selection_status") == "selected"
        and staged.get("crowd_recommendation_mode") not in ("live_parity_fastest_fallback", "indirect_proxy_guidance")
        else None
    )
    legacy_display_id = historical_id if staged_id == historical_id and not conflict else None
    legacy_reason = (
        "live_historical_conflict" if conflict else
        "staged_historical_disagreement" if historical_id and staged_id and historical_id != staged_id else
        "staged_selection_withheld" if historical_id and staged_id is None else
        historical.get("reason")
    )
    return {"candidate_ids": [c["candidate_id"] for c in rows],
            "operational_candidate_id": city_id,
            "experimental_candidate_id": legacy_display_id,
            "scope": "historical_first_boarding_only" if legacy_display_id else "withheld",
            "reason": legacy_reason,
            "compared_ids": historical.get("compared_ids", []),
            "uncompared_ids": [c["candidate_id"] for c in rows
                               if c["candidate_id"] not in historical.get("compared_ids", [])],
            "historical_first_boarding": historical, "costs": cost,
            "historical_window": window, "historical_all_day": day_profile,
            "staged_selection": staged_summary,
            "crowd_decision": crowd_decision,
            "diagnostics": diagnostics,
            "time_basis": historical.get("time_basis", "all_published_slots"),
            "source_period": "2026_07_line9" if is_line9 else "2026_Q3",
            "source": historical.get("source", "seoul_metro_2026_q3_historical"),
            **({"line9_train_types": line9_types} if line9_types else {}),
            "kind": "historical",
            "whole_route_crowding_claim": False,
            "limitations": [
                ("9호선 2026년 7월 첫 승차역의 일반·급행 및 방향별 과거 30분 평균 범위만 비교합니다"
                 if is_line9 else "첫 지하철 승차역의 과거 30분 평균 범위만 비교합니다"),
                "현재 열차·버스·도보의 전체 혼잡 우위는 검증되지 않았습니다",
            ]}


@lru_cache(maxsize=2)
def cached_public_flows(directory: str):
    """Load only an explicitly installed, public offline bundle; never collect here."""
    base = Path(directory)
    return (load_station_flows(base / "metro_passengers_20251231.csv"),
            load_bus_flows(base / "bus_boardings_202611.csv"))


def selected_experimental_evidence(candidates, selected_id, *, public_data_dir=None, step45_dir=None,
                                   departure_at=None, citydata_decision=None, road_source_dir=None, crowd_decision=None):
    """Opt-in selected-route evidence, completely separate from operational decision."""
    from api.services.route_step46_open_data import step46_open_data_status
    from api.services.route_step47_multisource_selection import (
        build_crowd_decision_view,
        select_less_crowded_candidate,
    )
    from api.services.route_step49_kakao_adapter import (
        build_request_diagnostics,
        enrich_candidates_for_selection,
    )
    from api.services.route_time_demand_experiment import compare_windowed_onboard
    selected = next((c for c in candidates if c.get("candidate_id") == selected_id), None)
    if selected is None:
        raise ValueError("candidate_id_mismatch")
    cohort = enrich_candidates_for_selection(
        [c for c in candidates if isinstance(c.get("duration_min"), (int, float)) and c["duration_min"] > 0],
        road_source_dir=road_source_dir,
        step45_dir=step45_dir,
    )
    # Kakao lacks complete access and waiting durations: no verified clock.
    onboard = compare_windowed_onboard(cohort, departure_at=None, step45_dir=step45_dir)
    availability = "not_installed"
    bus_flows = None
    if public_data_dir:
        try:
            station, bus = cached_public_flows(str(public_data_dir))
            availability = "available" if station and bus else "empty"
            bus_flows = bus if bus else None
        except (OSError, UnicodeError, ValueError, csv.Error):
            availability = "unavailable"
    city = citydata_decision if isinstance(citydata_decision, dict) else None
    staged = select_less_crowded_candidate(
        cohort,
        departure_at=departure_at,
        citydata_decision=city,
        bus_flows=bus_flows,
        step45_dir=step45_dir,
    )
    diagnostics = build_request_diagnostics(cohort, staged)
    return {"candidate_id": selected_id, "scope": "historical_conditional",
            "operational_recommendation_unchanged": True,
            "candidate_ids": [c["candidate_id"] for c in candidates],
            "onboard": onboard, "public_csv": availability,
            "step46_open_data": step46_open_data_status(step45_dir),
            "staged_selection": _project_staged_summary(staged),
            "crowd_decision": crowd_decision if crowd_decision is not None else build_crowd_decision_view(staged),
            "diagnostics": diagnostics,
            "boarding_time_status": "unverified_access_or_wait_time",
            "limitations": ["과거 통계이며 실시간 또는 전체 경로 혼잡이 아닙니다",
                            "접근 도보·대기시간 누락으로 자동 탑승 시간대는 미확정입니다"]}


def load_station_flows(path: str | Path):
    """OA-12921 daily gate counts; these are not platform density or train load."""
    sums, counts = defaultdict(float), defaultdict(int)
    seen = set()
    with Path(path).open(encoding="cp949", newline="") as stream:
        reader = csv.DictReader(stream)
        required = {"수송일자", "호선", "역명", "승하차구분"}
        if not required.issubset(reader.fieldnames or []):
            raise ValueError("unexpected_station_flow_schema")
        slots = [key for key in reader.fieldnames if "시간대" in key]
        for row in reader:
            if not any(value and value.strip() for value in row.values()):
                continue
            day = date.fromisoformat(row["수송일자"])
            kind = "weekday" if day.weekday() < 5 else "saturday" if day.weekday() == 5 else "sunday"
            identity = (row["수송일자"], row["호선"], row["역명"], row["승하차구분"])
            if identity in seen:
                raise ValueError("duplicate_daily_station_record")
            seen.add(identity)
            for slot in slots:
                raw = row[slot].replace(",", "").strip()
                if not raw:
                    continue
                value = float(raw)
                if not 0 <= value < float("inf"):
                    raise ValueError("invalid_flow")
                key = (row["호선"], row["역명"], kind, row["승하차구분"], slot)
                sums[key] += value
                counts[key] += 1
    return {key: {"mean_count": sums[key] / counts[key], "days": counts[key],
                  "kind": "historical", "source": "OA-12921_20251231", "unit": "persons_per_hour"}
            for key in sums}


def _numeric(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value)


def load_bus_flows(path: str | Path):
    """OA-12913 monthly totals: no division into inferred vehicle occupancy.

    Preserve the name's stop occurrence suffix, route number, ID and ARS string.
    Repeated physical stops must not silently become a single direction.
    """
    result = {}
    with Path(path).open(encoding="cp949", newline="") as stream:
        reader = csv.DictReader(stream)
        required = {"사용년월", "노선번호", "표준버스정류장ID", "버스정류장ARS번호", "역명"}
        if not required.issubset(reader.fieldnames or []):
            raise ValueError("unexpected_bus_flow_schema")
        for row in reader:
            key = tuple(row[k] for k in ("사용년월", "노선번호", "표준버스정류장ID", "버스정류장ARS번호", "역명"))
            if key in result:
                raise ValueError("ambiguous_bus_stop_occurrence")
            slots = {}
            for hour in range(24):
                for measure in ("승차", "하차"):
                    column = f'{"00" if hour == 0 else hour}시{measure}총승객수'
                    raw = row.get(column, "").strip()
                    value = float(raw.replace(",", "")) if raw else None
                    if value is not None and (not isfinite(value) or value < 0):
                        raise ValueError("invalid_bus_flow")
                    slots[f"{hour:02d}_{measure}"] = value
            result[key] = {"slots": slots, "kind": "historical", "unit": "monthly_hour_bucket_passengers",
                           "source": "OA-12913", "period": row["사용년월"]}
    return result


def evaluate_context(candidates, evidence, incidents, *, now: datetime, flow_choices=None,
                     citydata_decision=None, max_extra_minutes=15, max_extra_ratio=.30):
    """Shadow result only: verified active exact-link closure, then scoped comparison.

    Empty incidents mean unknown unless a fresh authoritative query says normal.
    Incident evidence cannot imply passenger crowding or arbitrary delay minutes.
    """
    if now.utcoffset() is None:
        raise ValueError("timezone_required")
    if any(not _numeric(c.get("duration_min")) or c["duration_min"] <= 0 for c in candidates):
        raise ValueError("invalid_duration")
    baseline = min((c["duration_min"] for c in candidates), default=None)
    excluded, event_states = {}, {}
    for candidate in candidates:
        cid = candidate["candidate_id"]
        event_states[cid] = "unknown"
        for incident in incidents:
            if incident.get("candidate_id") != cid:
                continue
            try:
                start = datetime.fromisoformat(incident["start"])
                end = datetime.fromisoformat(incident["end"])
                observed = datetime.fromisoformat(incident["observed_at"])
                active = start <= now < end and 0 <= (now-observed).total_seconds() <= 120
            except (KeyError, TypeError, ValueError):
                continue
            if not active or incident.get("verified") is not True or not incident.get("source"):
                if event_states[cid] == "unknown":
                    event_states[cid] = "unverified_or_stale"
                continue
            if incident.get("status") == "normal" and incident.get("exact_route_match") is True and cid not in excluded:
                event_states[cid] = "confirmed_normal"
            elif (incident.get("status") == "closure" and incident.get("exact_route_match") is True
                  and incident.get("direction_match") is True):
                excluded[cid] = "verified_active_closure"
                event_states[cid] = "affected"
            elif event_states[cid] == "unknown":
                event_states[cid] = "nearby_reference"
    remaining = [c for c in candidates if c["candidate_id"] not in excluded]
    filtered = {cid: {k: dict(v) for k, v in rows.items()} for cid, rows in evidence.items()}
    for candidate in candidates:
        rows = filtered.setdefault(candidate["candidate_id"], {})
        for signal, mode in (("subway_boarding", "subway"), ("bus_vehicle", "bus")):
            if mode not in candidate.get("modes", []):
                rows.pop(signal, None)
            elif signal in rows:
                row = rows[signal]
                if row.get("status") in ("failed", "timeout", "missing", "stale"):
                    row["verified"] = False
                if signal == "bus_vehicle":
                    try:
                        age = (now - datetime.fromisoformat(row["observed_at"])).total_seconds()
                        fresh = 0 <= age <= 120
                    except (KeyError, TypeError, ValueError):
                        fresh = False
                    if not fresh:
                        row.update(verified=False, status=row.get("status") or "stale")
    # Original fastest remains the budget anchor after a closure. Removing a
    # candidate must not silently relax the detour policy or reuse its P/S win.
    result = compare_candidates(remaining, filtered,
        baseline_minutes=baseline, max_extra_minutes=max_extra_minutes, max_extra_ratio=max_extra_ratio,
        citydata_decision=citydata_decision if not excluded else None)
    applicability = {}
    for c in candidates:
        modes = set(c.get("modes", []))
        applicability[c["candidate_id"]] = {signal: (
            "not_applicable" if mode not in modes else
            (filtered[c["candidate_id"]][signal].get("status") or
             ("available" if filtered[c["candidate_id"]][signal].get("verified") else "unverified"))
            if signal in filtered[c["candidate_id"]] else "unobserved")
            for signal, mode in (("subway_boarding", "subway"), ("bus_vehicle", "bus"))}
    # Compare gate demand only for the SAME station, day kind, source and measure.
    # Candidate times must be explicitly verified/user chosen, not guessed ETAs.
    choices = {cid: row for cid, row in (flow_choices or {}).items()
               if cid in result["cohort"] and row.get("time_basis") in ("verified", "user_selected")
               and _numeric(row.get("days")) and row["days"] > 0 and _numeric(row.get("mean_count"))
               and 0 <= row["mean_count"] < float("inf")}
    basis = {(r.get("station_key"), r.get("day_kind"), r.get("source"), r.get("measure"),
              r.get("time_basis"))
             for r in choices.values()}
    winner = None
    if len(choices) >= 2 and len(basis) == 1 and all(all(x for x in b) for b in basis):
        minimum = min(r["mean_count"] for r in choices.values())
        ids = [cid for cid, r in choices.items() if r["mean_count"] == minimum]
        winner = ids[0] if len(ids) == 1 else None
    return {**result, "excluded": excluded, "event_states": event_states,
            "citydata_revalidation_required": bool(excluded and citydata_decision),
            "baseline_minutes": baseline,
            "applicability": applicability,
            "historical_station_demand": {"candidate_id": winner, "scope": "same_station_time_choice",
                "values": {cid: row["mean_count"] for cid, row in choices.items()},
                "claim": "과거 승하차 수요 비교이며 현재 혼잡이나 차내 혼잡이 아님"},
            "whole_route_candidate_id": None}
