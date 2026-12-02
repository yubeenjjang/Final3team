"""5유형 실험 기록과 독립 사람 판정을 Markdown으로 집계한다."""

import argparse
import csv
import json
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from api.recommend.five_types.questions import FIVE_TYPES, PASS_THRESHOLD, QUESTIONS, RULE_ID, TYPE_LABELS
from api.recommend.five_types.score import determine_status

STATUS_TO_HUMAN = {
    "recommended": "추천", "conditional": "추천", "excluded": "아님", "below": "아님", "pending": "모르겠음",
}
HUMAN_VERDICTS = frozenset(STATUS_TO_HUMAN.values())
Judgments = dict[tuple[str, str], str]


@dataclass(frozen=True)
class Ratio:
    count: int
    total: int

    @property
    def percent(self) -> float | None:
        return self.count * 100 / self.total if self.total else None

    def label(self) -> str:
        formatted = "자료 없음" if self.percent is None else f"{self.percent:.1f}%"
        return f"{self.count}/{self.total} ({formatted})"

    def goal(self, threshold: int, *, maximum: bool = False) -> str:
        if not self.total:
            return "판정 불가"
        cutoff = threshold * self.total
        met = self.count * 100 <= cutoff if maximum else self.count * 100 >= cutoff
        return "통과" if met else "미달"


@dataclass(frozen=True)
class RunData:
    manifest: dict[str, Any]
    by_festival: dict[str, dict[int, dict[str, Any]]]
    attempts: int

    @property
    def latest(self) -> dict[str, dict[str, Any]]:
        return {festival_id: runs[max(runs)] for festival_id, runs in self.by_festival.items() if runs}

    @property
    def successful(self) -> list[dict[str, Any]]:
        return [entry for runs in self.by_festival.values() for entry in runs.values()]


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def read_runs(directory: Path) -> RunData:
    manifest = _read_json(directory / "manifest.json")
    if manifest["rule_id"] != RULE_ID:
        raise ValueError(f"현재 집계 코드는 {RULE_ID} 실행 기록을 지원합니다.")
    by_festival: dict[str, dict[int, dict[str, Any]]] = {}
    attempts = 0
    for festival_id in manifest["festival_ids"]:
        if Path(festival_id).name != festival_id or festival_id in ("", ".", ".."):
            # 파일로 쓰이지 않은 표본 ID는 건너뛴 사유와 함께 목록에만 남는다.
            if festival_id in manifest.get("skipped_festivals", {}):
                continue
            raise ValueError("실행 기록의 표본 ID를 디렉터리 이름으로 사용할 수 없습니다.")
        runs: dict[int, dict[str, Any]] = {}
        for run_index in range(1, manifest["repeat"] + 1):
            path = directory / festival_id / f"run{run_index}.json"
            if not path.is_file():
                continue
            entry = _read_json(path)
            attempts += 1
            if (entry["festival_id"], entry["run"], entry["rule_id"]) != (festival_id, run_index, RULE_ID):
                raise ValueError(f"파일과 축제 ID·회차·규칙 버전이 일치하지 않습니다: {path}")
            if not entry.get("error"):
                runs[run_index] = entry
        by_festival[festival_id] = runs
    return RunData(manifest, by_festival, attempts)


