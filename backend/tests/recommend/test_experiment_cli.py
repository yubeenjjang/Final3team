import json
from pathlib import Path
from unittest.mock import MagicMock

import httpx2
import pytest

from api.recommend.five_types import FIVE_TYPES, FakeLLM, OpenAIChatLLMClient, SourceTextItem, build_source_bundle
from api.recommend.five_types import cli
from api.recommend.five_types.sample_ids import read_ids_file
from api.recommend.five_types.store import SaveSummary
from tests.recommend.test_five_types import _full_response


@pytest.fixture
def sample(monkeypatch: pytest.MonkeyPatch):
    bundle = build_source_bundle("fst_OK", "모의 축제", [
        SourceTextItem("tourapi", "overview", "축제 원문", "fixture"),
    ])
    bundles = {bundle.festival_id: bundle, "fst_EMPTY": build_source_bundle("fst_EMPTY", "빈 축제", [])}
    monkeypatch.setattr(cli, "load_festival_sources", lambda conn, festival_id: bundles.get(festival_id))
    return bundle


def test_ids_file_order_comments_and_skip_reasons(tmp_path: Path, sample) -> None:
    ids_file = tmp_path / "sample.txt"
    ids_file.write_text("\ufeff# 표본\n  fst_MISSING\n\n fst_OK # 첫 표본\nfst_EMPTY\nfst_OK\n", encoding="utf-8")
    assert read_ids_file(ids_file) == ["fst_MISSING", "fst_OK", "fst_EMPTY"]

    llm = FakeLLM(_full_response({}))
    out = tmp_path / "result.json"
    cli.run_cli(["--legacy", "--ids-file", str(ids_file), "--dry-run", "--out", str(out)], llm_client=llm, engine=MagicMock())
    festivals = json.loads(out.read_text(encoding="utf-8"))["runs"][0]["festivals"]
    assert festivals[0] == {"festival_id": "fst_MISSING", "error": "FESTIVAL_NOT_FOUND"}
    assert festivals[1]["source_checksum"] == sample.source_checksum
    assert festivals[2] == {"festival_id": "fst_EMPTY", "error": "NO_SOURCE_TEXT"}
    assert len(llm.calls) == 1


