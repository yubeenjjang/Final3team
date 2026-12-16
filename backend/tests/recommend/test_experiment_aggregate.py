from pathlib import Path
from unittest.mock import MagicMock

import pytest

from api.recommend.five_types import RULE_ID, FakeLLM, SourceTextItem, build_source_bundle
from api.recommend.five_types import cli
from api.recommend.five_types.aggregate import RunData, main, read_human, render_report
from api.recommend.five_types.llm import LLMError
from tests.recommend.test_five_types import _full_response, _make_answer


@pytest.fixture
def run_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    phrases = {
        "F1": "어린이도 참여", "F2": "보호자와 함께", "C1": "빛 조형물", "C4": "10:00~20:00",
        "PG1": "반려견 동반 허용", "P2": "목줄 필수", "P3": "반려견 산책",
        "SG1": "1인 입장", "S1": "전시 관람", "S2": "상설 전시", "SX1": "팀 단위만 가능",
    }
    bundle_a = build_source_bundle("fst_A", "표본 하나", [
        SourceTextItem("tourapi", "overview", ". ".join(phrases.values()), "tour"),
    ])
    bundle_b = build_source_bundle("fst_B", "표본 둘", [
        SourceTextItem("seoul_culture", "USE_TRGT", ". ".join(phrases.values()), "seoul"),
    ])
    bundles = {bundle.festival_id: bundle for bundle in (bundle_a, bundle_b)}
    monkeypatch.setattr(cli, "load_festival_sources", lambda conn, festival_id: bundles.get(festival_id))
    ids_file = tmp_path / "ids.txt"
    ids_file.write_text("fst_A\nfst_B\nfst_MISSING\n", encoding="utf-8")

    attempts = {"fst_A": 0, "fst_B": 0}

    def respond(_system: str, user: str) -> dict:
        festival_id = user.splitlines()[0].split()[-1]
        attempts[festival_id] += 1
        if festival_id == "fst_B":
            if attempts[festival_id] == 3:
                raise LLMError("가짜 응답 실패")
            return _full_response({
                qid: _make_answer(qid, "yes", [("seoul_culture", "USE_TRGT", phrases[qid])])
                for qid in ("C1", "PG1", "P2", "P3")
            })
        answers = {
            qid: _make_answer(qid, "yes", [("tourapi", "overview", phrase)]) for qid, phrase in phrases.items()
        }
        answers["P2"]["conditions"] = ["목줄 필수"]
        answers["A4"] = _make_answer("A4", "yes", [("tourapi", "overview", "원문에 없는 시간")])
        answers["A1"] = _make_answer("A1", "yes")
        if attempts[festival_id] == 1:
            del answers["F2"]
        return _full_response(answers)

    directory = tmp_path / "runs"
    cli.run_cli([
        "--legacy",
        "--ids-file", str(ids_file), "--repeat", "3", "--max-calls", "9", "--dry-run", "--run-dir", str(directory),
        "--out", str(tmp_path / "result.json"),
    ], llm_client=FakeLLM(respond), engine=MagicMock())
    return directory


def test_model_metrics_and_threshold_statuses(run_dir: Path, tmp_path: Path) -> None:
    report_path = tmp_path / "report.md"
    assert main(["--run-dir", str(run_dir), "--out", str(report_path)]) == 0
    report = report_path.read_text(encoding="utf-8")
    assert "표본 3개, 성공 기록이 있는 축제 2개" in report
    assert "호출 기록 6건, 실패 1건, 건너뛴 축제 1개" in report
    assert "| 인용 원문 일치율 | 40/43 (93.0%) | 95% 이상 | 미달 |" in report
    assert "인용 없는 `yes/no` 답 3건" in report
    assert "| 3회 질문 판정 일치율 | 26/27 (96.3%) | 90% 이상 | 통과 |" in report
    assert "| 3회 최종 상태 일치율 | 4/5 (80.0%) | 95% 이상 | 미달 |" in report
    assert "| F2 | 3/5 (60.0%) | 통과 |  |" in report
    assert "| F3 | 5/5 (100.0%) | 미달 | 수정·삭제 검토 |" in report
    assert "| AG | 5/5 (100.0%) | 미달 | 완화 검토 |" in report
    assert "| 반려견 | 0 / 1 | 1 | 별도 기준 없음 | — |" in report
    assert "| 50 | 전체 | 2 | 1 | 1 | 0 | 6 |" in report
    assert "| 60 | 전체 | 0 | 1 | 1 | 2 | 6 |" in report
    # v1.2 반려견 배점(PG1 40·P2 10·P3 30 = 80점)이라 70점 기준에서도 조건부로 남는다.
    assert "| 70 | 전체 | 0 | 1 | 1 | 2 | 6 |" in report
    assert "| 70 | 반려견 | 0 | 1 | 0 | 0 | 1 |" in report
    assert "| 50 | 반려견 | 0 | 1 | 0 | 0 | 1 |" in report
    assert "## 사람 판정" not in report


