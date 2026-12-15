import re
from pathlib import Path

from sqlalchemy import create_engine

from api.recommend.five_types import QUESTIONS, FakeLLM
from api.recommend.five_types.cli import run_cli
from api.recommend.five_types.export_bundles import main
from tests.recommend.test_five_types import _full_response


def test_export_contains_the_same_deduplicated_sources_as_the_llm(tmp_path: Path) -> None:
    engine = create_engine("sqlite://")
    text = "원문 첫 줄\n둘째 줄 | ```\n"
    with engine.begin() as connection:
        connection.exec_driver_sql("""
            CREATE TABLE festivals (festival_id, title, start_date, end_date, summary)
        """)
        connection.exec_driver_sql("""
            CREATE TABLE festival_source_texts (festival_id, source_id, field, text, raw_checksum, fetched_at)
        """)
        connection.exec_driver_sql("""
            CREATE TABLE festival_sources (festival_id, source_id, source_item_id)
        """)
        connection.exec_driver_sql("INSERT INTO festivals VALUES (?, ?, NULL, NULL, ?)", [
            ("fst_FIRST", "첫 번째 | 축제", "원문이 있으므로 쓰지 않는 소개"),
            ("fst_SECOND", "두 번째 축제", "소개를 원문으로 보강"),
            ("fst_EMPTY", "빈 축제", " "),
        ])
        connection.exec_driver_sql("INSERT INTO festival_source_texts VALUES (?, ?, ?, ?, ?, NULL)", [
            ("fst_FIRST", "tourapi", "overview", text, "same"),
            ("fst_FIRST", "tourapi", "subevent", text, "duplicate"),
            ("fst_FIRST", "seoul_culture", "USE_TRGT", "누구나", "seoul"),
        ])
        connection.exec_driver_sql("INSERT INTO festival_sources VALUES (?, ?, ?)", [
            ("fst_FIRST", "tourapi", "102030"), ("fst_FIRST", "seoul_culture", "500"),
        ])
    ids_file = tmp_path / "ids.txt"
    ids_file.write_text("fst_FIRST\nfst_MISSING\nfst_SECOND\nfst_EMPTY\n", encoding="utf-8")
    question_ids = tmp_path / "questions.txt"
    question_ids.write_text("fst_FIRST # 추가 작성\n", encoding="utf-8")
    out = tmp_path / "bundles"
    assert main(["--ids-file", str(ids_file), "--out", str(out), "--question-ids-file", str(question_ids)], engine=engine) == 0

    llm = FakeLLM(_full_response({}))
    result = run_cli(["--legacy", "--ids-file", str(ids_file), "--max-calls", "4", "--dry-run"], llm_client=llm, engine=engine)
    index = (out / "index.md").read_text(encoding="utf-8")
    assert set(path.name for path in out.iterdir()) == {"01_fst_FIRST.md", "03_fst_SECOND.md", "index.md"}
    assert "| 2 | fst_MISSING | FESTIVAL_NOT_FOUND |" in index
    assert "| 4 | fst_EMPTY | NO_SOURCE_TEXT |" in index

    for call_index, row_index, filename in [(0, 0, "01_fst_FIRST.md"), (1, 2, "03_fst_SECOND.md")]:
        markdown = (out / filename).read_text(encoding="utf-8")
        user_prompt = llm.calls[call_index][1]
        checksum = result["runs"][0]["festivals"][row_index]["source_checksum"]
        assert checksum in index and f"`source_checksum` `{checksum}`" in markdown
        items = re.findall(r"^### `source_id=(.*?)` · `field=(.*?)`\n\n.*?^(`{3,})\n(.*?)\n\3$", markdown, re.M | re.S)
        assert "\n".join(f"--- source_id={sid} | field={field} ---\n{source}" for sid, field, _, source in items) == (
            user_prompt.split("[공식 원문 자료]\n", 1)[1].split("\n\n[정보 없음", 1)[0]
        )
        missing = user_prompt.split("[정보 없음 (비어 있는 필드)]\n", 1)[1].split("\n", 1)[0]
        assert f"## 빈 필드 목록\n\n{missing}\n" in markdown
        assert "## 1. 개인 판정표" in markdown and "| 가족 적합성 | | | | |" in markdown
        assert all(word not in markdown for word in ("decision", "gpt-6.2-sol", "recommended", "coverage"))
        if call_index == 0:
            assert "연결 항목 ID `102030`" in markdown and "수집 시각 `기록 없음`" in markdown
            assert "## 2. 질문별 판정표" in markdown
            assert all(f"| {question.qid} |" in markdown for question in QUESTIONS)
        else:
            assert "## 2. 질문별 판정표" not in markdown
