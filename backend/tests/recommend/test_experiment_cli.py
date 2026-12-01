import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from api.recommend.five_types import FakeLLM, SourceTextItem, build_source_bundle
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
    cli.run_cli(["--ids-file", str(ids_file), "--dry-run", "--out", str(out)], llm_client=llm, engine=MagicMock())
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
