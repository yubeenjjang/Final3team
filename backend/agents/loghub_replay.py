"""Offline Loghub template replay; separate from W49 and recovery execution."""

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
import re

RULE_VERSION = "proxifier-connect-errors-v1"
FAILURE = re.compile(r"error\s*:\s*Could not connect (?:to|through) proxy\b", re.I)


def detect_window(events):
    if not isinstance(events, list) or len(events) != 10:
        raise ValueError("a fixed window must contain ten events")
    if any(not isinstance(e, dict) or not isinstance(e.get("template"), str) for e in events):
        raise ValueError("invalid event template")
    failures = sum(bool(FAILURE.search(event["template"])) for event in events)
    return {"actual": "fault_candidate" if failures >= 2 else "normal",
            "connection_error_count": failures}


def replay(manifest):
    samples = manifest["samples"]
    ids = [s["sample_id"] for s in samples]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate sample IDs")
    if any(s["expected"] not in {"normal", "fault_candidate"} for s in samples):
        raise ValueError("invalid predeclared expectation")
    results = []
    for sample in samples:
        decision = detect_window(sample["events"])
        results.append({"sample_id": sample["sample_id"], "expected": sample["expected"],
                        **decision, "matched": sample["expected"] == decision["actual"]})
    fault = [r for r in results if r["expected"] == "fault_candidate"]
    normal = [r for r in results if r["expected"] == "normal"]
    return {"rule_version": RULE_VERSION, "scope": "offline official-template replay, not W49 or team recovery",
            "results": results, "summary": {
                "fault_samples": len(fault), "detected": sum(r["actual"] == "fault_candidate" for r in fault),
                "normal_samples": len(normal), "false_positives": sum(r["actual"] == "fault_candidate" for r in normal),
                "errors": 0, "unexecuted": 0}, "team_recovery_executed": False}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--code-version", required=True)
    args = parser.parse_args()
    raw = args.manifest.read_bytes()
    result = replay(json.loads(raw))
    result.update(manifest_sha256=hashlib.sha256(raw).hexdigest(), code_version=args.code_version,
                  executed_at=datetime.now(timezone.utc).isoformat(),
                  replay_code_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest())
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result["summary"]))


if __name__ == "__main__":
    main()
