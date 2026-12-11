"""DB-backed A06 dispatch. Claims carry identifiers only, even on retries."""

import json
import os
from dataclasses import dataclass
from typing import Protocol

from sqlalchemy import text

from api.jobs.assistant_runner import AgentResult, RunInput
from api.repositories.assistant import register, transaction
from api.schemas.assistant import AssistantRequest
from api.services import assistant
from api.services.assistant_destination import delete_destination, load_destination
from agents.conversation_memory import ConversationMemoryStore, advance_memory, resolve_festival_id

ATTEMPT_SECONDS = 30
RETRY_SECONDS = 5
MAX_ATTEMPTS = 2
TOTAL_SECONDS = ATTEMPT_SECONDS * MAX_ATTEMPTS + RETRY_SECONDS
STALLED_SECONDS = 70


@dataclass(frozen=True)
class Claim:
    run_id: str
    attempt: int
    seconds_left: float


class AssistantQueue(Protocol):
    def enqueue(self, query: AssistantRequest, body: object, access: assistant.RunAccess) -> dict[str, object]: ...
    def claim(self) -> Claim | None: ...
    def load(self, claim: Claim) -> RunInput | None: ...
    def step(self, claim: Claim, node: str) -> None: ...
    def finish(self, claim: Claim, result: AgentResult, *, retry: bool = False) -> None: ...
    def maintain(self) -> None: ...


_ACTIVE_CLAIM = """
    run_id = :run_id AND run_status = 'running' AND attempt = :attempt AND purged_at IS NULL
"""


def _claim_params(claim: Claim) -> dict:
    return {"run_id": claim.run_id, "attempt": claim.attempt, "total": TOTAL_SECONDS}


def _save_agent_selection(row, result: AgentResult) -> None:
    """Carry a verified name search to Redis while the completed DB row is locked."""
    if (row is None or row["run_status"] != "succeeded" or not row["conversation_id"]
            or (row["execution_context"] or {}).get("festival_id")
            or not result.selected_festival_id or result.is_mock
            or not any(tool.tool == "search_festivals" and tool.ok for tool in result.used_tools)):
        return
    redis_url = os.environ.get("REDIS_URL")
    if not redis_url:
        return
    from redis import Redis
    from redis.exceptions import RedisError

    client = None
    try:
        client = Redis.from_url(redis_url, socket_connect_timeout=1, socket_timeout=1)
        store = ConversationMemoryStore(client)
        previous = store.load(row["conversation_id"])
        store.save(row["conversation_id"], advance_memory(
            previous, festival_id=result.selected_festival_id))
    except (RedisError, ValueError, TypeError, json.JSONDecodeError):
        # The answer remains valid when the optional conversation cache is down.
        pass
    finally:
        if client is not None:
            client.close()


