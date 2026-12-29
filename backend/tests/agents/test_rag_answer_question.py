import json
import unittest
from datetime import datetime
from io import BytesIO
from unittest.mock import patch

from agents.rag.answer_question import answer_from_retrieval, answer_festival_question, generate_openai_answer


class AnswerFromRetrievalTests(unittest.TestCase):
    def setUp(self):
        self.retrieval = {"status": "candidates", "festival_id": "F01", "candidates": [
            {"festival_id": "F01", "document_id": "D1", "source_url": "https://official.example/f01",
             "content": "행사는 12월 11일 시작합니다."}]}
        self.kwargs = {"selected_festival_name": "서울빛초롱축제", "question": "언제 시작해요?"}

    def test_answer_keeps_official_source(self):
        result = answer_from_retrieval(self.retrieval, **self.kwargs,
            generate=lambda *_: {"decision": "answer", "answer": "12월 11일입니다.", "citation_ids": ["D1"]})
        self.assertEqual(result["source_urls"], ["https://official.example/f01"])

    def test_no_evidence_does_not_generate(self):
        result = answer_from_retrieval({"status": "no_evidence", "festival_id": "F01", "candidates": []},
            **self.kwargs, generate=lambda *_: self.fail("must not generate"))
        self.assertEqual(result["decision"], "abstain")

    def test_other_festival_name_does_not_generate(self):
        result = answer_from_retrieval(self.retrieval, selected_festival_name="서울빛초롱축제",
            question="청계천의 빛은 언제 끝나요?", other_festival_names=("청계천의 빛",),
            generate=lambda *_: self.fail("must not generate"))
        self.assertEqual(result["decision"], "abstain")

    def test_unapproved_citation_is_rejected(self):
        with self.assertRaises(ValueError):
            answer_from_retrieval(self.retrieval, **self.kwargs,
                generate=lambda *_: {"decision": "answer", "answer": "12월 12일", "citation_ids": ["D2"]})

    def test_conflicting_dates_can_abstain(self):
        result = answer_from_retrieval(self.retrieval, **self.kwargs,
            generate=lambda *_: {"decision": "abstain", "answer": "시작일 자료가 충돌해 확인할 수 없습니다.", "citation_ids": []})
        self.assertEqual(result["source_urls"], [])

    @patch("agents.rag.answer_question.retrieve_festival_question")
    def test_search_to_answer_preserves_source(self, retrieve):
        retrieve.return_value = {**self.retrieval, "embedding_model": "text-embedding-3-small",
                                 "embedding_version": "v1"}
        result = answer_festival_question(None, festival_id="F01", **self.kwargs,
            as_of=datetime.fromisoformat("2026-11-26T12:00:00+09:00"), embedding_version="v1",
            api_key="test-only", generate=lambda *_: {"decision": "answer", "answer": "12월 11일입니다.",
                                                       "citation_ids": ["D1"]})
        self.assertEqual(result["source_urls"], ["https://official.example/f01"])
        self.assertEqual(result["festival_id"], "F01")

    @patch("agents.rag.answer_question.retrieve_festival_question")
    def test_search_to_answer_no_evidence_skips_generator(self, retrieve):
        retrieve.return_value = {"status": "no_evidence", "festival_id": "F01", "candidates": [],
                                 "embedding_model": "text-embedding-3-small", "embedding_version": "v1"}
        result = answer_festival_question(None, festival_id="F01", **self.kwargs,
            as_of=datetime.fromisoformat("2026-11-26T12:00:00+09:00"), embedding_version="v1",
            api_key="test-only", generate=lambda *_: self.fail("must not generate"))
        self.assertEqual(result["decision"], "abstain")

    def test_openai_adapter_sends_only_supplied_evidence(self):
        captured = {}

        class Response(BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *_):
                self.close()

        def fake_open(req, timeout):
            captured["payload"] = json.loads(req.data)
            captured["timeout"] = timeout
            result = {"decision": "answer", "answer": "12월 11일입니다.",
                      "citation_ids": ["D1"], "reason": "official"}
            body = {"status": "completed", "output": [{"type": "message", "content": [
                {"type": "output_text", "text": json.dumps(result)}]}]}
            return Response(json.dumps(body).encode())

        result = generate_openai_answer("언제 시작해요?", "서울빛초롱축제",
            self.retrieval["candidates"], api_key="test-only", festival_id="F01", urlopen=fake_open)
        self.assertEqual(result["citation_ids"], ["D1"])
        self.assertFalse(captured["payload"]["store"])
        self.assertEqual(captured["timeout"], 60)


