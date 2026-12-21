"""PostgreSQL 저장소. 호출 서비스가 사건 단위 트랜잭션을 관리합니다."""

import json
import re
from contextlib import contextmanager
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, SQLAlchemyError, TimeoutError as DBPoolTimeout
from sqlalchemy.orm import Session

from api.errors import ApiError
from api.schemas.healing import RouteMetricInput
from shared.db.session import service_db_session

DETECTION_PHASES = ("fault", "live")
_CLAIM_ELIGIBLE = """
    i.status IN ('open', 'diagnosing')
    AND NOT EXISTS (
        SELECT 1 FROM public.incident_agent_claims c WHERE c.incident_id = i.incident_id
          AND (c.fencing_seq >= :max_attempts
               OR (c.released_at IS NULL AND c.lease_expires_at > statement_timestamp())
               OR c.retry_not_before > statement_timestamp())
    )
    AND NOT EXISTS (
        SELECT 1 FROM public.recovery_plans p WHERE p.incident_id = i.incident_id
    )
    AND NOT EXISTS (
        SELECT 1 FROM public.recovery_reservations r WHERE r.incident_id = i.incident_id
          AND r.status IN ('reserved', 'claimed')
    )
"""
_CLAIM_RECEIPT = "incident_id, worker_id, claim_token, fencing_seq, claimed_at, lease_expires_at, hold_until"
_RESERVATION_DETAILS = """
    SELECT r.*, p.action, p.stop_condition, p.policy_version, p.decided_by, p.evidence_refs, a.action_enabled_at
    FROM public.recovery_reservations r
    JOIN public.recovery_plans p USING (plan_id)
    LEFT JOIN public.recovery_attempts a USING (attempt_id)
"""
_METRIC_INSERT = """
    INSERT INTO public.route_query_metrics
        (incident_id, simulation_id, phase, window_at, offered_requests, accepted_count, valid_completed_count,
         rejections, timeouts, errors, unique_route_keys, backend_execution_count, shared_request_count,
         cache_hits, duplicate_ratio, queue_depth_max, inflight_max, p50_ms, p95_ms, internal_p95_ms,
         upstream_p95_ms, is_mock)
    VALUES (:iid, :sid, :phase, :window_at, :offered_requests, :accepted_count, :valid_completed_count,
            :rejections, :timeouts, :errors, :unique_route_keys, :backend_execution_count, :shared_request_count,
            :cache_hits, :duplicate_ratio, :queue_depth_max, :inflight_max, :p50_ms, :p95_ms, :internal_p95_ms,
            :upstream_p95_ms, :is_mock)
"""


@contextmanager
def transaction(*, read_only: bool = False):
    session_started = False
    try:
        with service_db_session() as db:
            session_started = True
            if read_only:
                db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
            yield db
    except DBPoolTimeout:
        raise
    except (SQLAlchemyError, ValueError) as error:
        if session_started and isinstance(error, ValueError):
            raise
        # SQLSTATE 22/23/42 denotes invalid data, a constraint, or SQL/schema
        # mismatch. Retrying every tick cannot repair these permanent failures.
        if session_started and isinstance(error, DBAPIError):
            sqlstate = getattr(error.orig, "sqlstate", None) or getattr(error.orig, "pgcode", None)
            if isinstance(sqlstate, str) and sqlstate[:2] in {"22", "23", "42"}:
                raise ApiError(500, "HEALING_STORE_QUERY_INVALID", "복구 기록 쿼리를 처리할 수 없어요.", False) from None
        raise ApiError(503, "HEALING_STORE_UNAVAILABLE", "복구 기록 저장소에 연결할 수 없어요.", True) from None


def row(db: Session, query: str, **params: Any) -> dict[str, Any] | None:
    found = db.execute(text(query), params).mappings().one_or_none()
    return dict(found) if found is not None else None


def rows(db: Session, query: str, **params: Any) -> list[dict[str, Any]]:
    return [dict(item) for item in db.execute(text(query), params).mappings()]


def incident(db: Session, incident_id: str, *, lock: bool = False) -> dict[str, Any] | None:
    clause = " FOR UPDATE" if lock else ""
    return row(db, "SELECT * FROM public.incident_logs WHERE incident_id = :iid" + clause, iid=incident_id)