def test_human_agreement_wrong_recommendations_and_threshold_selection(run_dir: Path, tmp_path: Path) -> None:
    header = "festival_id,type,verdict,note\n"
    shared = (
        'fst_A,family_relaxed,아님,"원문 확인, 재검"\nfst_A,friends_activity,모르겠음,\n'
        "fst_A,couple_photo,추천,\nfst_A,pet,아님,\nfst_B,pet,모르겠음,\nfst_B,couple_photo,모르겠음,\n"
        "fst_OTHER,family_relaxed,아님,다른 표본\n"
    )
    human_a, human_b = tmp_path / "a.csv", tmp_path / "b.csv"
    human_a.write_text(header + shared + "fst_A,solo,추천,\n", encoding="utf-8-sig")
    human_b.write_text(header + shared + "fst_A,solo,아님,\n", encoding="utf-8")
    report_path = tmp_path / "report.md"
    args = ["--run-dir", str(run_dir), "--human-a", str(human_a), "--human-b", str(human_b), "--out", str(report_path)]
    assert main(args) == 0
    report = report_path.read_text(encoding="utf-8")
    assert "| 판정자 간 일치율 | 6/7 (85.7%) | 80% 이상 | 통과 |" in report
    assert "| 사람 합의와 모델 상태 일치율 | 4/6 (66.7%) | 80% 이상 | 미달 |" in report
    assert "| 잘못 추천 비율 | 1/2 (50.0%) | 10% 이하 | 미달 |" in report
    assert "| 반려견 잘못 추천 | 1건 / 사람 아님 1건 | 0건 | 미달 |" in report
    assert "| 사람 판정 미결 | 1건 |" in report
    assert "| 50 | 2/2 (100.0%) | 0/1 (0.0%) | 1 | 2 |" in report
    assert "| 60 | 1/2 (50.0%) | 1/1 (100.0%) | 1 | 2 |" in report
    assert "| 70 | 1/2 (50.0%) | 1/1 (100.0%) | 1 | 2 |" in report
    # 세 기준선 오류 합이 모두 2로 같으면 60점에 가장 가까운 값을 고른다.
    assert "기준선은 **60점**" in report
    assert main([*args, "--thresholds", "50,60"]) == 0
    assert "기준선은 **60점**" in report_path.read_text(encoding="utf-8")


def test_human_csv_rejects_duplicate_festival_type(tmp_path: Path) -> None:
    human = tmp_path / "human.csv"
    human.write_text("festival_id,type,verdict,note\nfst_A,pet,아님,\nfst_A,pet,추천,\n", encoding="utf-8")
    with pytest.raises(ValueError, match="3행"):
        read_human(human)


def test_recheck_compares_disjoint_samples_and_exact_percentage_point_limit() -> None:
    baseline_ids = [f"fst_BASE{i}" for i in range(30)]
    recheck_ids = [f"fst_RECHECK{i}" for i in range(10)]
    baseline = RunData({"festival_ids": baseline_ids, "rule_id": RULE_ID}, {}, 0)
    recheck = RunData({"festival_ids": recheck_ids, "rule_id": RULE_ID}, {}, 0)
    first = {(festival_id, "pet"): "아님" for festival_id in baseline_ids + recheck_ids}
    second = {**first, (recheck_ids[0], "pet"): "추천"}
    report = render_report(recheck, [60], first, second, baseline)
    assert "| 판정자 간 일치율 | 30/30 (100.0%) | 9/10 (90.0%) | 10.0%p | 통과 |" in report
    second[recheck_ids[1], "pet"] = "추천"
    report = render_report(recheck, [60], first, second, baseline)
    assert "| 판정자 간 일치율 | 30/30 (100.0%) | 8/10 (80.0%) | 20.0%p | 미달 |" in report