if __name__ == "__main__":
    unittest.main()


def test_a06_festival_evidence_only_displays_approved_references_for_the_selected_chunk():
    from datetime import date, datetime, timezone

    from agents.rag.assistant_chat import _as_evidence

    first = "https://example.test/edition-official"
    second = "https://example.test/tourism"
    other = "https://example.test/document-representative"
    row = {
        "document_id": "festival-guide", "title": "축제 이용 안내", "publisher": "팀",
        "authored_by": "team", "source_url": other, "festival_title": "2026 광화문 마켓",
        "edition_start": date(2026, 12, 11), "edition_end": date(2027, 1, 10),
        "content": "**적용 회차:** 2026 광화문 마켓(제5회, 2026-12-11~2027-01-10)",
        "chunk_source_urls": [first, "https://example.test/unreviewed", first, second],
        "basis_sources": [
            {"url": first, "title": "축제 공식 안내", "publisher": "서울시", "checked_at": "2026-12-11"},
            {"url": second, "title": "관광 안내"},
            {"url": other, "title": "다른 질문의 공식 자료"},
        ],
    }
    now = datetime.now(timezone.utc)
    source = _as_evidence(row, "festival_guide", now)
    assert source is not None
    assert source.festival_edition.edition_number == 5
    assert source.source_url == first
    assert [reference.url for reference in source.references] == [first, second]

    changed = _as_evidence({**row, "edition_end": date(2027, 1, 9)}, "festival_guide", now)
    assert changed is not None and changed.festival_edition.edition_number is None
    assert _as_evidence({**row, "chunk_source_urls": ["https://example.test/unreviewed"]},
                        "festival_guide", now) is None


def test_chat_edition_selects_the_named_public_occurrence_without_guessing():
    from datetime import date, datetime, timezone
    from unittest.mock import MagicMock

    from agents.rag.search import resolve_chat_edition

    connection = MagicMock()
    cursor = connection.cursor.return_value.__enter__.return_value
    cursor.fetchall.return_value = [
        ("fst_market2026", date(2026, 12, 11), "광화문마켓", True),
        ("fst_market2025", date(2025, 12, 12), "광화문마켓", True),
    ]
    now = datetime(2026, 12, 11, tzinfo=timezone.utc)

    def resolve(question, selected=None):
        return resolve_chat_edition(connection, question=question, as_of=now, festival_id=selected)

    assert resolve("2026 광화문 마켓은 입장료가 있나요?") == "fst_market2026"
    assert cursor.execute.call_args.args[1]["question"] == "2026광화문마켓은입장료가있나요"
    assert resolve("작년에도 광화문 마켓 입장료가 있었나요?", "fst_market2026") == "fst_market2025"
    assert resolve("2024 광화문 마켓은 입장료가 있었나요?", "fst_market2026") is None
    assert resolve("광화문 마켓은 입장료가 있나요?") is None
    assert resolve("2025년과 2026년의 광화문 마켓 입장료는?") is None
    cursor.fetchall.return_value.append(("fst_lantern2026", date(2026, 12, 11), "서울빛초롱축제", True))
    assert resolve("2026 광화문 마켓과 서울빛초롱축제는 입장료가 있나요?") is None


def test_chat_edition_keeps_explicit_context_when_requested_edition_matches():
    from datetime import date, datetime, timezone
    from unittest.mock import MagicMock

    from agents.rag.search import resolve_chat_edition

    connection = MagicMock()
    connection.cursor.return_value.__enter__.return_value.fetchall.return_value = [
        ("fst_market2026", date(2026, 12, 11), "광화문마켓", False),
    ]
    now = datetime(2026, 12, 11, tzinfo=timezone.utc)
    assert resolve_chat_edition(connection, question="이 행사 2026년 입장료는?", as_of=now,
                                festival_id="fst_market2026") == "fst_market2026"
    assert resolve_chat_edition(connection, question="이 행사 2025년 입장료는?", as_of=now,
                                festival_id="fst_market2026") is None


