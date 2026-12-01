"""Print a reproducible stale-crowd rehearsal; all tool values are mock."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from agents.crowd_recheck import run_crowd_recheck

FESTIVAL_ID = "fst_01M8CTH3WSE4YSK36D81HYHP22"
NOW = datetime(2026, 12, 8, 12, 0, tzinfo=timezone(timedelta(hours=9)))


def response(minutes_old: int) -> dict:
    return {"ok": True, "is_mock": True, "data": {
        "festival_id": FESTIVAL_ID, "status": "stale" if minutes_old > 45 else "ok",
        "source": "seoul_citydata", "coverage": {"scope": "seoul_only", "supported": True},
        "areas": [{"area_code": "POI091", "area_name": "남산공원",
                   "congest_level": "여유",
                   "observed_at": (NOW - timedelta(minutes=minutes_old)).isoformat()}],
    }}


def main() -> None:
    values = iter([response(50), response(5)])
    result, record = run_crowd_recheck(
        lambda _name, _args: next(values), FESTIVAL_ID, now=NOW,
        judge=lambda context: {"decision": "recheck", "reason": context["issue"],
                               "explanation": "시연용 고정 판단"},
    )
    print(json.dumps({
        "scenario": "stale_crowd_mock_recheck", "festival_id": FESTIVAL_ID,
        "as_of": NOW.isoformat(), "first_response_is_mock": True,
        "second_response_is_mock": True, "judge_is_model": False,
        "outcome": result.outcome, "answer": result.answer,
        "evidence": result.evidence, **record,
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