def lock_claim_candidate(db: Session, domains: list[str] | None, max_attempts: int) -> str | None:
    return db.scalar(text(f"""
        SELECT i.incident_id FROM public.incident_logs i
        WHERE {_CLAIM_ELIGIBLE}
          AND (CAST(:domains AS text[]) IS NULL OR i.failure_domain = ANY(CAST(:domains AS text[])))
        ORDER BY i.detected_at, i.incident_id
        LIMIT 1 FOR UPDATE OF i SKIP LOCKED
    """), dict(domains=domains, max_attempts=max_attempts))


def save_incident_claim(db: Session, incident_id: str, worker_id: str, claim_token: str,
                        lease: timedelta, max_attempts: int, max_hold: timedelta) -> dict[str, Any] | None:
    # Recheck in a fresh statement after taking the incident lock. A submitter
    # may have committed a plan during the candidate scan without changing incident status.
    return row(db, f"""
        INSERT INTO public.incident_agent_claims AS c
            (incident_id, worker_id, claim_token, fencing_seq, claimed_at, lease_expires_at, hold_until, updated_at)
        SELECT i.incident_id, :worker, :token, 1, statement_timestamp(),
               statement_timestamp() + :lease, statement_timestamp() + :max_hold, statement_timestamp()
        FROM public.incident_logs i WHERE i.incident_id = :iid AND {_CLAIM_ELIGIBLE}
        ON CONFLICT (incident_id) DO UPDATE SET
            worker_id = EXCLUDED.worker_id, claim_token = EXCLUDED.claim_token,
            fencing_seq = c.fencing_seq + 1, claimed_at = EXCLUDED.claimed_at,
            lease_expires_at = EXCLUDED.lease_expires_at, hold_until = EXCLUDED.hold_until,
            released_at = NULL, release_reason = NULL,
            retry_not_before = NULL, updated_at = EXCLUDED.updated_at
        WHERE c.fencing_seq < :max_attempts
          AND (c.released_at IS NOT NULL OR c.lease_expires_at <= clock_timestamp())
          AND (c.retry_not_before IS NULL OR c.retry_not_before <= clock_timestamp())
        RETURNING {_CLAIM_RECEIPT}, fencing_seq > 1 AS reclaimed
    """, iid=incident_id, worker=worker_id, token=claim_token, lease=lease, max_attempts=max_attempts, max_hold=max_hold)


def lock_incident_claim(db: Session, incident_id: str) -> dict[str, Any] | None:
    return row(db, """
        WITH locked AS MATERIALIZED (
            SELECT claim_token, released_at, lease_expires_at
            FROM public.incident_agent_claims WHERE incident_id = :iid FOR UPDATE
        )
        SELECT claim_token, released_at,
               released_at IS NULL AND lease_expires_at > clock_timestamp() AS active
        FROM locked
    """, iid=incident_id)


def extend_incident_claim(db: Session, incident_id: str, lease: timedelta) -> dict[str, Any] | None:
    return row(db, f"""
        UPDATE public.incident_agent_claims
        SET lease_expires_at = LEAST(GREATEST(lease_expires_at, statement_timestamp() + :lease), hold_until),
            updated_at = statement_timestamp()
        WHERE incident_id = :iid AND lease_expires_at > statement_timestamp()
        RETURNING {_CLAIM_RECEIPT}
    """, iid=incident_id, lease=lease)


def release_incident_claim(db: Session, incident_id: str, reason: str, retry_after: timedelta) -> None:
    db.execute(text("""
        UPDATE public.incident_agent_claims
        SET released_at = statement_timestamp(), release_reason = :reason,
            retry_not_before = statement_timestamp() + :retry_after, updated_at = statement_timestamp()
        WHERE incident_id = :iid
    """), dict(iid=incident_id, reason=reason, retry_after=retry_after))


def simulation(db: Session, simulation_id: str | None) -> dict[str, Any] | None:
    if simulation_id is None:
        return None
    return row(db, "SELECT * FROM public.load_simulations WHERE simulation_id = :sid", sid=simulation_id)


