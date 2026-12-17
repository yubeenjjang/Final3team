"""Opt-in metadata recorder for isolated Healing model trials, not billing."""

from contextlib import contextmanager
from copy import deepcopy
import io
import json
import re
from threading import Lock
import time
from urllib.error import HTTPError


class ModelCallLimitExceeded(RuntimeError):
    pass


class HealingUsageRecorder:
    """Inject as urlopen into existing judges; never retain prompts or answers.

    Limits HTTP attempts, including retries. Token figures come from provider
    response metadata; missing usage is unknown, not zero. No cost estimate.
    """

    def __init__(self, opener, *, max_calls=8, clock=time.monotonic):
        if isinstance(max_calls, bool) or not isinstance(max_calls, int) or max_calls < 1:
            raise ValueError("max_calls must be a positive integer")
        self._opener, self._clock, self._max_calls = opener, clock, max_calls
        self._attempts = []
        self._lock = Lock()

    @contextmanager
    def __call__(self, request, *, timeout):
        payload = json.loads(request.data)
        stage = payload["text"]["format"]["name"]
        if stage not in {"route_incident_diagnosis", "route_incident_recovery"}:
            raise ValueError("unsupported healing stage")
        row = {"stage": stage, "status": "started", "http_status": None,
               "http_elapsed_seconds": None, "model": None,
               "input_tokens": None, "output_tokens": None, "total_tokens": None}
        with self._lock:
            if len(self._attempts) >= self._max_calls:
                raise ModelCallLimitExceeded("healing trial HTTP call limit reached")
            self._attempts.append(row)
        started = self._clock()
        try:
            with self._opener(request, timeout=timeout) as response:
                raw = response.read()
        except HTTPError as error:
            row.update(status="http_error", http_status=error.code)
            raise
        except Exception:
            row["status"] = "transport_error"
            raise
        else:
            row["status"] = "response_received"
            try:
                body = json.loads(raw)
            except (ValueError, UnicodeError):
                body = None
                row["status"] = "invalid_json"
            if isinstance(body, dict):
                model = body.get("model")
                if isinstance(model, str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,120}", model):
                    row["model"] = model
                usage = body.get("usage")
                if isinstance(usage, dict):
                    for key in ("input_tokens", "output_tokens", "total_tokens"):
                        value = usage.get(key)
                        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                            row[key] = value
        finally:
            row["http_elapsed_seconds"] = round(max(0.0, self._clock() - started), 6)
        # The existing model parser still validates status, schema and evidence.
        with io.BytesIO(raw) as replay:
            yield replay

    def summary(self):
        with self._lock:
            rows = deepcopy(self._attempts)
        tokens = {
            key: (sum(row[key] for row in rows) if rows and all(row[key] is not None for row in rows) else None)
            for key in ("input_tokens", "output_tokens", "total_tokens")
        }
        return {"http_calls": len(rows), "max_http_calls": self._max_calls,
                "http_elapsed_seconds": sum(row["http_elapsed_seconds"] or 0 for row in rows),
                "tokens": tokens, "attempts": rows, "cost_usd": None}
