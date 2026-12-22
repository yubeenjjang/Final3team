"""Synchronous Agent boundary over an actual MCP stdio client session.

Configuration is server-owned. No prompts, destinations, route tokens or
administrative tools cross this boundary. Each call owns its child process.
"""

from __future__ import annotations

import asyncio
import math
import os
from pathlib import Path
import re
import sys
from typing import Any, Mapping

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from agents.mcp_tools import READ_ONLY_TOOLS
from agents.tools import ToolExecutor


class McpFestivalExecutor:
    def __init__(self, api_base_url: str, *, timeout_s: float = 10.0,
                 api_timeout_s: float = 5.0) -> None:
        if not api_base_url.startswith(("http://", "https://")):
            raise ValueError("API 주소는 http 또는 https여야 합니다")
        if (not math.isfinite(timeout_s) or not 0 < timeout_s <= 60
                or not math.isfinite(api_timeout_s) or not 0 < api_timeout_s <= 30):
            raise ValueError("MCP 시간 제한이 올바르지 않습니다")
        self.timeout_s = timeout_s
        self.parameters = StdioServerParameters(
            command=sys.executable,
            args=["-m", "agents.mcp_tools.server", "--api-base-url", api_base_url,
                  "--api-timeout", str(api_timeout_s)],
            env={"PYTHONPATH": str(Path(__file__).resolve().parents[2])},
        )

    def execute(self, name: str, args: Mapping[str, Any], *,
                trace_id: str | None = None, operation_id: str | None = None) -> dict[str, Any]:
        if name not in READ_ONLY_TOOLS:
            return ToolExecutor._failure("TOOL_NOT_ALLOWED", "허용되지 않은 도구입니다")
        if (not isinstance(args, Mapping) or set(args) != {"festival_id"}
                or not isinstance(args["festival_id"], str)
                or not re.fullmatch(r"fst_[0-9A-Za-z]{6,26}", args["festival_id"])
                or (trace_id is not None and (not isinstance(trace_id, str)
                    or not re.fullmatch(r"req_[A-Za-z0-9]{6,26}", trace_id)))):
            return ToolExecutor._failure("VALIDATION_ERROR", "축제 조회 인자가 올바르지 않습니다")
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            pass
        else:
            return ToolExecutor._failure("MCP_SYNC_CONTEXT_REQUIRED", "동기 Agent 실행 문맥이 필요합니다")
        try:
            return asyncio.run(self._bounded_call(name, args["festival_id"], trace_id))
        except TimeoutError:
            return ToolExecutor._failure("TOOL_TIMEOUT", "도구 연결 시간이 초과됐습니다", retryable=True)
        except Exception:
            return ToolExecutor._failure("TOOL_UNAVAILABLE", "축제 정보를 조회할 수 없습니다")

    async def _bounded_call(self, name: str, festival_id: str, trace_id: str | None) -> dict[str, Any]:
        return await asyncio.wait_for(self._call(name, festival_id, trace_id), self.timeout_s)

    async def _call(self, name: str, festival_id: str, trace_id: str | None) -> dict[str, Any]:
        arguments = {"festival_id": festival_id}
        if trace_id is not None:
            arguments["trace_id"] = trace_id
        # SDK stderr may contain upstream exception details; never persist it.
        with open(os.devnull, "w") as errors:
            async with stdio_client(self.parameters, errlog=errors) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    result = await session.call_tool(name, arguments)
        body = result.structuredContent
        if (result.isError or not isinstance(body, dict) or type(body.get("ok")) is not bool
                or (body["ok"] and not isinstance(body.get("data"), dict))
                or (not body["ok"] and not isinstance(body.get("error"), dict))):
            return ToolExecutor._failure("TOOL_INVALID_RESPONSE", "도구 응답 형식이 올바르지 않습니다")
        return body