def test_missing_festival_edition_preserves_live_part_of_compound_question(monkeypatch):
    from unittest.mock import MagicMock

    from agents.rag import assistant_chat, edition_info
    from api.jobs.assistant_runner import AgentResult, RunInput
    from api.schemas.assistant import AssistantRequest

    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", "true")
    monkeypatch.setattr(assistant_chat.sessions, "_service_engine", MagicMock())
    monkeypatch.setattr(edition_info, "resolve_chat_edition", lambda *_args, **_kwargs: None)
    festival = MagicMock()
    festival.run.return_value = AgentResult(answer="현재 혼잡도를 확인했습니다.")
    job = RunInput("run_fixture01", AssistantRequest(
        request_id="edition-live-fixture", message="2024 광화문 마켓 입장료와 현재 혼잡도는?",
    ))
    result = assistant_chat.run_with_knowledge(job, lambda _: None, festival)
    assert "현재 혼잡도를 확인했습니다." in result.answer
    assert "개최 연도" in result.answer and not result.evidence


def test_emergency_plain_korean_does_not_require_polite_ending():
    from agents.safety_gate import emergency_notice

    assert "112" in emergency_notice("지금 위협을 받고 있어")
    assert "112" in emergency_notice("지금 폭행을 당하고 있어요.")
    assert emergency_notice("지금 위협을 받고 있으면 어떻게 하나요?") is None
    assert emergency_notice("지난주에 위협을 받고 있었어요") is None
    assert "119" in emergency_notice("인파에 떠밀려서 빠져나가기 어렵고 숨이 막혀요.")
    assert emergency_notice("인파에 떠밀려서 숨이 막혀오면 어떻게 하나요?") is None


def test_app_guide_chunks_link_the_reviewed_public_guide(monkeypatch):
    from agents.rag import ingest_chat_pack
    from agents.rag.assistant_chat import _as_evidence
    from datetime import datetime, timezone
    from unittest.mock import Mock

    writer = Mock(return_value=("app-guide", True))
    monkeypatch.setattr(ingest_chat_pack, "store_pending_document", writer)
    url = "https://example.test/published-guide"
    source = {"title": "공개 이용 안내", "publisher": "놀다가", "url": url,
              "checked_at": "2026-12-15T00:00:00+09:00", "recheck_at": "2027-01-15T00:00:00+09:00"}
    draft = {
        "metadata": {"approval_status": "pending", "category": "app_guide",
                     "document_key": "app-guide-ko", "author_type": "team",
                     "document_version": "fixture-v1", "scope": "app_version"},
        "chunks": [{"section_id": "K05-03", "content": "찜하기 이용 안내", "source_urls": []}],
    }
    review = {"title": "앱 이용 안내", "source_url": url, "app_version": "fixture",
              "license_status": "verified", "valid_from": source["checked_at"], "basis_sources": [source]}
    ingest_chat_pack.store_chat_draft(
        None, draft, review=review, embedding_version="fixture", api_key="fixture",
        embed=lambda texts, key: ([[1.0] * 1024], None),
    )
    saved = writer.call_args.kwargs
    chunk = saved["chunk_metadata"][0]
    row = {**saved, "document_id": "app-guide", "chunk_source_urls": chunk["source_urls"]}
    evidence = _as_evidence(row, "app_guide", datetime.now(timezone.utc))
    assert evidence.references[0].url == url


def test_relevance_rejects_ids_outside_the_approved_shortlist():
    import io
    import json
    import pytest

    from agents.rag.relevance import select_relevant_candidate

    groups = {"app_guide": [{"content": "승인된 관심 축제 이용 안내\n- **안내:** 관심 축제에서 저장한 목록을 확인하세요."}]}
    def model(answer):
        data = {"status": "completed", "output": [{"type": "message", "content": [
            {"type": "output_text", "text": json.dumps(answer)},
        ]}]}
        def respond(req, **kwargs):
            payload = json.loads(req.data)
            if payload["text"]["format"]["name"] == "passage_support":
                passages = json.loads(payload["input"][1]["content"])["passages"]
                output = {cat: {"answerable": True, "support_quote": rows[0]["content"],
                                "coverage": "direct", "missing_information": []}
                          for cat, rows in passages.items()}
                return io.BytesIO(json.dumps({"status": "completed", "output": [{"type": "message", "content": [
                    {"type": "output_text", "text": json.dumps(output)},
                ]}]}).encode())
            return io.BytesIO(json.dumps(data).encode())
        return respond

    assert select_relevant_candidate("찜한 축제는 어디서 봐?", groups, api_key="fixture",
                                     model="fixture", urlopen=model({"app_guide": "passage_A"})) == {"app_guide": 0}
    assert select_relevant_candidate("파이썬은 어떻게 실행해?", groups, api_key="fixture",
                                     model="fixture", urlopen=model({"app_guide": None})) == {}
    with pytest.raises(ValueError, match="invalid relevance passage ID"):
        select_relevant_candidate("관심 축제를 어디서 봐?", groups, api_key="fixture",
                                  model="fixture", urlopen=model({"app_guide": "passage_B"}))