def add_incident(db: Session, incident_id: str, failure_domain: str, simulation_id: str | None,
                 test_mode: bool, rule: str, at: datetime, snapshot: dict[str, Any]) -> None:
    db.execute(text("""
        INSERT INTO public.incident_logs
            (incident_id, failure_domain, detected_at, detection_rule, simulation_id, injected_test, before_metrics)
        VALUES (:iid, :domain, :at, :rule, :sid, :test_mode, CAST(:snapshot AS jsonb))
    """), dict(iid=incident_id, domain=failure_domain, at=at, rule=rule, sid=simulation_id,
               test_mode=test_mode, snapshot=json.dumps(snapshot)))


def append_event(db: Session, incident_id: str, previous: str | None, status: str, at: datetime,
                 actor: str, ref_id: str | None, note: str) -> None:
    db.execute(text("""
        INSERT INTO public.incident_events (incident_id, from_status, to_status, actor, ref_id, note, occurred_at)
        VALUES (:iid, :previous, :status, :actor, :ref, :note, :at)
    """), dict(iid=incident_id, previous=previous, status=status, actor=actor, ref=ref_id, note=note, at=at))


def set_status(db: Session, incident_id: str, status: str, at: datetime) -> None:
    db.execute(text("""
        UPDATE public.incident_logs SET status = :status, closed_at = :closed_at WHERE incident_id = :iid
    """), dict(iid=incident_id, status=status, closed_at=at if status == "closed" else None))


def add_metric(db: Session, metric: RouteMetricInput, simulation_id: str | None,
               incident_id: str | None = None) -> int:
    return db.execute(text(_METRIC_INSERT + " RETURNING metric_id"),
                      {**metric.model_dump(), "iid": incident_id, "sid": simulation_id}).scalar_one()


def save_metric(db: Session, metric: RouteMetricInput, simulation_id: str | None) -> int:
    values = metric.model_dump()
    for key in ("p50_ms", "p95_ms", "internal_p95_ms", "upstream_p95_ms", "duplicate_ratio"):
        if values[key] is not None:
            values[key] = Decimal(str(values[key]))
    if values["duplicate_ratio"] is not None:
        values["duplicate_ratio"] = values["duplicate_ratio"].quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
    insert = text(_METRIC_INSERT + """
        ON CONFLICT (simulation_id, phase, window_at) DO NOTHING RETURNING metric_id
    """)
    while True:
        metric_id = db.execute(insert, {**values, "sid": simulation_id, "iid": None}).scalar_one_or_none()
        if metric_id is not None:
            return metric_id
        # A separate statement sees a concurrent insert committed while ON CONFLICT was waiting.
        existing = row(db, """
            SELECT * FROM public.route_query_metrics
            WHERE simulation_id IS NOT DISTINCT FROM :sid AND phase = :phase AND window_at = :at
            FOR KEY SHARE
        """, sid=simulation_id, phase=metric.phase, at=metric.window_at)
        if existing is not None:
            if any(existing[key] != value for key, value in values.items()):
                raise ValueError("같은 10초 창에 다른 지표 값이 이미 저장되어 있어요.")
            return existing["metric_id"]
        # A concurrent purge can remove the conflicting row before this lookup.


def lock_metrics(db: Session, metric_ids: list[int]) -> list[dict[str, Any]]:
    return rows(db, """
        SELECT * FROM public.route_query_metrics WHERE metric_id = ANY(:ids)
        ORDER BY metric_id FOR UPDATE
    """, ids=metric_ids)


def purge_unlinked_live_metrics(db: Session, cutoff: datetime) -> int:
    return db.execute(text("""
        DELETE FROM public.route_query_metrics
        WHERE phase = 'live' AND incident_id IS NULL AND window_at < :cutoff
    """), {"cutoff": cutoff}).rowcount


def link_metrics(db: Session, incident_id: str, metric_ids: list[int]) -> None:
    db.execute(text("""
        UPDATE public.route_query_metrics SET incident_id = :iid WHERE metric_id = ANY(:ids)
    """), dict(iid=incident_id, ids=metric_ids))


def metrics(db: Session, start: datetime, end: datetime, *, incident_id: str | None = None,
            simulation_id: str | None = None, phase: str | None = None) -> list[dict[str, Any]]:
    filters = ["window_at >= :start", "window_at <= :last_completed_start"]
    params = dict(start=start, last_completed_start=end - timedelta(seconds=10))
    for name, value in (("incident_id", incident_id), ("simulation_id", simulation_id), ("phase", phase)):
        if value is not None:
            filters.append(f"{name} = :{name}")
            params[name] = value
    query = "SELECT * FROM public.route_query_metrics WHERE " + " AND ".join(filters)
    return rows(db, query + " ORDER BY window_at, metric_id", **params)


