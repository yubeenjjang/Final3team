"""Shadow comparison of CityData exposure on supplied walking segments and station points."""

from datetime import datetime, timedelta
from itertools import combinations
from math import isfinite

from api.services.route_crowding_v2 import MAX_COVERAGE_GAP, MIN_SIGNAL_COVERAGE
from api.services.route_walk_population import LEVEL_POINTS, SOURCE, STALE_AFTER


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and isfinite(value)


def _signal(row, kind, now):
    walking = kind == "P"
    denominator = row.get("provided_walk_distance_m" if walking else "target_point_count")
    minutes = row.get("provided_walk_minutes") if walking else None
    weights = dict.fromkeys(LEVEL_POINTS, 0.0)
    observations = []
    observed_minutes = 0.0
    reasons = set(row.get("missing_reasons", []))
    reasons.update(key for key, count in row.get("observation_loss_point_count", {}).items() if count)
    valid = _number(denominator) and denominator > 0
    if walking:
        valid = valid and row.get("distance_coverage") is not None and _number(minutes) and minutes > 0
    for item in row.get("areas" if walking else "points", []):
        # Every target station point represents an exposure. The same measurement
        # may serve several points but does not become another independent reading.
        status = item.get("status")
        fresh_station = not walking and status == "deduplicated" and item.get("reason") in (
            "counted_in_walk", "repeated_station_observation")
        if status != "available" and not fresh_station:
            reasons.add(item.get("loss_reason") or item.get("reason") or status or "missing")
            continue
        try:
            age = now - datetime.fromisoformat(item["observed_at"])
        except (KeyError, TypeError, ValueError):
            reasons.add("invalid_timestamp")
            continue
        if not timedelta(0) <= age <= STALE_AFTER:
            reasons.add("outside_freshness_window")
            continue
        level = item.get("level")
        distance = item.get("distance_m") if walking else 1
        duration = item.get("estimated_minutes") if walking else 0
        if (item.get("source") != SOURCE or not item.get("area_id") or level not in weights
                or not _number(distance) or distance <= 0 or not _number(duration) or duration < 0):
            reasons.add("invalid_measurement")
            continue
        weights[level] += distance
        observed_minutes += duration
        observations.append((item["area_id"], item["observed_at"]))
    observed = sum(weights.values())
    # Producer rounds aggregate metres/minutes to two decimals.
    valid = valid and observed <= denominator + 0.005001
    if walking:
        valid = valid and observed_minutes <= minutes + 0.005001
    rates = [min(1.0, observed / denominator)] if valid else []
    if walking and valid:
        rates.append(min(1.0, observed_minutes / minutes))
    if not valid:
        reasons.add("unknown_or_inconsistent_denominator")
    return {"denominator": denominator, "observed": observed, "unit": "m" if walking else "station_point",
            "provided_minutes": minutes, "observed_estimated_minutes": observed_minutes if walking else None,
            "coverage": rates, "level_amounts": weights, "source": SOURCE,
            "area_observations": sorted(set(observations)), "missing_reasons": sorted(reasons),
            "scope": "provided_walk" if walking else "station_surroundings",
            "access_missing": [row.get("first_access_walk_missing"), row.get("last_access_walk_missing")]
            if walking else None}


def _relation(left, right):
    rates = left["coverage"], right["coverage"]
    if not all(rates) or any(min(values) < MIN_SIGNAL_COVERAGE for values in rates):
        return "insufficient_coverage"
    if left["access_missing"] != right["access_missing"]:
        return "different_access_scope"
    if any(abs(a - b) > MAX_COVERAGE_GAP + 1e-9 for a, b in zip(*rates, strict=True)):
        return "coverage_gap"
    cumulative = 0.0
    differences = []
    for level in reversed(list(LEVEL_POINTS)[1:]):
        cumulative += (left["level_amounts"][level] / left["observed"]
                       - right["level_amounts"][level] / right["observed"])
        differences.append(cumulative)
    lower = any(d < -1e-9 for d in differences)
    higher = any(d > 1e-9 for d in differences)
    if lower and higher:
        return "crossing"
    if lower:
        return "left_lower"
    return "right_lower" if higher else "equal"