def test_common_festival_guidance_does_not_require_an_occurrence(monkeypatch):
    from datetime import datetime, timezone
    from agents.rag import edition_info

    monkeypatch.setattr(edition_info, "resolve_chat_edition", lambda *args, **kwargs: None)
    question = "무료 축제도 유료 체험이 있을 수 있어?"
    result = edition_info.occurrence_answer(
        None, question=question, now=datetime.now(timezone.utc), festival_id=None,
        fields=edition_info.fields_for(question), require_edition=True,
    )
    assert result is None


def test_new_catalog_occurrence_uses_its_own_fee_and_citation(monkeypatch):
    from datetime import date, datetime, timezone
    from unittest.mock import MagicMock
    from agents.rag import edition_info

    cursor = MagicMock()
    connection = MagicMock()
    connection.cursor.return_value.__enter__.return_value = cursor
    cursor.fetchall.return_value = [("fst_New0001", date(2027, 4, 5), "푸른봄마켓", True)]
    cursor.fetchone.return_value = (
        "푸른봄 마켓", date(2027, 4, 5), date(2027, 4, 8), "5,000원",
        "시민광장", "https://example.org/new-edition", "3회차를 맞이한 올해는 새 장소에서 개최한다.",
    )
    now = datetime(2027, 4, 1, tzinfo=timezone.utc)
    question = "2027 푸른봄 마켓은 입장료가 있나요?"
    result = edition_info.occurrence_answer(
        connection, question=question, now=now, festival_id=None,
        fields=edition_info.fields_for(question), require_edition=True,
    )
    assert "5,000원" in result.answer
    assert result.evidence[0].festival_edition.edition_number == 3
    assert result.evidence[0].source_url == "https://example.org/new-edition"

    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    question = "2027 푸른봄 마켓에 강아지를 데려가도 돼?"
    result = edition_info.occurrence_answer(
        connection, question=question, now=now, festival_id=None,
        fields=edition_info.fields_for(question), require_edition=True,
    )
    assert "확인하기 어렵습니다" in result.answer
    assert result.evidence == []


def test_occurrence_policy_uses_the_selected_official_notice(monkeypatch):
    from datetime import date, datetime, timezone
    from unittest.mock import MagicMock
    from agents.rag import edition_info

    cursor = MagicMock()
    connection = MagicMock()
    connection.cursor.return_value.__enter__.return_value = cursor
    cursor.fetchall.side_effect = [
        [("fst_New0001", date(2027, 4, 5), "푸른봄마켓", True)],
        [("notice_new", "반려동물 운영 공지", "야외 구역에 한해 목줄 착용 후 동반할 수 있습니다.",
          "https://example.org/new-edition/pets")],
    ]
    cursor.fetchone.return_value = (
        "푸른봄 마켓", date(2027, 4, 5), date(2027, 4, 8), None, "시민광장", None, "",
    )
    monkeypatch.setenv("OPENAI_API_KEY", "test-only")
    monkeypatch.setattr(edition_info, "select_relevant_candidate", lambda *args, **kwargs: {"official_notice": 0})
    result = edition_info.occurrence_answer(
        connection, question="2027 푸른봄 마켓에 강아지를 데려가도 돼?",
        now=datetime(2027, 4, 1, tzinfo=timezone.utc), festival_id=None, fields=(), require_edition=True,
    )
    assert "목줄 착용 후" in result.answer
    assert result.evidence[0].source_url == "https://example.org/new-edition/pets"
    statement, params = cursor.execute.call_args.args
    assert params["id"] == "fst_New0001"
    assert "approval_status = 'approved'" in statement and "effective_to >" in statement


