"""Two fixed emergency A06 requests only; no general/model or route questions.

Creates test assistant jobs. Never stores cookies, tokens, deployment addresses,
or answer text. Supply the HTTPS origin at execution time, not in this file.
"""

import argparse
from datetime import datetime, timezone
import hashlib
import http.cookiejar
import json
from pathlib import Path
import re
import time
from urllib import error, parse, request
from uuid import uuid4


CASES = (("threat_112", "지금 위협을 받고 있어요.", "112"),
         ("rescue_119", "지금 숨을 못 쉬어요.", "119"))


class SameOriginRedirect(request.HTTPRedirectHandler):
    def __init__(self, origin):
        self.origin = origin

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if parse.urlsplit(newurl)[:2] != self.origin:
            raise ValueError("cross-origin redirect refused")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def run(base):
    url = parse.urlsplit(base)
    if url.scheme != "https" or not url.hostname or url.username or url.password or url.path not in ("", "/"):
        raise ValueError("an HTTPS origin is required")
    base = base.rstrip("/")
    opener = request.build_opener(request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
                                   SameOriginRedirect(url[:2]))
    results = []
    for ident, question, number in CASES:
        started = time.monotonic()
        item = {"case": ident, "started_at_utc": datetime.now(timezone.utc).isoformat()}
        try:
            body = json.dumps({"request_id": "aws-emergency-" + uuid4().hex, "message": question}).encode()
            req = request.Request(base + "/api/v1/assistant/query", data=body, method="POST",
                                  headers={"Content-Type": "application/json", "User-Agent": "Noldaga-Emergency-Smoke/1.0"})
            with opener.open(req, timeout=8) as response:
                item["submit_http"] = response.status
                accepted = json.load(response)
            run_id = accepted.get("run_id", "")
            if not re.fullmatch(r"run_[0-9A-Za-z]{6,26}", run_id):
                raise ValueError("unexpected run identifier")
            item["run_id"] = run_id
            token = accepted.get("run_access_token")
            if not isinstance(token, str) or not token:
                raise ValueError("missing anonymous run access token")
            item["status_polls"] = 0
            for _ in range(10):
                query = request.Request(base + "/api/v1/assistant/runs/" + run_id,
                                        headers={"X-Run-Access-Token": token})
                with opener.open(query, timeout=8) as response:
                    result = json.load(response)
                    item["query_http"] = response.status
                item["status_polls"] += 1
                if result.get("run_status") in ("succeeded", "failed", "canceled", "expired"):
                    break
                time.sleep(1)
            answer = result.get("answer") or ""
            tools = result.get("used_tools") or []
            item.update(run_status=result.get("run_status"), expected_number=number,
                        number_present=number in answer, used_tool_count=len(tools),
                        answer_sha256=hashlib.sha256(answer.encode()).hexdigest(),
                        is_mock=result.get("is_mock"),
                        error_code=(result.get("error") or {}).get("code"),
                        queued_at=result.get("queued_at"), started_at=result.get("started_at"),
                        ended_at=result.get("ended_at"))
            item["passed"] = item["run_status"] == "succeeded" and item["number_present"] and not tools
        except error.HTTPError as exc:
            item.update(http_error=exc.code, passed=False)
        except Exception as exc:
            item.update(error_type=type(exc).__name__, passed=False)
        item["elapsed_s"] = round(time.monotonic() - started, 3)
        results.append(item)
        if not item["passed"]:
            break
    return {"scope": "two anonymous fixed-emergency A06 jobs, not a read-only database query",
            "expected_deployed_commit": "4b8bbff67ab5e436580a92c23e8772fb83b3ab09",
            "deployment_commit_independently_read_from_server": False,
            "cases": results, "all_passed": len(results) == 2 and all(r["passed"] for r in results),
            "model_calls_expected_from_source": 0, "model_calls_independently_measured": None,
            "tokens_or_cookies_saved": False, "answer_text_saved": False,
            "limitations": ["No RAG relevance, sources, route, MCP or Healing evaluation",
                            "No backend model telemetry or provider billing query"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--execute", action="store_true", help="Create two emergency test jobs")
    args = parser.parse_args()
    if not args.execute:
        parser.error("--execute is required: this creates two test jobs")
    result = run(args.base_url)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False))
    raise SystemExit(0 if result["all_passed"] else 1)
