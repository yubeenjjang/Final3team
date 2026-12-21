"""Manual, opt-in weather comparison. Never runs on import or without --execute-live.

Uses the unchanged Festival runner and prompt. Only public weather reads are
allowed. No raw answers, prompts, keys, or API addresses enter the output.
"""

import argparse
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
from time import perf_counter
from types import SimpleNamespace
from unittest.mock import patch

import httpx2

from agents import festival_agent
from agents.mcp_tools.trial_limits import TrialLimits, TrialStopped
from agents.tools import FESTIVAL_TOOLS, ToolExecutor


def checked_weather(result, festival_id, *, now=None):
    """Validate the current observation, not merely the HTTP/tool envelope.

    Match the weather service's two-hour freshness rule. An unavailable
    optional forecast does not invalidate an otherwise usable observation.
    """
    if (not isinstance(result, dict) or result.get("ok") is not True
            or result.get("is_mock") is not False):
        raise TrialStopped("weather_failed_or_not_confirmed_real")
    body = result.get("data")
    if (not isinstance(body, dict) or body.get("festival_id") != festival_id
            or body.get("is_mock") is not False or body.get("status") != "ok"
            or body.get("source") != "kma" or body.get("error") is not None):
        raise TrialStopped("weather_observation_unusable")
    observation = body.get("data")
    if not isinstance(observation, dict):
        raise TrialStopped("weather_observation_missing")

    def timestamp(value):
        if not isinstance(value, str):
            raise TrialStopped("weather_timestamp_invalid")
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            raise TrialStopped("weather_timestamp_invalid") from None
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise TrialStopped("weather_timestamp_invalid")
        return parsed.astimezone(timezone.utc)

    observed = timestamp(body.get("observed_at"))
    if observed != timestamp(observation.get("observed_at")):
        raise TrialStopped("weather_timestamp_mismatch")
    current = now if now is not None else datetime.now(timezone.utc)
    if not timedelta(0) <= current - observed <= timedelta(hours=2):
        raise TrialStopped("weather_observation_not_current")
    for key in ("temperature_c", "precipitation_mm"):
        value = observation.get(key)
        if type(value) not in (int, float) or not math.isfinite(value):
            raise TrialStopped("weather_measurement_invalid")
    if (observation["precipitation_mm"] < 0 or observation.get("precipitation_type") not in
            {"none", "rain", "rain_snow", "snow", "drizzle", "drizzle_snow", "snow_flurry"}):
        raise TrialStopped("weather_measurement_invalid")
    return {"festival_id": festival_id, "source": "kma", "status": "ok",
            "observed_at": observed.isoformat()}


def _post(payload):
    with httpx2.Client(timeout=15, follow_redirects=False, trust_env=False) as client:
        return client.post(
            "https://api.openai.com/v1/chat/completions", json=payload,
            headers={"Authorization": "Bearer " + os.environ["OPENAI_API_KEY"]},
        )


def _executor(arm, base):
    if arm == "http":
        return ToolExecutor(base, FESTIVAL_TOOLS)
    from agents.mcp_tools.client import McpFestivalExecutor
    return McpFestivalExecutor(base)


