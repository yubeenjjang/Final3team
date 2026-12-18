"""A06 adapter with server-owned authorized tools and existing RAG priority."""

from agents.conversation_memory import ConversationMemory
from dataclasses import replace

from agents.rag.assistant_chat import run_with_knowledge
from agents.user_handoff import (
    classify_a06_message, departure_festival_name, prepare_user_handoff, run_user_handoff,
)
from agents.user_handoff import prepare_user_handoff
from agents.roles.supervisor import SupervisorRequest
from api.jobs.assistant_runner import AgentResult


class SupervisorWorkerRunner:
    """Caller supplies a scoped Supervisor; this adapter never creates credentials.

    The existing runner handles ordinary Festival questions. Route context must
    have been authorized by the server before the job reaches this boundary.
    """

    def __init__(self, supervisor, festival, *, destination_for=None, find_departure=None):
        self.supervisor = supervisor
        self.festival = festival
        self.destination_for = destination_for
        self.find_departure = find_departure

    def run(self, job, step):
        return run_with_knowledge(job, step, _Dispatch(self))

    def _dispatch(self, job, step):
        context = job.query.context
        lane = classify_a06_message(job.query.message,
                                    route_request_id=context.route_request_id)
        if lane == "clarify":
            return AgentResult(answer="확인할 내용을 한 가지씩 말씀해 주세요.")
        memory = ConversationMemory(festival_id=context.festival_id)
        intent = prepare_user_handoff(job.query.message, memory,
                                      route_request_id=context.route_request_id)
        # Preserve the existing Festival runner's search filters and evidence.
        if lane != "supervisor" or intent is None or intent.intent not in {"route", "route_status"}:
            return self.festival.run(job, step)
        step("supervisor")
        if context.route_request_id:
            result = self.supervisor.run(
                SupervisorRequest("route_status", route_request_id=context.route_request_id),
                ConversationMemory(festival_id=context.festival_id),
            )
            return AgentResult(answer=result.answer, route_request_id=result.route_request_id)
        try:
            destination = (self.destination_for(job) if self.destination_for
                           else getattr(context, "destination", None))
            if destination is not None and hasattr(destination, "model_dump"):
                destination = destination.model_dump(exclude_none=True)
        except Exception:
            return AgentResult(answer="목적지 정보를 확인할 수 없습니다. 잠시 뒤 다시 시도해 주세요.",
                               error_code="DESTINATION_UNAVAILABLE", retryable=True)
        if destination and self.find_departure:
            name = departure_festival_name(job.query.message)
            festival_id = self.find_departure(name) if name else None
            if name and festival_id is None:
                return AgentResult(answer="출발할 축제를 하나로 확인하지 못했어요. 축제를 선택해 주세요.")
            if festival_id:
                request = prepare_user_handoff(job.query.message, memory, destination=destination)
                if request is not None:
                    result = self.supervisor.run(replace(request, festival_id=festival_id), memory)
                    return AgentResult(answer=result.answer, route_request_id=result.route_request_id,
                                       selected_festival_id=result.memory.festival_id)
        result = run_user_handoff(
            self.supervisor, job.query.message,
            ConversationMemory(festival_id=context.festival_id),
            destination=destination, route_request_id=context.route_request_id,
        )
        return AgentResult(answer=result.answer, route_request_id=result.route_request_id)


class _Dispatch:
    def __init__(self, owner):
        self.owner = owner

    def run(self, job, step):
        return self.owner._dispatch(job, step)
