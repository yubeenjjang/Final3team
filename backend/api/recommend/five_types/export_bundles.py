"""판정자가 사용할 축제 원문 묶음과 빈 판정표를 내보낸다."""

import argparse
import re
from collections import defaultdict
from pathlib import Path

from sqlalchemy import Connection, Engine, select

from api.ingestion.festivals.store import FESTIVAL_SOURCES
from api.recommend.five_types.questions import QUESTIONS, RULE_ID, TYPE_LABELS
from api.recommend.five_types.sample_ids import read_ids_file
from api.recommend.five_types.sources import FestivalSourceBundle, load_festival_sources
from shared.db.session import service_db_session

PERSONAL_FORM = """## 1. 개인 판정표

| 항목 | 기입 |
|---|---|
| 판정자 | ☐ 한다영　☐ 한태경 |
| 표본 단계 | ☐ 조정용 30개　☐ 별도 재확인용 10개 |
| 본 판정 표본 ID / 축제 ID | |
| 축제명 / 회차 / 행사 기간 | |
| 원문 묶음 확인값 `source_checksum` | |
| 질문표 버전 `rule_id` | `{rule_id}` |
| 공식 출처별 `source_id`·항목 ID / 수집 시각 | |
| 판정일 | |
| 확인 필요한 원문·회차 | |

| 유형 | 판정 | 근거 출처 ID·필드 / 원문 인용 | 근거 프로그램 / 이용 조건 | 모르겠음·보류 이유 / 확인할 자료 |
|---|---|---|---|---|
| 가족 적합성 | | | | |
| 친구 + 액티비티 | | | | |
| 연인 + 포토존 | | | | |
| 반려견 | | | | |
| 혼자 | | | | |

유형별로 추천 / 아님 / 모르겠음 중 하나를 고른다. 추천에 이용 조건이 있으면 근거 프로그램과 함께 적는다.
판정 이유에 필수 질문 ID를 적고, 보류한 경우 필요한 자료를 적는다.
"""


def _cell(text: str) -> str:
    return " ".join(text.splitlines()).replace("|", r"\|")


def _question_form() -> str:
    lines = [
        "## 2. 질문별 판정표", "",
        "개인 판정표와 같은 원문 묶음을 사용한다. 필수 질문은 `yes`가 필요하며, 제외 확인 질문은 `yes`이면 유형이 제외된다.", "",
        "| 유형 | ID | 질문 / 배점 | 답 `yes/no/unknown` | 출처 ID·필드 / 원문 인용 | 이용 조건 / 미확인 이유 |",
        "|---|---|---|---|---|---|",
    ]
    for question in QUESTIONS:
        label = "가족 적합성" if question.type_code == "family_relaxed" else TYPE_LABELS[question.type_code]
        marking = " · 필수" if question.required else ""
        if question.exclude_on_yes:
            marking = " · 제외 확인"
        if question.qid == "F1":
            marking += " · 성인 전용 등 어린이 참여 불가가 명시되면 `no`"
        lines.append(f"| {label} | {question.qid} | {_cell(question.text)} · {question.points}점{marking} | | | |")
    return "\n".join(lines) + "\n"


def _source_item_ids(connection: Connection, festival_id: str) -> dict[str, list[str]]:
    source = FESTIVAL_SOURCES.c
    rows = connection.execute(
        select(source.source_id, source.source_item_id)
        .where(source.festival_id == festival_id)
        .order_by(source.source_id, source.source_item_id)
    )
    by_source = defaultdict(list)
    for source_id, item_id in rows:
        by_source[source_id].append(item_id)
    return dict(by_source)


def _render_bundle(bundle: FestivalSourceBundle, item_ids: dict[str, list[str]], questions: bool) -> str:
    lines = [
        f"# {bundle.title}", "",
        f"- 행사 기간 `{bundle.start_date or '?'} ~ {bundle.end_date or '?'}`",
        f"- `festival_id` `{bundle.festival_id}`",
        f"- `source_checksum` `{bundle.source_checksum}`",
        f"- `rule_id` `{RULE_ID}`", "",
        "## 공식 원문 자료", "",
    ]
    for item in bundle.items:
        collected = item.fetched_at.isoformat() if item.fetched_at else "기록 없음"
        linked_ids = ", ".join(item_ids.get(item.source_id, [])) or "기록 없음"
        # 원문에 코드 펜스가 있어도 Markdown에서 원문 전체를 그대로 표시한다.
        fence = "`" * max(3, 1 + max((len(match) for match in re.findall(r"`+", item.text)), default=0))
        lines.extend([
            f"### `source_id={item.source_id}` · `field={item.field}`", "",
            f"- 연결 항목 ID `{linked_ids}`",
            f"- 수집 시각 `{collected}`", "",
            fence, item.text, fence, "",
        ])
    missing = ", ".join(bundle.missing_fields) or "(없음)"
    lines.extend(["## 빈 필드 목록", "", missing, "", PERSONAL_FORM.format(rule_id=RULE_ID)])
    if questions:
        lines.extend(["", _question_form()])
    return "\n".join(lines)


def export_bundles(connection: Connection, ids: list[str], out: Path, question_ids: set[str]) -> None:
    out.mkdir(parents=True, exist_ok=True)
    if any(out.iterdir()):
        raise FileExistsError(f"판정표는 비어 있는 디렉터리에 저장해야 합니다: {out}")
    index = ["# 판정자용 원문 묶음", "", "| 번호 | 축제명 | festival_id | source_checksum |", "|---:|---|---|---|"]
    skipped = []
    width = max(2, len(str(len(ids))))
    for number, festival_id in enumerate(ids, start=1):
        bundle = load_festival_sources(connection, festival_id)
        if bundle is None or not bundle.items:
            reason = "FESTIVAL_NOT_FOUND" if bundle is None else "NO_SOURCE_TEXT"
            skipped.append(f"| {number} | {_cell(festival_id)} | {reason} |")
            continue
        if Path(festival_id).name != festival_id:
            raise ValueError("축제 ID를 원문 묶음의 파일 이름에 사용할 수 없습니다.")
        filename = f"{number:0{width}d}_{festival_id}.md"
        markdown = _render_bundle(bundle, _source_item_ids(connection, festival_id), festival_id in question_ids)
        with (out / filename).open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(markdown)
        index.append(f"| {number} | {_cell(bundle.title)} | `{festival_id}` | `{bundle.source_checksum}` |")
    if skipped:
        index.extend(["", "## 건너뛴 축제", "", "| 번호 | festival_id | 사유 |", "|---:|---|---|", *skipped])
    with (out / "index.md").open("x", encoding="utf-8") as stream:
        stream.write("\n".join(index) + "\n")


def main(argv: list[str] | None = None, *, engine: Engine | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ids-file", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--question-ids-file", type=Path)
    args = parser.parse_args(argv)
    try:
        ids = read_ids_file(args.ids_file)
        question_ids = set(read_ids_file(args.question_ids_file)) if args.question_ids_file else set()
        if engine is not None:
            with engine.connect() as connection:
                export_bundles(connection, ids, args.out, question_ids)
        else:
            with service_db_session() as session:
                export_bundles(session.connection(), ids, args.out, question_ids)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