def baseline_metrics(db: Session, incident: dict, start: datetime, end: datetime) -> list[dict[str, Any]]:
    return rows(db, """
        SELECT * FROM public.route_query_metrics
        WHERE simulation_id IS NOT DISTINCT FROM :sid AND phase = :phase AND is_mock = :test_mode
          AND (incident_id IS NULL OR incident_id = :iid)
          AND window_at >= :start AND window_at <= :last_completed_start
        ORDER BY window_at, metric_id
    """, sid=incident["simulation_id"], phase="baseline" if incident["injected_test"] else "live",
        test_mode=incident["injected_test"], iid=incident["incident_id"], start=start,
        last_completed_start=end - timedelta(seconds=10))


def evidence_matches(db: Session, incident_id: str, refs: set[str],
                     start: datetime | None, end: datetime | None) -> bool:
    # Compare textual IDs to avoid accepting alternate spellings or overflowing BIGINT.
    metric_ids = [ref[4:] for ref in refs if ref.startswith("rqm_")]
    diag_ids = [ref for ref in refs if re.fullmatch(r"diag_[0-9A-Za-z]{6,26}", ref)]
    if not refs or len(refs) != len(metric_ids) + len(diag_ids):
        return False
    metric_count = 0
    if metric_ids and start is not None and end is not None:
        # The bigint PK keeps this check bounded by the number of supplied references.
        ids = [int(value) for value in metric_ids if value.isascii() and value.isdecimal()
               and not value.startswith("0") and len(value) <= 19 and int(value) <= 2**63 - 1]
        metric_count = db.scalar(text("""
            SELECT count(*) FROM public.route_query_metrics
            WHERE incident_id = :iid AND metric_id = ANY(:ids)
              AND phase = ANY(:phases)
              AND window_at >= :start AND window_at <= :last_completed_start
        """), dict(iid=incident_id, ids=ids, phases=list(DETECTION_PHASES),
                   start=start, last_completed_start=end - timedelta(seconds=10)))
    diag_count = db.scalar(text("""
        SELECT count(*) FROM public.incident_diagnostics
        WHERE incident_id = :iid AND diagnostic_id = ANY(:ids)
    """), dict(iid=incident_id, ids=diag_ids)) if diag_ids else 0
    return metric_count + diag_count == len(refs)


def lock_key(db: Session, key: str) -> None:
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 6019))"), {"key": key})


def plan_for_key(db: Session, key: str) -> dict[str, Any] | None:
    return row(db, """
        SELECT p.*, r.attempt_id
        FROM public.recovery_plans p LEFT JOIN public.recovery_reservations r USING (plan_id)
        WHERE p.idempotency_key = :key
    """, key=key)


def plan_uses_agent_run(db: Session, agent_run_id: str) -> bool:
    return db.scalar(text("""
        SELECT EXISTS (SELECT 1 FROM public.recovery_plans WHERE agent_run_id = :run)
    """), {"run": agent_run_id})


def add_plan(db: Session, params: dict[str, Any]) -> None:
    db.execute(text("""
        INSERT INTO public.recovery_plans
            (plan_id, incident_id, agent_run_id, idempotency_key, decided_by, decision, action,
             rejected_actions, reasons, evidence_refs, stop_condition, policy_verdict,
             request_body_hash, submitted_by, request_id, policy_version)
        VALUES
            (:plan_id, :incident_id, :agent_run_id, :key, :decided_by, :decision, :action,
             CAST(:rejected_actions AS jsonb), CAST(:reasons AS jsonb), :evidence_refs,
             CAST(:stop_condition AS jsonb), 'allowed', :body_hash, :submitted_by, :request_id, :policy_version)
    """), params)


def add_reservation(db: Session, attempt_id: str, plan_id: str, incident_id: str, at: datetime) -> None:
    db.execute(text("""
        INSERT INTO public.recovery_reservations (attempt_id, plan_id, incident_id, reserved_at)
        VALUES (:aid, :pid, :iid, :at)
    """), dict(aid=attempt_id, pid=plan_id, iid=incident_id, at=at))