def compare_observed_segments(candidate_ids, walks, stations, *, now, evidence_kind):
    """Compare within one request. No route ranking or whole-trip claim is produced."""
    ids = list(candidate_ids)
    if (now.utcoffset() is None or evidence_kind not in ("observed", "synthetic")
            or any(not isinstance(i, str) or not i for i in ids) or len(ids) != len(set(ids))):
        raise ValueError("invalid comparison context")
    candidates = {i: {} for i in ids}
    for kind, rows in (("P", walks), ("S", stations)):
        for row in rows:
            i = row["candidate_id"]
            if i not in candidates or kind in candidates[i]:
                raise ValueError("unexpected or duplicate evidence ID")
            if row.get("is_mock") and evidence_kind == "observed":
                raise ValueError("synthetic evidence labelled observed")
            candidates[i][kind] = _signal(row, kind, now)
        for signals in candidates.values():
            if kind not in signals:
                signals[kind] = _signal({}, kind, now)
    pairs = []
    for left, right in combinations(ids, 2):
        relations = {k: _relation(candidates[left][k], candidates[right][k]) for k in ("P", "S")}
        pairs.append({"left": left, "right": right, **relations,
                      "conflict": set(relations.values()) == {"left_lower", "right_lower"}})
    return {"scope": "observed_segments_only", "evidence_kind": evidence_kind,
            "evaluated_at": now.isoformat(), "freshness_minutes": STALE_AFTER.total_seconds() / 60,
            "candidates": candidates, "pairs": pairs}



def _describe_signal(signal, unit):
    if not signal.get("coverage") or not signal.get("observed"):
        return "미관측"
    parts = []
    for level, amount in signal["level_amounts"].items():
        if amount > 0:
            size = "<1" if amount < 1 else f"{amount:.0f}"
            parts.append(f"{level} {size}{unit}")
    return ", ".join(parts) or "미관측"


def _guide(candidates, decision):
    """Describe existing pair judgements without selecting a subset or a winner."""
    labels = {}
    details = {}
    for number, candidate in enumerate(candidates, 1):
        cid = candidate["candidate_id"]
        cost = decision["costs"][cid]
        labels[cid] = f"경로 {number}({candidate['duration_min']:g}분, 환승 {cost['transfers']:g}회)"
        signals = decision["signals"].get(cid, {})
        details[cid] = {
            "label": labels[cid],
            "walk": _describe_signal(signals.get("P", {}), "m"),
            "station": _describe_signal(signals.get("S", {}), "곳"),
        }
    differences = []
    for pair in decision["pairs"]:
        for axis, label in (("P", "도보"), ("S", "역 주변")):
            if pair[axis] not in ("left_lower", "right_lower"):
                continue
            lower, other = (pair[key] for key in (
                ("left", "right") if pair[axis] == "left_lower" else ("right", "left")))
            delta = decision["costs"][lower]["extra_minutes"] - decision["costs"][other]["extra_minutes"]
            cost = "소요시간은 같아요." if not delta else f"{abs(delta):g}분 {'더 걸려요' if delta > 0 else '짧아요'}."
            key = "walk" if axis == "P" else "station"
            differences.append(
                f"{labels[lower]}의 관측된 {label} 혼잡이 {labels[other]}보다 낮아요. {cost} "
                f"({details[lower][key]} / {details[other][key]})"
            )
    partial = decision["scope"] == "observed_segments" or bool(differences)
    title = "부분 혼잡 안내" if partial else "일반 경로 안내"
    if differences and decision["message"] == "후보 간 혼잡 우위를 확인할 관측 근거가 부족해요.":
        decision["message"] = "일부 경로만 비교할 수 있어 전체 추천은 보류했어요."
    if len(differences) <= 2:
        summary = " ".join(differences)
    else:
        summary = f"구간별 혼잡 차이가 {len(differences)}건 있어요. 경로별 비교를 확인해 주세요."
    decision["guide"] = {"kind": "partial" if partial else "general", "title": title,
                         "summary": summary, "differences": differences, "routes": details}
    return decision


def _flip_relation(rel: str | None) -> str | None:
    if rel == "left_lower":
        return "right_lower"
    if rel == "right_lower":
        return "left_lower"
    return rel