class PostgresAssistantQueue:
    def enqueue(self, query: AssistantRequest, body: object, access: assistant.RunAccess) -> dict[str, object]:
        # A queued assistant_runs insert records the job and makes it claimable in the same commit.
        return register(query, body, access)

    def claim(self) -> Claim | None:
        with transaction() as db:
            row = db.execute(text("""
                WITH due AS (
                    SELECT current_run.run_id
                      FROM public.assistant_runs AS current_run
                     WHERE current_run.run_kind = 'chat' AND current_run.purged_at IS NULL
                       AND current_run.attempt < :max_attempts
                       AND current_run.run_status IN ('queued', 'retrying')
                       AND current_run.next_attempt_at <= now()
                       AND (current_run.started_at IS NULL OR current_run.started_at + make_interval(secs => :total) > now())
                       AND NOT EXISTS (
                           SELECT 1 FROM public.assistant_runs AS earlier
                           WHERE earlier.conversation_id = current_run.conversation_id
                             AND earlier.run_kind = 'chat' AND earlier.purged_at IS NULL
                             AND earlier.run_status IN ('queued', 'retrying', 'running')
                             AND (earlier.queued_at, earlier.run_id)
                                 < (current_run.queued_at, current_run.run_id)
                       )
                     ORDER BY current_run.next_attempt_at, current_run.run_id
                     LIMIT 1 FOR UPDATE SKIP LOCKED
                )
                UPDATE public.assistant_runs AS runs
                   SET run_status = 'running', attempt = runs.attempt + 1,
                       started_at = COALESCE(runs.started_at, clock_timestamp())
                  FROM due WHERE runs.run_id = due.run_id
                 RETURNING runs.run_id, runs.attempt,
                    EXTRACT(epoch FROM (runs.started_at + make_interval(secs => :total) - clock_timestamp()))
            """), {"max_attempts": MAX_ATTEMPTS, "total": TOTAL_SECONDS}).one_or_none()
        return Claim(row[0], row[1], float(row[2])) if row else None

    def load(self, claim: Claim) -> RunInput | None:
        with transaction() as db:
            row = db.execute(text(f"""
                SELECT request_id, conversation_id, message, execution_context, queued_at
                  FROM public.assistant_runs WHERE {_ACTIVE_CLAIM}
            """), _claim_params(claim)).mappings().one_or_none()
            history_rows = [] if row is None else db.execute(text("""
                SELECT message, answer
                  FROM public.assistant_runs
                 WHERE conversation_id = :conversation_id
                   AND run_id <> :run_id
                   AND run_status = 'succeeded'
                   AND purged_at IS NULL
                   AND message IS NOT NULL
                   AND answer IS NOT NULL
                 ORDER BY queued_at DESC, run_id DESC
                 LIMIT 8
            """), {
                "conversation_id": row["conversation_id"], "run_id": claim.run_id,
            }).mappings().all()
        if row is None:
            return None
        context = dict(row["execution_context"] or {})
        reference_date = context.pop("reference_date", None)
        if claim.attempt > 1:
            from api.services.assistant_internal import registered_return_id

            route_id = registered_return_id(claim.run_id)
            if route_id is not None:
                context["route_request_id"] = route_id
        history = tuple(
            (assistant.mask_private_text(item["message"])[:500],
             assistant.mask_private_text(item["answer"])[:4_000])
            for item in reversed(history_rows)
        )
        # This run was registered only after A06 checked conversation ownership.
        # Redis is optional; an unavailable cache never replaces an explicit selection.
        redis_url = os.environ.get("REDIS_URL")
        if redis_url and row["conversation_id"]:
            from redis import Redis
            from redis.exceptions import RedisError

            client = None
            try:
                client = Redis.from_url(redis_url, socket_connect_timeout=1, socket_timeout=1)
                selected = resolve_festival_id(
                    ConversationMemoryStore(client), row["conversation_id"],
                    context.get("festival_id"), save_selection=claim.attempt == 1,
                )
                if selected is not None:
                    context["festival_id"] = selected
            except (RedisError, ValueError, TypeError, json.JSONDecodeError):
                pass
            finally:
                if client is not None:
                    client.close()
        destination = load_destination(claim.run_id)
        if destination is not None:
            context["destination"] = destination
        return RunInput(claim.run_id, AssistantRequest(
            request_id=row["request_id"], conversation_id=row["conversation_id"],
            message=assistant.mask_private_text(row["message"])[:500], context=context,
            reference_date=reference_date or row["queued_at"].astimezone(assistant.KST).date().isoformat(),
        ), history)

    def step(self, claim: Claim, node: str) -> None:
        if node not in assistant.NODES:
            return
        with transaction() as db:
            db.execute(text(f"""
                SELECT pg_notify(:channel, :payload)
                FROM public.assistant_runs WHERE {_ACTIVE_CLAIM}
                  AND started_at + make_interval(secs => :total) > clock_timestamp()
            """), {
                **_claim_params(claim), "channel": assistant.notify_channel(claim.run_id), "payload": node,
            })

    def finish(self, claim: Claim, result: AgentResult, *, retry: bool = False) -> None:
        with transaction() as db:
            if retry and claim.attempt < MAX_ATTEMPTS:
                rescheduled = db.execute(text(f"""
                    UPDATE public.assistant_runs SET run_status = 'retrying',
                        next_attempt_at = clock_timestamp() + make_interval(secs => :delay)
                    WHERE {_ACTIVE_CLAIM}
                      AND started_at + make_interval(secs => :total)
                          > clock_timestamp() + make_interval(secs => :delay)
                """), {**_claim_params(claim), "delay": RETRY_SECONDS}).rowcount
                if rescheduled:
                    return

            route_id = route_status = None
            route_row = db.execute(text("""
                SELECT r.route_request_id, r.status FROM public.route_requests r
                JOIN public.assistant_runs a ON a.run_id = :run_id
                WHERE r.direction = 'return'
                  AND (
                      (r.run_id = a.run_id AND r.request_body_hash IS NOT NULL)
                      OR (r.route_request_id = :route_id AND
                          (r.run_id = a.run_id OR r.route_request_id = a.execution_context->>'route_request_id'))
                  )
                ORDER BY (r.run_id IS NOT DISTINCT FROM a.run_id) DESC, r.submitted_at, r.route_request_id
                LIMIT 1 FOR KEY SHARE OF r
            """), {"run_id": claim.run_id, "route_id": result.route_request_id}).one_or_none()
            if route_row is not None:
                route_id, route_status = route_row
            route_output = route_id or result.route_request_id or any(
                tool.tool in assistant.ROUTE_TOOLS for tool in result.used_tools
            )
            answer = result.answer
            if answer and route_output:
                answer = (
                    assistant.ROUTE_PENDING_ANSWER if route_status in ("queued", "processing")
                    else assistant.ROUTE_CHECK_ANSWER
                )
            error = result.error_code or (None if answer else assistant.FAILURE_CODE)
            # Respect cancellation/deletion and never let a late attempt replace the terminal state.
            completed = db.execute(text(f"""
                WITH stamp AS (SELECT clock_timestamp() AS at)
                UPDATE public.assistant_runs SET
                    run_status = CASE WHEN CAST(:error AS text) IS NULL AND stamp.at <= started_at + make_interval(secs => :total)
                                      THEN 'succeeded' ELSE 'failed' END,
                    answer = CASE WHEN CAST(:error AS text) IS NULL AND stamp.at <= started_at + make_interval(secs => :total)
                                  THEN :answer END,
                    route_request_id = :route_id,
                    error_code = CASE WHEN stamp.at > started_at + make_interval(secs => :total)
                                      THEN :failed_code ELSE :error END,
                    error_retryable = :retryable OR stamp.at > started_at + make_interval(secs => :total),
                    used_tools = CAST(:tools AS jsonb), evidence = CAST(:evidence AS jsonb),
                    is_mock = :is_mock, ended_at = stamp.at
                FROM stamp WHERE {_ACTIVE_CLAIM}
                RETURNING conversation_id, execution_context, run_status
            """), {
                **_claim_params(claim), "error": error, "failed_code": assistant.FAILURE_CODE,
                "answer": assistant.mask_private_text(answer) if answer and not error else None,
                "route_id": route_id, "retryable": result.retryable or retry, "is_mock": result.is_mock,
                "tools": json.dumps([tool.model_dump() for tool in result.used_tools]),
                "evidence": json.dumps([item.model_dump(mode="json", exclude_none=True) for item in result.evidence]) if not error else "[]",
            }).mappings().one_or_none()
            if not error and answer:
                _save_agent_selection(completed, result)
        if completed is not None:
            delete_destination(claim.run_id)

    def maintain(self) -> None:
        with transaction() as db:
            expired_ids = db.execute(text("""
                WITH expired AS (
                    SELECT run_id FROM public.assistant_runs
                     WHERE run_kind = 'chat' AND (
                         (run_status = 'running' AND started_at < now() - make_interval(secs => :stalled))
                         OR (run_status = 'retrying' AND started_at <= now() - make_interval(secs => :total))
                     )
                     LIMIT 100 FOR UPDATE SKIP LOCKED
                )
                UPDATE public.assistant_runs AS a
                   SET run_status = 'failed', error_code = :code, error_retryable = true, ended_at = now()
                  FROM expired WHERE a.run_id = expired.run_id
                RETURNING a.run_id
            """), {"stalled": STALLED_SECONDS, "total": TOTAL_SECONDS, "code": assistant.FAILURE_CODE}).scalars().all()
        for run_id in expired_ids:
            delete_destination(run_id)

    def purge(self) -> int:
        with transaction() as db:
            return db.execute(text("""
                WITH expired AS (
                    SELECT run_id FROM public.assistant_runs
                     WHERE purged_at IS NULL AND queued_at <= now() - interval '30 days'
                     ORDER BY queued_at, run_id
                     LIMIT 1000 FOR UPDATE SKIP LOCKED
                )
                UPDATE public.assistant_runs AS a
                   SET message = NULL, answer = NULL, result = NULL, purged_at = now()
                  FROM expired WHERE a.run_id = expired.run_id
            """)).rowcount