def reservation(db: Session, attempt_id: str) -> dict[str, Any] | None:
    return row(db, _RESERVATION_DETAILS + "WHERE r.attempt_id = :aid", aid=attempt_id)


def pending_reservations(db: Session, statuses: list[str], limit: int) -> list[dict[str, Any]]:
    return rows(db, _RESERVATION_DETAILS + """
        WHERE r.status = ANY(CAST(:statuses AS text[]))
        ORDER BY r.reserved_at, r.attempt_id LIMIT :limit
    """, statuses=statuses, limit=limit)


def set_reservation_status(db: Session, attempt_id: str, status: str, at: datetime) -> None:
    db.execute(text("""
        UPDATE public.recovery_reservations
        SET status = :status,
            claimed_at = CASE WHEN :status = 'claimed' THEN :at ELSE claimed_at END,
            completed_at = CASE WHEN :status = 'claimed' THEN NULL ELSE :at END
        WHERE attempt_id = :aid
    """), dict(aid=attempt_id, status=status, at=at))


def policy_state(db: Session, incident_id: str, *, exclude: str = "") -> tuple:
    active = rows(db, """
        SELECT a.action, a.attempt_id, a.action_enabled_at AS enabled_at,
               CASE WHEN p.stop_condition->>'max_minutes' ~ '^[0-9]{1,4}$'
                    THEN a.action_enabled_at + (p.stop_condition->>'max_minutes')::int * interval '1 minute'
               END AS expires_at
        FROM public.recovery_attempts a JOIN public.recovery_plans p USING (plan_id)
        WHERE a.incident_id = :iid AND a.action_enabled_at IS NOT NULL AND a.action_disabled_at IS NULL
        ORDER BY a.action_enabled_at, a.attempt_id
    """, iid=incident_id)
    pending, used = db.execute(text("""
        SELECT count(*) FILTER (WHERE status IN ('reserved','claimed') AND attempt_id <> :exclude) +
                   (SELECT count(*) FROM public.recovery_attempts a WHERE a.incident_id = :iid
                    AND a.action_enabled_at IS NOT NULL AND a.action_disabled_at IS NOT NULL
                    AND a.validation_result = 'pending'),
               count(*) FILTER (WHERE status <> 'cancelled' AND attempt_id <> :exclude) +
                   (SELECT count(*) FROM public.recovery_attempts a
                    WHERE a.incident_id = :iid AND NOT EXISTS (
                        SELECT 1 FROM public.recovery_reservations r WHERE r.attempt_id = a.attempt_id))
        FROM public.recovery_reservations WHERE incident_id = :iid
    """), dict(iid=incident_id, exclude=exclude)).one()
    return active, pending, used


def add_attempt(db: Session, reserved: dict[str, Any], at: datetime) -> None:
    db.execute(text("""
        INSERT INTO public.recovery_attempts (attempt_id, plan_id, incident_id, action, action_enabled_at)
        VALUES (:attempt_id, :plan_id, :incident_id, :action, :at)
    """), {**reserved, "at": at})


def attempt(db: Session, attempt_id: str) -> dict[str, Any] | None:
    return row(db, "SELECT * FROM public.recovery_attempts WHERE attempt_id = :aid", aid=attempt_id)


def add_validation(db: Session, attempt_id: str, result: str, stop_reason: str, metrics: dict[str, Any],
                   at: datetime, disabled_at: datetime | None, rollback_reason: str | None) -> None:
    db.execute(text("""
        UPDATE public.recovery_attempts
        SET after_metrics = CAST(:metrics AS jsonb), validation_result = :result, stop_reason = :stop_reason,
            validated_at = :at, action_disabled_at = :disabled_at, rollback_reason = :rollback_reason
        WHERE attempt_id = :aid
    """), dict(aid=attempt_id, metrics=json.dumps(metrics), result=result, stop_reason=stop_reason, at=at,
               disabled_at=disabled_at, rollback_reason=rollback_reason))


def disable_attempt(db: Session, attempt_id: str, at: datetime, reason: str) -> None:
    db.execute(text("""
        UPDATE public.recovery_attempts SET action_disabled_at = :at, rollback_reason = :reason
        WHERE attempt_id = :aid
    """), dict(aid=attempt_id, at=at, reason=reason))


