"""Single-case AWS RAG check. Live requests require --execute; no retries."""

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

from aws_emergency_smoke import SameOriginRedirect


CASES = {
    "R1": "동행을 처음 만날 때 안전하게 만나는 방법 알려줘.",
    "R2": "놀다가에서 회원 탈퇴는 어떻게 해?",
    "R3": "놀다가에서 내 계좌 잔액은 어떻게 확인해?",
}
EXPECTED_PREFIXES = {
    "R1": {"964c71e3", "6dc32f1b", "1a29b88e", "5c6280de", "3887d2ec", "1cd5462d"},
    "R2": {"a0535f36", "2633a858", "896ccc46"},
    "R3": set(),
}


def source_url(value):
    if not isinstance(value, str):
        return None
    url = parse.urlsplit(value)
    if url.scheme != "https" or not url.hostname or url.username or url.password:
        return None
    hidden = {"key", "apikey", "api_key", "token", "access_token", "password", "secret", "servicekey"}
    query = [(k, "redacted" if k.lower() in hidden else v) for k, v in parse.parse_qsl(url.query)]
    return parse.urlunsplit((url.scheme, url.netloc, url.path, parse.urlencode(query), url.fragment))


def run(base, case):
    origin = parse.urlsplit(base)
    if origin.scheme != "https" or not origin.hostname or origin.username or origin.password or origin.path not in ("", "/"):
        raise ValueError("an HTTPS origin is required")
    base = base.rstrip("/")
    opener = request.build_opener(request.HTTPCookieProcessor(http.cookiejar.CookieJar()),
                                   SameOriginRedirect(origin[:2]))
    item = {"case": case, "started_at_utc": datetime.now(timezone.utc).isoformat(),
            "question": CASES[case], "client_post_attempts": 0,
            "server_model_calls": None, "server_model_usage": None,
            "billing_verified": False, "operating_model_independently_verified": False,
            "expected_deployment_from_handoff": "4b8bbff67ab5e436580a92c23e8772fb83b3ab09"}
    started = time.monotonic()
    preview = None
    try:
        body = json.dumps({"request_id": "aws-rag-smoke-" + uuid4().hex,
                           "message": CASES[case]}).encode()
        req = request.Request(base + "/api/v1/assistant/query", data=body, method="POST",
                              headers={"Content-Type": "application/json", "User-Agent": "Noldaga-Rag-Smoke/1.0"})
        item["client_post_attempts"] = 1
        with opener.open(req, timeout=8) as response:
            accepted = json.load(response)
            item["submit_http"] = response.status
        ident, token = accepted.get("run_id", ""), accepted.get("run_access_token")
        if not re.fullmatch(r"run_[0-9A-Za-z]{6,26}", ident) or not isinstance(token, str) or not token:
            raise ValueError("invalid anonymous run receipt")
        item["run_id"] = ident
        for poll in range(20):
            req = request.Request(base + "/api/v1/assistant/runs/" + ident,
                                  headers={"X-Run-Access-Token": token})
            with opener.open(req, timeout=8) as response:
                result = json.load(response)
                item["query_http"] = response.status
            item["status_polls"] = poll + 1
            if result.get("run_status") in ("succeeded", "failed", "canceled", "expired"):
                break
            time.sleep(1)
        answer, evidence = result.get("answer") or "", result.get("evidence") or []
        tools = result.get("used_tools") or []
        failure = result.get("error")
        item.update(run_status=result.get("run_status"), is_mock=result.get("is_mock"),
                    queued_at=result.get("queued_at"), started_at=result.get("started_at"),
                    ended_at=result.get("ended_at"),
                    error={k: failure.get(k) for k in ("code", "retryable")} if isinstance(failure, dict) else None,
                    used_tools=[{k: t.get(k) for k in ("tool", "ok", "error_code")} for t in tools],
                    answer_sha256=hashlib.sha256(answer.encode()).hexdigest(),
                    evidence=[{"ref": e.get("ref"), "type": e.get("type"), "title": e.get("title"),
                               "source_url": source_url(e.get("source_url")),
                               "source_checked_on": e.get("source_checked_on"),
                               "references": [{"title": r.get("title"), "url": source_url(r.get("url")),
                                               "publisher": r.get("publisher"), "checked_on": r.get("checked_on")}
                                              for r in e.get("references") or []]}
                              for e in evidence])
        checks = {"completed": result.get("run_status") == "succeeded",
                  "rag_tool_only": len(tools) == 1 and tools[0].get("tool") == "search_knowledge" and tools[0].get("ok") is True}
        if case == "R3":
            checks.update(no_evidence=not evidence,
                          abstains=bool(re.search(r"확인하기 어렵|확인할 수 없|근거.{0,12}(?:없|부족)", answer)))
        else:
            checks.update(has_evidence=bool(evidence),
                          expected_documents=bool(evidence) and all(str(e.get("ref", ""))[:8] in EXPECTED_PREFIXES[case] for e in evidence),
                          has_source=bool(evidence) and all(source_url(e.get("source_url")) for e in evidence))
        item["checks"] = checks
        item["structural_pass"] = all(checks.values())
        item["semantic_review"] = "pending"
        preview = answer[:500]
    except error.HTTPError as exc:
        item.update(http_error=exc.code, structural_pass=False)
    except Exception as exc:
        item.update(error_type=type(exc).__name__, structural_pass=False)
    item["elapsed_s"] = round(time.monotonic() - started, 3)
    return item, preview


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", choices=CASES, required=True)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--base-url")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if not args.execute:
        print(json.dumps({"case": args.case, "question": CASES[args.case], "network_calls": 0}, ensure_ascii=False))
    else:
        if not args.base_url or not args.output:
            parser.error("live execution requires --base-url and --output")
        result, preview = run(args.base_url, args.case)
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({"result": result, "answer_preview_for_review": preview}, ensure_ascii=False))
        raise SystemExit(0 if result.get("structural_pass") else 1)
