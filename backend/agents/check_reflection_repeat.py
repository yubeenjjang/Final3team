"""Repeat W28 fixed-response cases with one hidden model-key prompt.

Run from backend/: python -m agents.check_reflection_repeat --live --output <path>
The festival tool is always fake; only the judgment call uses the real model.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from getpass import getpass
from pathlib import Path
from statistics import median
from typing import Callable

from agents.check_reflection_live import SCENARIOS, run_scenario
from agents.reflection_model import DEFAULT_MODEL, generate_reflection


CASES = (
    "mismatch_fixed", "source_fixed", "time_fixed",
    "source_persistent", "time_persistent", "valid_first",
)


def run_repeats(repeats: int, judge: Callable[[dict], dict], *,
                cases: tuple[str, ...] = CASES, model: str = DEFAULT_MODEL) -> dict:
    if not 1 <= repeats <= 5:
        raise ValueError("repeats must be between 1 and 5")
    if not cases or any(case not in SCENARIOS for case in cases):
        raise ValueError("unknown W28 case")
    runs = [run_scenario(case, judge, model=model) for case in cases for _ in range(repeats)]
    summary = {}
    for case in cases:
        group = [run for run in runs if run["scenario"] == case]
        reasons = Counter(run["reflection"]["final_reason"] for run in group)
        summary[case] = {
            "runs": len(group), "passed": sum(run["passed"] for run in group),
            "improved_valid_answer": sum(run["improved_valid_answer"] for run in group),
            "model_calls": sum(run["reflection"]["judge_used"] for run in group),
            "outcomes": dict(Counter(run["outcome"] for run in group)),
            "final_reasons": dict(reasons),
            "tool_calls": [len(run["tool_calls"]) for run in group],
            "median_elapsed_ms": round(median(run["elapsed_ms"] for run in group), 2),
            "total_tokens": sum(
                (run["reflection"].get("judge_decision") or {}).get("usage", {}).get("total_tokens", 0)
                for run in group
            ),
        }
    return {
        "executed_at": datetime.now(timezone.utc).isoformat(),
        "python_version": sys.version.split()[0],
        "model": model,
        "festival_tool_is_mock": True,
        "repeats_per_case": repeats,
        "all_passed": all(run["passed"] for run in runs),
        "summary": summary,
        "runs": runs,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Call the judgment model")
    parser.add_argument("--repeats", type=int, default=2)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not args.live:
        parser.error("--live is required for the mismatch cases")
    if not 1 <= args.repeats <= 5:
        parser.error("--repeats must be between 1 and 5")
    key = getpass("OpenAI API key (hidden; not saved): ").strip()
    if not key:
        parser.error("OpenAI API key is required")

    result = run_repeats(args.repeats,
        lambda context: generate_reflection(context, api_key=key, model=args.model),
        model=args.model)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({key: value for key, value in result.items() if key != "runs"},
                     ensure_ascii=False, indent=2))
    print(f"Saved run details: {args.output}")
    if not result["all_passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