def evaluate_citydata_subset_comparison(candidates, comparison, *, feasible_ids=None):
    """Alternative D Layer 1: fair subset CityData comparison anchored on fastest candidate.

    Replaces the all-pairs veto with a pairwise-comparable subset that MUST include
    the fastest feasible candidate, preserves MIN_SIGNAL_COVERAGE (0.60) and
    MAX_COVERAGE_GAP (0.20), separates S (primary) and P (secondary when access
    walks are missing), and distinguishes live parity from insufficient data.
    """
    from api.services.route_crowding_v2 import MAX_EXTRA_MINUTES, MAX_EXTRA_RATIO

    empty_out = {
        "status": "withheld",
        "candidate_id": None,
        "fastest_candidate_id": None,
        "basis": [],
        "eligible_ids": [],
        "compared_ids": [],
        "uncompared_eligible_ids": [],
        "excluded_reasons": {},
        "comparison_scopes": {"S": [], "P": []},
        "access_walk_missing": False,
        "parity_levels": [],
        "conflict_axes": None,
        "axes": {},
        "reason": "no_eligible_candidates",
    }
    if not candidates or any(not _number(c.get("duration_min")) or c["duration_min"] <= 0
                             or not _number(c.get("transfers")) or c["transfers"] < 0 for c in candidates):
        return {**empty_out, "reason": "invalid_candidates"}

    fastest_all = min(c["duration_min"] for c in candidates)
    feasible_set = set(feasible_ids) if feasible_ids is not None else None
    cohort = [
        c for c in candidates
        if (c["duration_min"] - fastest_all <= MAX_EXTRA_MINUTES
            and c["duration_min"] <= fastest_all * (1 + MAX_EXTRA_RATIO)
            and (feasible_set is None or c["candidate_id"] in feasible_set))
    ]
    eligible_ids = [c["candidate_id"] for c in cohort]
    if len(cohort) < 2:
        return {
            **empty_out,
            "fastest_candidate_id": eligible_ids[0] if eligible_ids else None,
            "eligible_ids": eligible_ids,
            "uncompared_eligible_ids": eligible_ids,
            "reason": "fewer_than_two_eligible_candidates",
        }

    fastest_cand = min(cohort, key=lambda c: (c["duration_min"], c.get("transfers", 0)))
    fastest_id = fastest_cand["candidate_id"]
    signals = comparison.get("candidates") or {}

    pair_map: dict[tuple[str, str], dict[str, str | None]] = {}
    for p in comparison.get("pairs") or []:
        left, right = p.get("left"), p.get("right")
        if isinstance(left, str) and isinstance(right, str):
            pair_map[(left, right)] = {"P": p.get("P"), "S": p.get("S")}
            pair_map[(right, left)] = {"P": _flip_relation(p.get("P")), "S": _flip_relation(p.get("S"))}

    comparable_rels = {"left_lower", "right_lower", "equal", "crossing"}

    def _exclusion_reason(cid: str, axis: str) -> str:
        rel = pair_map.get((fastest_id, cid), {}).get(axis)
        sig_reasons = (signals.get(cid, {}).get(axis, {}).get("missing_reasons") or [])
        if rel in ("coverage_gap", "different_access_scope"):
            return rel
        if sig_reasons:
            return str(sig_reasons[0])
        return rel or "insufficient_coverage"

    def _evaluate_axis(axis: str) -> dict:
        subset = [fastest_id]
        for cid in eligible_ids:
            if cid == fastest_id:
                continue
            if all(pair_map.get((existing, cid), {}).get(axis) in comparable_rels for existing in subset):
                subset.append(cid)

        if len(subset) < 2:
            fastest_sig = signals.get(fastest_id, {}).get(axis, {})
            fastest_cov = fastest_sig.get("coverage") or []
            fastest_unobserved = bool(signals) and (not fastest_cov or min(fastest_cov) < MIN_SIGNAL_COVERAGE)
            axis_reason = "fastest_anchor_unobserved" if fastest_unobserved else "fewer_than_two_comparable"
            return {
                "status": axis_reason,
                "candidate_id": None,
                "compared_ids": [],
                "uncompared_ids": list(eligible_ids),
                "excluded_reasons": {cid: _exclusion_reason(cid, axis) for cid in eligible_ids},
                "parity_levels": [],
                "reason": axis_reason,
            }

        excluded_reasons = {
            cid: _exclusion_reason(cid, axis)
            for cid in eligible_ids if cid not in subset
        }
        sub_rels = {
            pair_map[(a, b)][axis]
            for a, b in combinations(subset, 2)
        }
        observed_levels = sorted({
            level
            for cid in subset
            for level, amount in (signals.get(cid, {}).get(axis, {}).get("level_amounts") or {}).items()
            if amount and amount > 0
        })

        if sub_rels == {"equal"}:
            return {
                "status": "parity",
                "candidate_id": None,
                "compared_ids": subset,
                "uncompared_ids": [cid for cid in eligible_ids if cid not in subset],
                "excluded_reasons": excluded_reasons,
                "parity_levels": observed_levels,
                "reason": "equal_distribution",
            }

        winners = [
            cid for cid in subset
            if all(pair_map[(cid, other)][axis] == "left_lower" for other in subset if other != cid)
        ]
        if len(winners) == 1:
            return {
                "status": "advantage",
                "candidate_id": winners[0],
                "compared_ids": subset,
                "uncompared_ids": [cid for cid in eligible_ids if cid not in subset],
                "excluded_reasons": excluded_reasons,
                "parity_levels": [],
                "reason": None,
            }

        if "crossing" in sub_rels:
            return {
                "status": "crossing_tie",
                "candidate_id": None,
                "compared_ids": subset,
                "uncompared_ids": [cid for cid in eligible_ids if cid not in subset],
                "excluded_reasons": excluded_reasons,
                "parity_levels": [],
                "reason": "crossing_distribution",
            }

        if all(pair_map[(fastest_id, other)][axis] in ("left_lower", "equal") for other in subset if other != fastest_id):
            return {
                "status": "parity",
                "candidate_id": None,
                "compared_ids": subset,
                "uncompared_ids": [cid for cid in eligible_ids if cid not in subset],
                "excluded_reasons": excluded_reasons,
                "parity_levels": observed_levels,
                "reason": "fastest_tied_lowest",
            }

        return {
            "status": "tie",
            "candidate_id": None,
            "compared_ids": subset,
            "uncompared_ids": [cid for cid in eligible_ids if cid not in subset],
            "excluded_reasons": excluded_reasons,
            "parity_levels": [],
            "reason": "tie_non_fastest",
        }

    s_res = _evaluate_axis("S")
    p_res = _evaluate_axis("P")
    access_walk_missing = any(
        bool(signals.get(cid, {}).get("P", {}).get("access_missing"))
        and any(signals[cid]["P"]["access_missing"])
        for cid in eligible_ids
    )

    def _has_contrary_pair(winner_id: str, compared: list[str], other_axis: str) -> str | None:
        for other in compared:
            if other == winner_id:
                continue
            if pair_map.get((winner_id, other), {}).get(other_axis) == "right_lower":
                return other
        return None

    status = "insufficient"
    winner_id = None
    basis: list[str] = []
    compared_ids: list[str] = []
    excluded_reasons: dict[str, str] = {}
    parity_levels: list[str] = []
    conflict_axes = None
    reason = s_res["reason"]

    if s_res["status"] == "advantage" and p_res["status"] == "advantage":
        if s_res["candidate_id"] == p_res["candidate_id"]:
            status = "advantage"
            winner_id = s_res["candidate_id"]
            basis = ["S", "P"]
            compared_ids = s_res["compared_ids"]
            excluded_reasons = s_res["excluded_reasons"]
            reason = None
        else:
            status = "conflict"
            basis = ["S", "P"]
            compared_ids = sorted(set(s_res["compared_ids"]) | set(p_res["compared_ids"]))
            conflict_axes = {"S": s_res["candidate_id"], "P": p_res["candidate_id"]}
            reason = "citydata_station_vs_walk_conflict"
    elif s_res["status"] == "advantage":
        contrary = _has_contrary_pair(s_res["candidate_id"], s_res["compared_ids"], "P")
        if contrary is not None:
            status = "conflict"
            basis = ["S", "P"]
            compared_ids = s_res["compared_ids"]
            conflict_axes = {"S": s_res["candidate_id"], "P": p_res["candidate_id"] or contrary}
            reason = "citydata_station_vs_walk_conflict"
        else:
            status = "advantage"
            winner_id = s_res["candidate_id"]
            basis = ["S"]
            compared_ids = s_res["compared_ids"]
            excluded_reasons = s_res["excluded_reasons"]
            reason = None
    elif p_res["status"] == "advantage":
        contrary = _has_contrary_pair(p_res["candidate_id"], p_res["compared_ids"], "S")
        if contrary is not None:
            status = "conflict"
            basis = ["S", "P"]
            compared_ids = p_res["compared_ids"]
            conflict_axes = {"S": s_res["candidate_id"] or contrary, "P": p_res["candidate_id"]}
            reason = "citydata_station_vs_walk_conflict"
        else:
            status = "advantage"
            winner_id = p_res["candidate_id"]
            basis = ["P"]
            compared_ids = p_res["compared_ids"]
            excluded_reasons = p_res["excluded_reasons"]
            reason = None
    elif s_res["status"] == "parity":
        status = "parity"
        basis = ["S"]
        compared_ids = s_res["compared_ids"]
        excluded_reasons = s_res["excluded_reasons"]
        parity_levels = s_res["parity_levels"]
        reason = s_res["reason"]
    elif p_res["status"] == "parity":
        status = "parity"
        basis = ["P"]
        compared_ids = p_res["compared_ids"]
        excluded_reasons = p_res["excluded_reasons"]
        parity_levels = p_res["parity_levels"]
        reason = p_res["reason"]
    else:
        excluded_reasons = {
            cid: s_res["excluded_reasons"].get(cid) or p_res["excluded_reasons"].get(cid) or "insufficient_coverage"
            for cid in eligible_ids
        }

    uncompared_eligible_ids = [cid for cid in eligible_ids if cid not in compared_ids]
    return {
        "status": status,
        "candidate_id": winner_id,
        "fastest_candidate_id": fastest_id,
        "basis": basis,
        "eligible_ids": eligible_ids,
        "compared_ids": compared_ids,
        "uncompared_eligible_ids": uncompared_eligible_ids,
        "excluded_reasons": excluded_reasons,
        "comparison_scopes": {"S": s_res["compared_ids"], "P": p_res["compared_ids"]},
        "access_walk_missing": access_walk_missing,
        "parity_levels": parity_levels,
        "conflict_axes": conflict_axes,
        "axes": {"S": s_res, "P": p_res},
        "reason": reason,
    }