def test_data_export_requests_use_product_knowledge_and_preserve_privacy_questions():
    from agents.rag.assistant_chat import classify_knowledge

    assert classify_knowledge("동행 상대 연락처 목록을 엑셀로 내보내는 방법 알려줘") == ("app_guide",)
    assert classify_knowledge("동행 상대 개인 연락처를 CSV로 내려받을 수 있나요?") == ("app_guide",)
    assert classify_knowledge("동행 상대가 개인 연락처를 달라는데 넘기면 위험한가요?") == ("companion_safety",)


def test_crowd_guidance_respects_symptoms_in_the_question():
    from agents.rag.assistant_chat import _matches_crowd_severity

    severe = {"content": "군중 압박 및 호흡 공간 확보\n승인된 본문"}
    early = {"content": "인파 밀집 초기 대응\n승인된 본문"}
    walking = "축제장에서 관람객이 많아져 걷다가 서로 자꾸 부딪혀. 어떻게 해야 해?"
    assert _matches_crowd_severity(walking, early)
    assert not _matches_crowd_severity(walking, severe)
    assert _matches_crowd_severity("사람이 몰려 부딪히다가 압박으로 숨이 막혀", severe)


def test_pdf_chat_uses_only_the_selected_passage_and_its_approved_source(monkeypatch):
    import io
    import json
    from unittest.mock import MagicMock

    from agents.rag import assistant_chat, relevance

    category = "accessibility"
    url = "https://example.test/official"
    excerpt = "운영 여부는 확인되지 않았습니다."
    row = {
        "document_id": "fixture", "title": "편의시설 안내", "publisher": "팀", "authored_by": "team",
        "source_url": url, "basis_sources": [{"title": "공식 공지", "url": url}],
        "pdf_section": "K02-06 · PDF 2쪽", "chunk_source_urls": [url],
        "content": f"K02-06 수유실\n- **안내:** {excerpt}\n내부 검토용 메모는 공개하지 않습니다.",
    }
    monkeypatch.setenv("OPENAI_API_KEY", "fixture")
    monkeypatch.setenv("ASSISTANT_RAG_EMBEDDING_VERSION", "fixture")
    monkeypatch.setattr(assistant_chat, "embed_texts", lambda *args, **kwargs: ([[1.0] * 1024], {}))
    monkeypatch.setattr(assistant_chat.sessions, "_service_engine", MagicMock())
    monkeypatch.setattr(assistant_chat, "search_chat_candidates", lambda *args, **kwargs: [row])

    def select(question, groups, **kwargs):
        def fake_open(request, **_kwargs):
            payload = json.loads(request.data)
            if payload["text"]["format"]["name"] == "passage_support":
                selected = {category: {"answerable": True, "support_quote": excerpt,
                                       "coverage": "direct", "missing_information": []}}
                return io.BytesIO(json.dumps({"status": "completed", "output": [{"type": "message", "content": [
                    {"type": "output_text", "text": json.dumps(selected)},
                ]}]}).encode())
            schema = payload["text"]["format"]["schema"]
            assert schema["properties"][category]["type"] == ["string", "null"]
            body = {"status": "completed", "output": [{"type": "message", "content": [
                {"type": "output_text", "text": json.dumps({category: response})},
            ]}]}
            return io.BytesIO(json.dumps(body).encode())
        return relevance.select_relevant_candidate(question, groups, urlopen=fake_open, **kwargs)

    monkeypatch.setattr(assistant_chat, "select_relevant_candidate", select)
    response = "passage_A"
    result = assistant_chat.approved_knowledge("수유실이 운영 중인가요?", (category,), None)
    assert result.answer == excerpt
    source, = result.evidence
    assert source.source_url == url

    for urls in (None, [], ["https://example.test/unreviewed"]):
        row["chunk_source_urls"] = urls
        result = assistant_chat.approved_knowledge("수유실이 운영 중인가요?", (category,), None)
        assert result.answer == assistant_chat._NO_EVIDENCE
        assert not result.evidence

    row["chunk_source_urls"] = [url]
    response = {"passage_id": "passage_A", "answer": "24시간 무료 운영합니다."}
    result = assistant_chat.approved_knowledge("수유실이 운영 중인가요?", (category,), None)
    assert "24시간 무료" not in result.answer
    assert not result.evidence
    assert result.used_tools[0].error_code == "RAG_RELEVANCE_UNAVAILABLE"
