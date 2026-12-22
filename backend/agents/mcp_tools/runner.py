"""Opt-in A06 Festival entrypoint; leaves scoped route credentials at the API."""

from __future__ import annotations

from typing import Any, Mapping

from agents import festival_agent
from agents.mcp_tools import READ_ONLY_TOOLS
from agents.mcp_tools.client import McpFestivalExecutor
from agents.tools import FESTIVAL_TOOLS, ToolExecutor


class McpReadRoutingExecutor:
    """Three public reads via MCP; other Festival tools keep their HTTP path.

    Dispatch is based on a static tool list, never on a failed MCP result.
    Instances belong to one worker execution and cannot execute Route tools.
    """

    def __init__(self, base_url: str, allowed_tools: frozenset[str], *,
                 timeout_s: float = 5.0, crowd_demo_scenario: str | None = None):
        if allowed_tools != FESTIVAL_TOOLS:
            raise ValueError("MCP 분기는 Festival 조회 도구만 지원합니다")
        if crowd_demo_scenario is not None:
            raise ValueError("혼잡 재조회 시연과 MCP 조회를 함께 설정할 수 없습니다")
        self.crowd_demo_scenario = None
        self._direct = ToolExecutor(base_url, allowed_tools, timeout_s=timeout_s)
        self._mcp = McpFestivalExecutor(base_url, api_timeout_s=timeout_s)

    def execute(self, name: str, args: Mapping[str, Any], *,
                trace_id: str | None = None, operation_id: str | None = None) -> dict[str, Any]:
        if name in READ_ONLY_TOOLS:
            return self._mcp.execute(name, args, trace_id=trace_id, operation_id=operation_id)
        return self._direct.execute(name, args, trace_id=trace_id, operation_id=operation_id)


def run(job, step):
    """Set ASSISTANT_FESTIVAL_RUNNER=agents.mcp_tools.runner:run to opt in."""
    return festival_agent.run(job, step, tool_executor_factory=McpReadRoutingExecutor)