@pytest.mark.parametrize("other_target", [["--festival-id", "fst_OK"], ["--seoul-sample", "2"]])
def test_ids_file_is_mutually_exclusive(other_target: list[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        cli.run_cli(["--ids-file", "sample.txt", *other_target])
    assert exc.value.code == 2


def test_call_limit_blocks_before_opening_db(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    ids_file = tmp_path / "sample.txt"
    ids_file.write_text("fst_OK\nfst_MISSING\n", encoding="utf-8")
    llm = FakeLLM(_full_response({}))
    engine = MagicMock()
    with pytest.raises(SystemExit) as exc:
        cli.run_cli(["--ids-file", str(ids_file), "--repeat", "3", "--max-calls", "5"], llm_client=llm, engine=engine)
    assert exc.value.code == 2
    assert "예정 호출 6회" in capsys.readouterr().err
    assert not llm.calls
    engine.begin.assert_not_called()


def test_runtime_call_limit_stops_and_keeps_saved_results(sample, monkeypatch: pytest.MonkeyPatch) -> None:
    llm = FakeLLM(_full_response({}))
    save = MagicMock(return_value=SaveSummary(inserted=5, skipped=0))
    monkeypatch.setattr(cli, "save_five_type_decisions", save)
    # 사전 검사와 별개로 실행 루프가 상한을 지키는지 확인한다.
    result = cli._run_with_connection(
        MagicMock(), festival_ids=["fst_MISSING", sample.festival_id], repeat=3,
        dry_run=False, llm=llm, max_calls=1,
    )
    assert len(llm.calls) == 1
    save.assert_called_once()
    assert result["db"] == {"inserted": 5, "skipped": 0}
    assert len(result["runs"]) == 1
    assert result["runs"][0]["festivals"][-1]["saved"] == {"inserted": 5, "skipped": 0}


def test_run_dir_saves_repeats_usage_and_skips(tmp_path: Path, sample) -> None:
    ids_file = tmp_path / "sample.txt"
    ids_file.write_text(f"{sample.festival_id}\nfst_MISSING\nfst_EMPTY\n", encoding="utf-8")
    run_dir = tmp_path / "runs"
    raw = _full_response({})
    llm = FakeLLM(raw, model="fixture-model")
    args = ["--legacy", "--ids-file", str(ids_file), "--repeat", "2", "--max-calls", "6", "--dry-run", "--run-dir", str(run_dir)]
    result = cli.run_cli(args, llm_client=llm, engine=MagicMock())
    assert {path.relative_to(run_dir).as_posix() for path in run_dir.rglob("*.json")} == {
        "manifest.json", "fst_OK/run1.json", "fst_OK/run2.json",
    }
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["festival_ids"] == [sample.festival_id, "fst_MISSING", "fst_EMPTY"]
    assert (manifest["repeat"], manifest["calls"], manifest["failures"], manifest["model"]) == (2, 2, 0, "fixture-model")
    assert manifest["skipped_festivals"] == {"fst_MISSING": "FESTIVAL_NOT_FOUND", "fst_EMPTY": "NO_SOURCE_TEXT"}
    assert manifest["usage_totals"] == {"prompt_tokens": 24, "completion_tokens": 16, "reasoning_tokens": 6}
    entry = json.loads((run_dir / "fst_OK/run2.json").read_text(encoding="utf-8"))
    assert entry["raw_response"] == raw
    assert entry["verification"]["F1"]["verdict"] == "unknown"
    assert tuple(entry["decisions"]) == FIVE_TYPES
    assert entry["decisions"] == result["runs"][1]["festivals"][0]["decisions"]
    assert entry["elapsed_ms"] >= 0 and entry["decided_at"]
    assert entry["source_checksum"] == sample.source_checksum
    assert entry["rule_id"] == manifest["rule_id"] and entry["prompt_version"] == manifest["prompt_version"]
    with pytest.raises(FileExistsError):
        cli.run_cli(args, llm_client=llm, engine=MagicMock())
    assert len(llm.calls) == 2


def test_run_dir_never_records_request_credentials_or_error_body(tmp_path: Path, sample, caplog, capsys) -> None:
    key = "dummy-api-secret-123456"
    header = f"Bearer {key}"
    usage = {"prompt_tokens": 10, "completion_tokens": 4, "completion_tokens_details": {"reasoning_tokens": 2}}
    run_dir = tmp_path / "runs"
    attempts = 0

    def handler(request: httpx2.Request) -> httpx2.Response:
        nonlocal attempts
        attempts += 1
        assert request.headers["Authorization"] == header
        if attempts == 1:
            return httpx2.Response(400, json={"error": header, "Authorization": header})
        if attempts == 2:
            return httpx2.Response(200, json={
                "choices": [{"message": {"content": json.dumps({"unexpected": header})}}], "usage": usage,
            })
        raw = _full_response({})
        raw["answers"][0].update(reason=header)
        raw["answers"].append({"qid": key, "Authorization": header})
        return httpx2.Response(200, headers={"Authorization": header}, json={
            "choices": [{"message": {"content": json.dumps(raw)}}], "usage": usage,
            "Authorization": header,
        })

    with httpx2.Client(transport=httpx2.MockTransport(handler)) as http:
        cli.run_cli([
            "--legacy", "--festival-id", sample.festival_id, "--repeat", "3", "--max-calls", "3", "--dry-run", "--run-dir", str(run_dir),
        ], llm_client=OpenAIChatLLMClient(api_key=key, http_client=http), engine=MagicMock())
    failure = json.loads((run_dir / "fst_OK/run1.json").read_text(encoding="utf-8"))
    assert failure["error"] == "LLM_ERROR" and failure["http_status"] == 400
    malformed = json.loads((run_dir / "fst_OK/run2.json").read_text(encoding="utf-8"))
    assert malformed["error"] == "LLM_ERROR" and malformed["usage"] == usage
    assert malformed["raw_response"] == {"unexpected": "[가림]"}
    success = json.loads((run_dir / "fst_OK/run3.json").read_text(encoding="utf-8"))
    assert success["usage"] == usage
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    assert (manifest["calls"], manifest["failures"], manifest["usage_call_count"]) == (3, 2, 2)
    assert manifest["usage_totals"] == {"prompt_tokens": 20, "completion_tokens": 8, "reasoning_tokens": 4}
    stream = capsys.readouterr()
    recorded = "\n".join(path.read_text(encoding="utf-8") for path in run_dir.rglob("*.json"))
    for output in (recorded, stream.out, stream.err, caplog.text):
        assert key not in output and "authorization" not in output.lower()
