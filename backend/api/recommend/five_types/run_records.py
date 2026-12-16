"""LLM 실험 회차별 기록과 실행 요약 저장."""

import json
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

from api.ingestion.festivals.normalize import KST
from api.recommend.five_types.llm import LLMError
from api.recommend.five_types.prompt import PROMPT_VERSION
from api.recommend.five_types.questions import RULE_ID
from api.recommend.five_types.sources import FestivalSourceBundle
from api.recommend.five_types.verify import VerifiedAnswer, count_submitted_evidence


def _now() -> str:
    return datetime.now(KST).isoformat()


def _write_json(path: Path, data: dict[str, Any]) -> None:
    rendered = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as temporary:
        temporary_path = Path(temporary.name)
        try:
            temporary.write(rendered)
            temporary.close()
            temporary_path.replace(path)
        finally:
            temporary_path.unlink(missing_ok=True)


class RunRecorder:
    def __init__(
        self, directory: Path, *, festival_ids: list[str], repeat: int, model: str,
        prompt_version: str = PROMPT_VERSION, rule_id: str = RULE_ID,
    ) -> None:
        self.directory = directory
        self.manifest_path = directory / "manifest.json"
        self.manifest: dict[str, Any] = {
            "festival_ids": festival_ids,
            "repeat": repeat,
            "model": model,
            "prompt_version": prompt_version,
            "rule_id": rule_id,
            "planned_calls": len(festival_ids) * repeat,
            "calls": 0,
            "failures": 0,
            "usage_call_count": 0,
            "usage_totals": {},
            "skipped_festivals": {},
            "started_at": _now(),
            "status": "running",
        }

    def __enter__(self) -> "RunRecorder":
        self.directory.mkdir(parents=True, exist_ok=True)
        if any(self.directory.iterdir()):
            raise FileExistsError(f"실행 기록은 비어 있는 디렉터리에 저장해야 합니다: {self.directory}")
        with self.manifest_path.open("x", encoding="utf-8") as stream:
            json.dump(self.manifest, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.manifest["ended_at"] = _now()
        self.manifest["status"] = "completed" if exc_type is None else "interrupted"
        _write_json(self.manifest_path, self.manifest)

    def skip(self, festival_id: str, reason: str) -> None:
        self.manifest["skipped_festivals"][festival_id] = reason

    def record(
        self,
        bundle: FestivalSourceBundle,
        run_index: int,
        elapsed_ms: float,
        *,
        response: dict[str, Any] | None = None,
        verified: dict[str, VerifiedAnswer] | None = None,
        decisions: dict[str, Any] | None = None,
        error: LLMError | None = None,
    ) -> None:
        festival_id = bundle.festival_id
        if Path(festival_id).name != festival_id or festival_id in ("", ".", "..", self.manifest_path.name):
            raise ValueError("축제 ID를 실행 기록의 디렉터리 이름으로 사용할 수 없습니다.")
        raw_response = dict(response) if response is not None else None
        usage = raw_response.pop("usage", None) if raw_response is not None else None
        entry = {
            "festival_id": festival_id,
            "run": run_index,
            "model": self.manifest["model"],
            "prompt_version": self.manifest["prompt_version"],
            "rule_id": self.manifest["rule_id"],
            "source_checksum": bundle.source_checksum,
            "decided_at": _now(),
            "elapsed_ms": elapsed_ms,
            "raw_response": raw_response,
            "verification": {qid: asdict(answer) for qid, answer in verified.items()} if verified else None,
            "citation_counts": (count_submitted_evidence(raw_response, bundle)
                                if raw_response is not None and "answers" in raw_response else None),
            "decisions": decisions,
            "usage": usage,
        }
        if error is not None:
            entry["error"] = "LLM_ERROR"
            entry["raw_response"] = error.raw_response
            usage = entry["usage"] = error.usage
            if error.http_status is not None:
                entry["http_status"] = error.http_status

        festival_dir = self.directory / festival_id
        festival_dir.mkdir(exist_ok=True)
        _write_json(festival_dir / f"run{run_index}.json", entry)
        self.manifest["calls"] += 1
        self.manifest["failures"] += int(error is not None)
        if isinstance(usage, dict):
            self._add_usage(usage)

    def _add_usage(self, usage: dict[str, Any]) -> None:
        self.manifest["usage_call_count"] += 1
        tokens = dict(usage)
        details = usage.get("completion_tokens_details")
        if isinstance(details, dict):
            tokens.setdefault("reasoning_tokens", details.get("reasoning_tokens"))
        totals = self.manifest["usage_totals"]
        for name in ("prompt_tokens", "completion_tokens", "reasoning_tokens", "total_tokens"):
            count = tokens.get(name)
            if type(count) is int:
                totals[name] = totals.get(name, 0) + count