def add_outcome(db: Session, params: dict[str, Any]) -> None:
    db.execute(text("""
        INSERT INTO public.incident_outcomes
            (incident_id, final_mode, responder_type, ui_data_mode, verified_route_count, offered_requests,
             mttr_s, evidence_refs, closed_at)
        VALUES (:iid, :mode, :responder, :ui_mode, :verified, :offered, :mttr, :refs, :at)
    """), params)


def plans(db: Session, incident_id: str) -> list[dict[str, Any]]:
    return rows(db, """
        SELECT p.plan_id, p.agent_run_id, p.decided_by, p.decision, p.action, p.rejected_actions,
               p.reasons, p.evidence_refs, p.stop_condition, p.policy_verdict, p.denied_reason,
               p.created_at, p.request_id, p.policy_version, r.attempt_id,
               r.status AS reservation_status, r.reserved_at, r.claimed_at, r.completed_at
        FROM public.recovery_plans p LEFT JOIN public.recovery_reservations r USING (plan_id)
        WHERE p.incident_id = :iid ORDER BY p.created_at, p.plan_id
    """, iid=incident_id)


def diagnosis_for_run(db: Session, params: dict[str, Any]) -> dict[str, Any] | None:
    return row(db, """
        SELECT diagnostic_id,
               verified_facts = CAST(:facts AS jsonb)
               AND hypotheses = CAST(:hypotheses AS jsonb)
               AND unknowns = CAST(:unknowns AS jsonb)
               AND affected_features IS NOT DISTINCT FROM CAST(:affected AS text[])
               AND evidence_refs = CAST(:refs AS text[]) AS same_content
        FROM public.incident_diagnostics
        WHERE incident_id = :iid AND agent_run_id = :run
        ORDER BY created_at, diagnostic_id LIMIT 1
    """, **params)


def add_diagnosis(db: Session, params: dict[str, Any]) -> None:
    db.execute(text("""
        INSERT INTO public.incident_diagnostics
            (diagnostic_id, incident_id, agent_run_id, verified_facts, hypotheses, unknowns,
             affected_features, evidence_refs)
        VALUES (:did, :iid, :run, CAST(:facts AS jsonb), CAST(:hypotheses AS jsonb),
                CAST(:unknowns AS jsonb), :affected, :refs)
    """), params)


def agent_run_matches(db: Session, incident_id: str, run_id: str, agent_name: str) -> bool:
    return db.scalar(text("""
        SELECT EXISTS (SELECT 1 FROM public.agent_runs WHERE agent_run_id = :run AND incident_id = :iid
          AND agent_name = :name AND status = 'ok' AND ended_at IS NOT NULL)
    """), dict(run=run_id, iid=incident_id, name=agent_name))


def agent_run_for_start(db: Session, incident_id: str, agent_name: str, started_at: datetime) -> dict | None:
    return row(db, """
        SELECT agent_run_id, incident_id, agent_name, status, started_at, ended_at
        FROM public.agent_runs
        WHERE incident_id = :iid AND agent_name = :name AND started_at = :started
        ORDER BY created_at, agent_run_id LIMIT 1
    """, iid=incident_id, name=agent_name, started=started_at)


def add_agent_run(db: Session, params: dict[str, Any]) -> dict:
    inserted = row(db, """
        INSERT INTO public.agent_runs
            (agent_run_id, incident_id, agent_name, status, started_at, ended_at,
             model, prompt_version, tokens_in, tokens_out, cost_usd)
        VALUES (:agent_run_id, :incident_id, :agent_name, :status, :started_at, :ended_at,
                :model, :prompt_version, :tokens_in, :tokens_out, :cost_usd)
        ON CONFLICT (agent_run_id) DO NOTHING
        RETURNING agent_run_id, incident_id, agent_name, status, started_at, ended_at
    """, **params)
    if inserted is not None:
        return inserted
    return row(db, """
        SELECT agent_run_id, incident_id, agent_name, status, started_at, ended_at
        FROM public.agent_runs WHERE agent_run_id = :run
    """, run=params["agent_run_id"])


def latest_validation(db: Session, incident_id: str) -> str | None:
    return db.scalar(text("""
        SELECT ref_id FROM public.incident_events
        WHERE incident_id = :iid AND to_status = 'validating' AND note = 'validated'
        ORDER BY event_id DESC LIMIT 1
    """), {"iid": incident_id})
