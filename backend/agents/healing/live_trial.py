"""Opt-in, bounded real-model transport for an isolated Healing verification.

No prompts, answers, credentials or request headers are written to the ledger.
Use only with a disposable database, Redis and the W106 mock providers.
"""
from __future__ import annotations

import io
import json
import threading
import time
from pathlib import Path
from urllib import request


class TrialStopped(BaseException):
    """Stop the trial instead of turning a transport failure into a B1 fallback."""


class BoundedModelTransport:
    def __init__(self, ledger: Path, *, opener=None):
        self.ledger = ledger
        self.opener = opener or request.build_opener(
            request.ProxyHandler({}), _NoRedirect()
        ).open
        self.calls = []
        self.lock = threading.Lock()
        self.reserved_usd = 0.0
        self.stopped = None
        if ledger.exists():
            previous = json.loads(ledger.read_text(encoding="utf-8"))
            if previous.get("max_calls") != 10 or previous.get("budget_usd") != 0.02:
                raise ValueError("trial_ledger_limits_changed")
            self.calls = previous["calls"]
            self.reserved_usd = previous["reserved_or_used_usd"]
            self.stopped = previous.get("stopped")
        self._save()

    def _save(self):
        data = {"model": "gpt-4o-mini", "max_calls": 10, "budget_usd": 0.02,
                "input_usd_per_million": 0.15, "output_usd_per_million": 0.60,
                "reserved_or_used_usd": self.reserved_usd,
                "stopped": self.stopped, "calls": self.calls}
        self.ledger.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def stop(self, reason):
        self.stopped = reason
        self._save()
        raise TrialStopped(reason)

    def __call__(self, req, timeout=None):
        # The lock covers both reservation and request: simultaneous judgments
        # cannot race the single total budget, including preflight and retries.
        with self.lock:
            if self.stopped:
                raise TrialStopped(self.stopped)
            if req.full_url != "https://api.openai.com/v1/responses":
                self.stop("unexpected_endpoint")
            payload = json.loads(req.data)
            if payload.get("model") != "gpt-4o-mini" or payload.get("store") is not False:
                self.stop("unexpected_model_or_storage")
            output_limit = payload.get("max_output_tokens")
            if type(output_limit) is not int or not 1 <= output_limit <= 350:
                self.stop("invalid_output_limit")
            if len(self.calls) >= 10:
                self.stop("call_limit")
            # Reserve using payload UTF-8 bytes + a generous protocol allowance,
            # not a token estimate from character count. Unknown usage remains
            # reserved and aborts the trial; it is never counted as free.
            reserve = ((len(req.data) + 4096) * 0.15 + output_limit * 0.60) / 1_000_000
            if self.reserved_usd + reserve >= 0.02:
                self.stop("budget_reservation_limit")
            self.reserved_usd += reserve
            entry = {"ordinal": len(self.calls) + 1,
                     "stage": payload.get("text", {}).get("format", {}).get("name", "preflight"),
                     "started_unix": time.time(), "reserved_usd": reserve}
            self.calls.append(entry)
            self._save()  # Count the outgoing attempt before making any connection.
            started = time.monotonic()
            try:
                with self.opener(req, timeout=min(timeout or 8, 8)) as response:
                    raw = response.read()
                body = json.loads(raw)
                usage = body.get("usage") or {}
                input_tokens, output_tokens = usage.get("input_tokens"), usage.get("output_tokens")
                if (type(input_tokens) is not int or input_tokens < 0 or
                        type(output_tokens) is not int or output_tokens < 0):
                    self.stop("missing_usage")
                actual = (input_tokens * 0.15 + output_tokens * 0.60) / 1_000_000
                entry.update(model=body.get("model"), status=body.get("status"),
                             usage=usage, cost_usd=actual)
                self.reserved_usd += actual - reserve
                if self.reserved_usd >= 0.02:
                    self.stop("cost_limit")
                if body.get("status") != "completed":
                    self.stop("model_not_completed")
                return io.BytesIO(raw)
            except TrialStopped:
                raise
            except Exception as exc:
                entry.update(error=type(exc).__name__, http_status=getattr(exc, "code", None))
                self.stop("model_transport_error")
            finally:
                entry["seconds"] = round(time.monotonic() - started, 3)
                self._save()


class _NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("redirect_disallowed")


def main():
    import asyncio
    import functools
    import logging
    import os
    from api.jobs import healing_worker as worker

    if os.environ.get("NOL_HEALING_LIVE_TRIAL") != "isolated-approved":
        raise RuntimeError("Explicit isolated trial opt-in required")
    if os.environ.get("APP_ENV") != "local" or os.environ.get("OPENAI_MODEL") != "gpt-4o-mini":
        raise RuntimeError("Local environment and explicit model required")
    transport = BoundedModelTransport(Path(os.environ["HEALING_TRIAL_LEDGER"]))
    key = os.environ["OPENAI_API_KEY"]
    payload = {"model": "gpt-4o-mini", "store": False, "input": "Reply OK.", "max_output_tokens": 16}
    req = request.Request("https://api.openai.com/v1/responses", data=json.dumps(payload).encode(),
                          headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
    with transport(req, timeout=8):
        pass
    print("LIVE_TRIAL_PREFLIGHT_OK", flush=True)
    for name in ("generate_diagnosis", "generate_recovery"):
        original = functools.partial(getattr(worker, name), urlopen=transport)

        def checked(*args, _original=original, **kwargs):
            try:
                return _original(*args, **kwargs)
            except Exception:
                transport.stop("model_judgment_invalid")

        setattr(worker, name, checked)
    logging.basicConfig(level=logging.INFO)
    asyncio.run(worker.run_worker_forever())


if __name__ == "__main__":
    main()