def compare(festival_id, *, post=_post, executor_factory=_executor):
    """Synchronous single-process trial; caller must arrange team approval first."""
    if not re.fullmatch(r"fst_[A-Za-z0-9]{6,26}", festival_id):
        raise ValueError("invalid_festival_id")
    model = os.environ.get("OPENAI_MODEL", "").strip()
    limits = TrialLimits(model)
    if not os.environ.get("OPENAI_API_KEY", "").strip():
        raise ValueError("missing_api_key")
    if os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/") != "https://api.openai.com/v1":
        raise ValueError("trial_requires_standard_model_endpoint")
    base = os.environ.get("ASSISTANT_INTERNAL_API_BASE", "").rstrip("/")
    if not base.startswith(("http://", "https://")):
        raise ValueError("missing_internal_api_base")
    rows, arms = [], []
    report = {"status": "running", "model_calls": rows, "arms": arms,
              "prompt_sha256": hashlib.sha256(festival_agent.SYSTEM_PROMPT.encode()).hexdigest(),
              "scope": "Festival runner only; not A06 queue or browser; single pair"}

    def complete(payload, *, preflight=False):
        limits.reserve_model(preflight=preflight)
        row = {"stage": "preflight" if preflight else "completion"}
        rows.append(row)
        start = perf_counter()
        try:
            # Limit payload size before sending; no prompt is persisted.
            if len(json.dumps(payload, ensure_ascii=False).encode()) > 24_000:
                raise TrialStopped("request_payload_too_large")
            response = post(payload)
            row["http_status"] = response.status_code
            response.raise_for_status()
            body = response.json()
            usage = body.get("usage") or {}
            limits.record_model(succeeded=True, input_tokens=usage.get("prompt_tokens"),
                                output_tokens=usage.get("completion_tokens"))
            actual_model = body.get("model")
            if not isinstance(actual_model, str) or not (actual_model == model or actual_model.startswith(model + "-")):
                raise TrialStopped("unexpected_returned_model")
            row.update(model=actual_model, input_tokens=usage["prompt_tokens"],
                       output_tokens=usage["completion_tokens"])
            message = body["choices"][0]["message"]
            if not isinstance(message, dict):
                raise TrialStopped("invalid_model_message")
            return message
        except Exception as error:
            limits.stopped = True
            row["error_type"] = type(error).__name__
            raise
        finally:
            row["elapsed_ms"] = round((perf_counter() - start) * 1000, 3)

    def completion(_client, _url, _headers, selected_model, messages, *, tools=True):
        if selected_model != model:
            raise TrialStopped("model_changed")
        payload = {"model": model, "store": False, "temperature": 0.2,
                   "max_tokens": 1000, "messages": messages}
        if tools:
            payload.update(tools=festival_agent.TOOL_DEFINITIONS, tool_choice="auto", parallel_tool_calls=False)
        return complete(payload)

    try:
        preflight = complete({"model": model, "store": False, "max_tokens": 8,
                              "messages": [{"role": "user", "content": "Reply OK."}]}, preflight=True)
        if not isinstance(preflight.get("content"), str) or not preflight["content"].strip():
            raise TrialStopped("empty_preflight")
        for arm in ("http", "mcp"):
            arm_row = {"transport": arm, "weather_calls": 0}
            arms.append(arm_row)

            class WeatherOnly:
                crowd_demo_scenario = None

                def execute(self, name, args, **kwargs):
                    if (name != "get_weather" or args != {"festival_id": festival_id}
                            or arm_row["weather_calls"] != 0):
                        raise TrialStopped("unexpected_tool_request")
                    limits.reserve_weather()
                    arm_row["weather_calls"] += 1
                    start = perf_counter()
                    result = executor_factory(arm, base).execute(name, args, **kwargs)
                    arm_row["tool_elapsed_ms"] = round((perf_counter() - start) * 1000, 3)
                    try:
                        arm_row["weather_evidence"] = checked_weather(result, festival_id)
                    except TrialStopped as error:
                        arm_row["weather_validation"] = str(error)
                        raise
                    arm_row["weather_sha256"] = hashlib.sha256(
                        json.dumps(result.get("data"), sort_keys=True, ensure_ascii=False).encode()).hexdigest()
                    return result

            job = SimpleNamespace(query=SimpleNamespace(
                message="선택한 축제의 현재 날씨를 조회해서 알려 주세요.",
                reference_date=date.today().isoformat(), request_id="req_mcplive001",
                context=SimpleNamespace(festival_id=festival_id, route_request_id=None)), history=())
            start = perf_counter()
            with patch.object(festival_agent, "_completion", completion):
                result = festival_agent.run(job, lambda _: None,
                                            tool_executor_factory=lambda *_a, **_k: WeatherOnly())
            if arm_row["weather_calls"] != 1 or not result.get("answer"):
                raise TrialStopped("weather_answer_not_completed")
            arm_row["answer_sha256"] = hashlib.sha256(result["answer"].encode()).hexdigest()
            arm_row["elapsed_ms"] = round((perf_counter() - start) * 1000, 3)
        report["status"] = "completed"
        report["same_weather_snapshot"] = arms[0]["weather_sha256"] == arms[1]["weather_sha256"]
    except Exception as error:
        report.update(status="stopped", error_type=type(error).__name__)
    report.update(model_attempts=limits.model_attempts, weather_attempts=limits.weather_attempts,
                  input_tokens=limits.input_tokens, output_tokens=limits.output_tokens,
                  estimated_usd=str(limits.estimated_usd))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--festival-id", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--execute-live", action="store_true")
    args = parser.parse_args()
    if not args.execute_live:
        parser.error("Live execution is disabled; arrange team conditions before --execute-live")
    result = compare(args.festival_id)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": result["status"], "model_attempts": result["model_attempts"]}))
    return 0 if result["status"] == "completed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