def read_human(path: Path) -> Judgments:
    judgments: Judgments = {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if not {"festival_id", "type", "verdict", "note"}.issubset(reader.fieldnames or []):
            raise ValueError(f"CSV 열은 festival_id,type,verdict,note가 필요합니다: {path}")
        for row in reader:
            festival_id, tag, verdict = ((row[name] or "").strip() for name in ("festival_id", "type", "verdict"))
            key = (festival_id, tag)
            if not festival_id or tag not in FIVE_TYPES or verdict not in HUMAN_VERDICTS:
                raise ValueError(f"축제 ID·유형·판정 값을 확인하세요: {path} {reader.line_num}행")
            if key in judgments:
                raise ValueError(f"같은 축제와 유형이 두 번 들어 있습니다: {path} {reader.line_num}행")
            judgments[key] = verdict
    return judgments


def _verdicts(decision: dict[str, Any]) -> dict[str, str]:
    return {answer["qid"]: answer["verdict"] for answer in decision["answers"]["items"]}


def _repeat_agreement(data: RunData) -> tuple[int, Ratio, Ratio]:
    triples = []
    for runs in data.by_festival.values():
        if not all(n in runs for n in (1, 2, 3)):
            continue
        triple = [runs[n] for n in (1, 2, 3)]
        identity = ("source_checksum", "rule_id", "prompt_version", "model")
        if len({tuple(entry[key] for key in identity) for entry in triple}) == 1:
            triples.append(triple)
    question_matches = 0
    status_matches = 0
    for triple in triples:
        for tag in FIVE_TYPES:
            decisions = [entry["decisions"][tag] for entry in triple]
            status_matches += len({decision["decision"] for decision in decisions}) == 1
            verdicts = [_verdicts(decision) for decision in decisions]
            question_matches += sum(len({answers[qid] for answers in verdicts}) == 1 for qid in verdicts[0])
    return len(triples), Ratio(question_matches, len(triples) * len(QUESTIONS)), Ratio(status_matches, len(triples) * len(FIVE_TYPES))


def _statuses(latest: dict[str, dict[str, Any]], threshold: int | None = None) -> Judgments:
    """threshold가 없으면 실행에 기록된 상태(유형별 기준선), 있으면 모든 유형에 그 기준선을 적용해 다시 계산한다."""
    statuses = {}
    for festival_id, entry in latest.items():
        for tag in FIVE_TYPES:
            decision = entry["decisions"][tag]
            if threshold is None:
                # 실행에 실제로 기록된 최종 상태를 사용한다.
                status = decision["decision"]
            else:
                status, _, _ = determine_status(
                    tag, _verdicts(decision), score=decision["score"], coverage=decision["coverage"],
                    has_conditions=bool(decision["answers"]["conditions"]), evidence_field=decision["evidence_field"],
                    pass_threshold=threshold,
                )
            statuses[festival_id, tag] = status
    return statuses


def _human_consensus(data: RunData, human_a: Judgments, human_b: Judgments) -> tuple[Ratio, Judgments]:
    festival_ids = set(data.manifest["festival_ids"])
    paired = {key for key in human_a.keys() & human_b.keys() if key[0] in festival_ids}
    consensus = {key: human_a[key] for key in paired if human_a[key] == human_b[key]}
    return Ratio(len(consensus), len(paired)), consensus


@dataclass(frozen=True)
class HumanComparison:
    agreement: Ratio
    false_recommendations: Ratio
    missed_recommendations: Ratio
    pet_false_recommendations: int
    pet_negative_count: int


def _compare_with_human(statuses: Judgments, consensus: Judgments) -> HumanComparison:
    pairs = [(key[1], consensus[key], STATUS_TO_HUMAN[statuses[key]]) for key in consensus.keys() & statuses.keys()]
    negatives = [(tag, model) for tag, human, model in pairs if human == "아님"]
    positives = [model for _, human, model in pairs if human == "추천"]
    return HumanComparison(
        Ratio(sum(human == model for _, human, model in pairs), len(pairs)),
        Ratio(sum(model == "추천" for _, model in negatives), len(negatives)),
        Ratio(sum(model != "추천" for model in positives), len(positives)),
        sum(tag == "pet" and model == "추천" for tag, model in negatives),
        sum(tag == "pet" for tag, _ in negatives),
    )


def _metric(name: str, ratio: Ratio, target: int, *, maximum: bool = False) -> str:
    bound = "이하" if maximum else "이상"
    return f"| {name} | {ratio.label()} | {target}% {bound} | {ratio.goal(target, maximum=maximum)} |"


def _model_section(data: RunData, statuses: Judgments) -> list[str]:
    totals = Counter()
    successful = data.successful
    unknown = Counter()
    for entry in successful:
        totals.update(entry["citation_counts"])
        for decision in entry["decisions"].values():
            unknown.update(qid for qid, verdict in _verdicts(decision).items() if verdict == "unknown")
    triple_count, question_consistency, status_consistency = _repeat_agreement(data)
    lines = [
        "## 모델 검증 기준", "",
        "| 지표 | 측정값 | 기준 | 판정 |", "|---|---|---|---|",
        _metric("인용 원문 일치율", Ratio(totals["passed"], totals["submitted"]), 95),
        _metric("3회 질문 판정 일치율", question_consistency, 90),
        _metric("3회 최종 상태 일치율", status_consistency, 95), "",
        f"- 인용 없는 `yes/no` 답 {totals['missing_yes_no']}건",
        "- 인용 분모는 성공한 호출에서 제출한 인용 전체이며, 글자 일치를 집계한다.",
        f"- 3회 비교 대상 {triple_count}개. 묶음·모델·버전이 같은 1~3회가 모두 성공한 축제의 질문 또는 유형에서 세 값이 모두 같으면 일치로 센다.", "",
        "## 질문별 `unknown`", "",
        "성공한 호출 전체에서 인용 및 출처 검증 후 `unknown`으로 남은 값을 센다.", "",
        "| 질문 | `unknown` / 성공 호출 | 기준 70% 이하 | 검토 |", "|---|---|---|---|",
    ]
    for question in QUESTIONS:
        ratio = Ratio(unknown[question.qid], len(successful))
        goal = ratio.goal(70, maximum=True)
        action = ""
        if goal == "미달":
            action = "완화 검토" if question.required else "수정·삭제 검토"
        lines.append(f"| {question.qid} | {ratio.label()} | {goal} | {action} |")
    lines.extend(["", "## 유형별 추천 수", "", "| 유형 | 추천 / 조건부 | 합계 | 기준 | 판정 |", "|---|---:|---:|---|---|"])
    for tag in FIVE_TYPES:
        counts = Counter(status for (_, row_tag), status in statuses.items() if row_tag == tag)
        recommended, conditional = counts["recommended"], counts["conditional"]
        count = recommended + conditional
        goal = "판정 불가" if not statuses else ("통과" if count >= 3 else "미달")
        goal, target = ("—", "별도 기준 없음") if tag == "pet" else (goal, "3건 이상")
        lines.append(f"| {TYPE_LABELS[tag]} | {recommended} / {conditional} | {count} | {target} | {goal} |")
    return lines


def _threshold_section(latest: dict[str, dict[str, Any]], thresholds: list[int], consensus: Judgments) -> list[str]:
    lines = [
        "## 기준선별 상태 분포", "",
        "| 기준선 | 유형 | recommended | conditional | excluded | below | pending |", "|---:|---|---:|---:|---:|---:|---:|",
    ]
    comparisons = {}
    for threshold in thresholds:
        statuses = _statuses(latest, threshold)
        comparisons[threshold] = _compare_with_human(statuses, consensus)
        for tag in (*FIVE_TYPES, "전체"):
            counts = Counter(status for (_, row_tag), status in statuses.items() if row_tag == tag or tag == "전체")
            columns = " | ".join(str(counts[status]) for status in STATUS_TO_HUMAN)
            lines.append(f"| {threshold} | {TYPE_LABELS.get(tag, tag)} | {columns} |")

    if not comparisons[thresholds[0]].agreement.total:
        return lines
    lines.extend([
        "", "### 사람 합의 기준 오류 비교", "",
        "| 기준선 | 잘못 추천 / 사람 아님 | 놓친 추천 / 사람 추천 | 반려견 잘못 추천 | 오류 합계 |",
        "|---:|---|---|---:|---:|",
    ])
    errors = {}
    for threshold, result in comparisons.items():
        errors[threshold] = result.false_recommendations.count + result.missed_recommendations.count
        lines.append(
            f"| {threshold} | {result.false_recommendations.label()} | {result.missed_recommendations.label()} | "
            f"{result.pet_false_recommendations} | {errors[threshold]} |"
        )
    first = comparisons[thresholds[0]]
    if not (first.false_recommendations.total or first.missed_recommendations.total):
        lines.extend(["", "사람의 추천·아님 합의가 있어야 추천 기준선을 선택할 수 있다."])
        return lines
    selected = min(errors, key=lambda value: (errors[value], abs(value - PASS_THRESHOLD), value))
    lines.extend([
        "", f"잘못 추천과 놓친 추천의 합이 가장 적은 기준선은 **{selected}점**이다. "
        "동률이면 60점에 가장 가까운 값, 거리도 같으면 낮은 값을 고른다.",
    ])
    return lines


def _human_section(paired: Ratio, result: HumanComparison) -> list[str]:
    pet_goal = "통과" if result.pet_false_recommendations == 0 else "미달"
    if not result.pet_negative_count:
        pet_goal = "판정 불가"
    return [
        "## 사람 판정", "", "| 모델 최종 상태 | 사람 판정 |", "|---|---|",
        *(f"| `{status}` | {human} |" for status, human in STATUS_TO_HUMAN.items()), "",
        "두 CSV에 모두 있는 축제·유형을 독립 판정 일치율의 분모로 삼는다. 양쪽이 같은 `모르겠음`도 합의에 포함한다.",
        "서로 다른 판정은 미결로 기록하고, 모델 비교는 사람 합의와 모델 성공 기록이 모두 있는 축제·유형을 사용한다.",
        "잘못 추천의 분모는 사람 합의가 `아님`인 비교 대상이다. 사람 합의가 `추천`이고 모델 상태가 추천·조건부 외이면 놓친 추천으로 센다.", "",
        "| 지표 | 측정값 | 기준 | 판정 |", "|---|---|---|---|",
        _metric("판정자 간 일치율", paired, 80),
        _metric("사람 합의와 모델 상태 일치율", result.agreement, 80),
        _metric("잘못 추천 비율", result.false_recommendations, 10, maximum=True),
        f"| 반려견 잘못 추천 | {result.pet_false_recommendations}건 / 사람 아님 {result.pet_negative_count}건 | 0건 | {pet_goal} |",
        f"| 사람 판정 미결 | {paired.total - paired.count}건 | — | — |",
    ]


def _recheck_section(
    data: RunData, baseline: RunData | None, human_a: Judgments, human_b: Judgments, paired: Ratio, agreement: Ratio,
) -> list[str]:
    lines = ["## 별도 재확인", ""]
    if baseline is None:
        return lines + ["조정용 실행 기록과 별도 재확인 10개가 있으면 일치율의 하락이 10%p 이내인지 비교할 수 있다."]
    current_ids = set(data.manifest["festival_ids"])
    baseline_ids = set(baseline.manifest["festival_ids"])
    if current_ids & baseline_ids or len(current_ids) != 10 or len(baseline_ids) != 30:
        return lines + ["판정 불가. 중복 없는 조정용 30개와 재확인용 10개 표본이 필요하다."]
    baseline_paired, baseline_consensus = _human_consensus(baseline, human_a, human_b)
    baseline_agreement = _compare_with_human(_statuses(baseline.latest), baseline_consensus).agreement
    lines.extend(["| 기준 | 조정용 | 재확인용 | 하락 | 판정 |", "|---|---|---|---:|---|"])
    for name, before, after in (
        ("판정자 간 일치율", baseline_paired, paired), ("사람 합의와 모델 상태 일치율", baseline_agreement, agreement),
    ):
        if before.percent is None or after.percent is None:
            lines.append(f"| {name} | {before.label()} | {after.label()} | — | 판정 불가 |")
            continue
        drop = max(0.0, before.percent - after.percent)
        within_limit = 10 * before.total * after.total >= 100 * (before.count * after.total - after.count * before.total)
        lines.append(f"| {name} | {before.label()} | {after.label()} | {drop:.1f}%p | {'통과' if within_limit else '미달'} |")
    return lines


def render_report(
    data: RunData, thresholds: list[int], human_a: Judgments | None = None, human_b: Judgments | None = None,
    baseline: RunData | None = None,
) -> str:
    latest = data.latest
    statuses = _statuses(latest)
    paired, consensus = _human_consensus(data, human_a or {}, human_b or {})
    result = _compare_with_human(statuses, consensus)
    lines = [
        "# 맞춤 추천 5유형 실험 집계", "",
        f"- 표본 {len(data.manifest['festival_ids'])}개, 성공 기록이 있는 축제 {len(latest)}개",
        f"- 호출 기록 {data.attempts}건, 실패 {data.attempts - len(data.successful)}건, 건너뛴 축제 {len(data.manifest.get('skipped_festivals', {}))}개",
        f"- 모델 `{data.manifest.get('model', '—')}` · 규칙 `{data.manifest['rule_id']}` · 프롬프트 `{data.manifest.get('prompt_version', '—')}`",
        "- 유형별 추천 수, 기준선별 상태, 사람 판정과의 비교에는 축제별 마지막 성공 회차를 한 번씩 사용한다.", "",
        *_model_section(data, statuses), "",
    ]
    if human_a is not None or human_b is not None:
        lines.extend([*_human_section(paired, result), ""])
    lines.extend([
        *_threshold_section(latest, thresholds, consensus), "",
        *_recheck_section(data, baseline, human_a or {}, human_b or {}, paired, result.agreement),
    ])
    return "\n".join(lines) + "\n"


def _parse_thresholds(text: str) -> list[int]:
    try:
        values = list(dict.fromkeys(int(part) for part in text.split(",")))
    except ValueError:
        raise argparse.ArgumentTypeError("기준선을 50,60,70처럼 쉼표로 구분해 입력하세요.") from None
    if any(not 0 <= value <= 100 for value in values):
        raise argparse.ArgumentTypeError("기준선은 0~100 사이여야 합니다.")
    return values


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-dir", required=True, type=Path)
    parser.add_argument("--human-a", type=Path)
    parser.add_argument("--human-b", type=Path)
    parser.add_argument("--thresholds", type=_parse_thresholds, default="50,60,70")
    parser.add_argument("--baseline-run-dir", type=Path, help="별도 재확인 시 비교할 조정용 30개 실행 기록")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        data = read_runs(args.run_dir)
        human_a = read_human(args.human_a) if args.human_a else None
        human_b = read_human(args.human_b) if args.human_b else None
        baseline = read_runs(args.baseline_run_dir) if args.baseline_run_dir else None
        report = render_report(data, args.thresholds, human_a, human_b, baseline)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(report, encoding="utf-8")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(f"실험 기록 또는 판정표를 집계할 수 없습니다: {exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