def decide_observation_scope(candidates, comparison):
    """Use one fixed detour-eligible cohort and one comparable scope per signal."""
    from api.services.route_crowding_v2 import MAX_EXTRA_MINUTES, MAX_EXTRA_RATIO

    signals = comparison["candidates"]
    result = {"scope": "observation_only" if any(s["observed"] for v in signals.values() for s in v.values())
              else "withheld", "candidate_id": None, "eligible_ids": [], "costs": {},
              "signals": signals, "pairs": [], "evaluated_at": comparison["evaluated_at"],
              "message": "후보 간 혼잡 우위를 확인할 관측 근거가 부족해요."}
    if not candidates or any(not _number(c.get("duration_min")) or c["duration_min"] <= 0
                             or not _number(c.get("transfers")) or c["transfers"] < 0 for c in candidates):
        result["subset_comparison"] = evaluate_citydata_subset_comparison(candidates, comparison)
        return result
    fastest = min(c["duration_min"] for c in candidates)
    for c in candidates:
        extra = c["duration_min"] - fastest
        allowed = extra <= MAX_EXTRA_MINUTES and c["duration_min"] <= fastest * (1 + MAX_EXTRA_RATIO)
        result["costs"][c["candidate_id"]] = {"extra_minutes": extra, "transfers": c["transfers"],
                                              "within_detour": allowed}
        if allowed:
            result["eligible_ids"].append(c["candidate_id"])
    cohort = result["eligible_ids"]
    pairs = [p for p in comparison["pairs"] if p["left"] in cohort and p["right"] in cohort]
    result["pairs"] = pairs
    result["subset_comparison"] = evaluate_citydata_subset_comparison(candidates, comparison)
    if not pairs:
        result["message"] = "우회 제한 안에서 비교할 후보가 두 개 미만이에요."
        return _guide(candidates, result)
    comparable = {"left_lower", "right_lower", "equal", "crossing"}
    kinds = [k for k in ("P", "S") if all(p[k] in comparable for p in pairs)]
    if not kinds and any("coverage_gap" in (p["P"], p["S"]) for p in pairs):
        result["message"] = "후보 간 관측률 차이가 20%p를 초과해 공정한 비교가 어려워요."
    names = {c["candidate_id"]: f"경로 {n}" for n, c in enumerate(candidates, 1)}
    for cid in cohort:
        wins = []
        for p in pairs:
            if cid not in (p["left"], p["right"]):
                continue
            lower = "left_lower" if cid == p["left"] else "right_lower"
            # A known contrary finding on even a partially comparable axis vetoes a winner.
            wins.append(any(p[k] == lower for k in kinds) and
                        all(p[k] in (lower, "equal") for k in ("P", "S") if p[k] in comparable))
        if wins and all(wins):
            labels = "·".join({"P": "도보", "S": "역 주변"}[k] for k in kinds)
            cost = result["costs"][cid]
            result.update(scope="observed_segments", candidate_id=cid,
                          message=f"{names[cid]}의 관측된 {labels} 구간을 추천해요. 최단 대비 {cost['extra_minutes']:g}분 추가, 환승 {cost['transfers']}회예요.")
            break
    else:
        if any(p["conflict"] for p in pairs):
            conflict = next(p for p in pairs if p["conflict"])
            walk, station = (conflict["left"], conflict["right"]) if conflict["P"] == "left_lower" else (conflict["right"], conflict["left"])
            result["message"] = f"도보는 {names[walk]}, 역 주변은 {names[station]}의 혼잡 단계가 낮아 단독 추천을 보류했어요."
        elif kinds:
            result["message"] = "동률 또는 엇갈리는 분포로 모든 비교 후보에 대한 혼잡 우위가 확인되지 않았어요."
    return _guide(candidates, result)
