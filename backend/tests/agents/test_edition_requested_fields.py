"""D-009: requested catalogue fields must survive Korean compound phrasing."""

from datetime import date, datetime, timezone
from unittest.mock import MagicMock, Mock

import pytest

from agents.fixed_guidance import COURSE_GUIDANCE
from agents.rag import assistant_chat, edition_info
from api.jobs.assistant_runner import RunInput
from api.schemas.assistant import AssistantRequest


REPORTED = [
    "해운대 빛축제 일정이랑 장소, 입장료 알려줘",
    "양평빙송어축제는 언제 어디서 하고 입장료는 얼마야?",
    "광화문 마켓은 언제 어디서 하고 입장료는 얼마야?",
]


@pytest.mark.parametrize("question", REPORTED + [
    "이 축제 일정과 장소, 입장료를 알려주세요",
    "축제는 언제 어디에서 하나요? 입장료도 알려줘",
    "이 축제 언제 어디서 해? 입장료는?",
    "2027 푸른봄 마켓 언제 어디서 하는지 입장료까지 알려줘",
])
def test_compound_requests_extract_all_factual_fields(question):
    assert edition_info.fields_for(question) == ("fee", "dates", "venue")


@pytest.mark.parametrize("question,fields", [
    ("이 축제 일정 알려줘", ("dates",)),
    ("일정이 어떻게 돼?", ("dates",)),
    ("언제 어디서 하고 있어?", ("dates", "venue")),
    ("언제 어디서 하나요?", ("dates", "venue")),
    ("언제 어디서 하는지 알려줘", ("dates", "venue")),
    ("언제 어디에서 해요?", ("dates", "venue")),
    ("개최 기간과 주소 알려줘", ("dates", "venue")),
    ("행사장은 어디야?", ("venue",)),
    ("개최 회차와 종료 날짜 알려줘", ("dates", "round")),
    ("입장료는 어디서 확인해?", ("fee",)),
    ("주차는 어디서 확인해?", ()),
])
def test_single_fields_and_lookup_method_are_distinct(question, fields):
    assert edition_info.fields_for(question) == fields


def catalogue(monkeypatch, title="푸른봄 마켓", official_url="https://example.org/official", venue="시민광장"):
    cursor = MagicMock()
    connection = MagicMock()
    connection.cursor.return_value.__enter__.return_value = cursor
    # Use the real occurrence resolver with a matching published row.
    compact_title = title.replace(" ", "")
    cursor.fetchall.return_value = [("fst_123456", date(2027, 1, 3), compact_title, True)]
    cursor.fetchone.return_value = (
        title, date(2027, 1, 3), date(2027, 1, 10), "무료",
        venue, official_url, "공개 시험용 축제 자료",
    )
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    return connection


@pytest.mark.parametrize("selected", [None, "fst_123456"])
@pytest.mark.parametrize("question,title", list(zip(REPORTED, ("해운대 빛축제", "양평빙송어축제", "광화문 마켓"))))
def test_a06_returns_dates_venue_fee_and_source_without_model(monkeypatch, selected, question, title):
    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", "true")
    connection = catalogue(monkeypatch, title=title)
    engine = MagicMock()
    engine.raw_connection.return_value = connection
    monkeypatch.setattr(assistant_chat.sessions, "_service_engine", lambda: engine)
    notice = Mock(side_effect=AssertionError("complete catalogue answer needs no notice/model"))
    monkeypatch.setattr(edition_info, "_find_notice", notice)
    festival = Mock()
    festival.run.side_effect = AssertionError("no model or live API for these facts")
    job = RunInput("run_d009", AssistantRequest(
        request_id="d009-catalogue", message=question,
        context={"festival_id": selected},
    ))
    result = assistant_chat.run_with_knowledge(job, Mock(), festival)
    assert "2027-01-03" in result.answer and "2027-01-10" in result.answer
    assert "시민광장" in result.answer and "무료" in result.answer
    assert "확인하기 어렵습니다" not in result.answer
    assert result.selected_festival_id == "fst_123456"
    assert result.evidence[0].source_url == "https://example.org/official"
    assert result.evidence[0].ref == "fst_123456"
    festival.run.assert_not_called()
    notice.assert_not_called()


@pytest.mark.parametrize("url", [None, "", "http://example.org/unverified", "https://fixture-user@example.org/guide"])
def test_missing_or_untrusted_source_does_not_expose_catalogue_facts(monkeypatch, url):
    connection = catalogue(monkeypatch, official_url=url)
    result = edition_info.occurrence_answer(
        connection, question="푸른봄 마켓 일정이랑 장소, 입장료 알려줘",
        now=datetime(2027, 1, 1, tzinfo=timezone.utc), festival_id=None,
        fields=("fee", "dates", "venue"), require_edition=True,
    )
    assert "확인하기 어렵습니다" in result.answer
    assert "2027-01-03" not in result.answer
    assert "시민광장" not in result.answer and "무료" not in result.answer
    assert result.evidence == []


def test_missing_requested_venue_is_not_filled_by_a_model(monkeypatch):
    connection = catalogue(monkeypatch, venue=None)
    result = edition_info.occurrence_answer(
        connection, question="푸른봄 마켓 일정이랑 장소, 입장료 알려줘",
        now=datetime(2027, 1, 1, tzinfo=timezone.utc), festival_id=None,
        fields=("fee", "dates", "venue"), require_edition=True,
    )
    assert "2027-01-03" in result.answer and "무료" in result.answer
    assert "확인하기 어렵습니다" in result.answer
    assert "시민광장" not in result.answer


@pytest.mark.parametrize("enabled", ["true", "false"])
@pytest.mark.parametrize("question", ["축제 여행 일정 짜줘", "1박2일 여행 일정 만들어줘"])
def test_schedule_generation_keeps_fixed_unsupported_guidance(monkeypatch, enabled, question):
    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", enabled)
    database = Mock(side_effect=AssertionError("no catalogue access for itinerary generation"))
    monkeypatch.setattr(assistant_chat.sessions, "_service_engine", database)
    festival = Mock()
    festival.run.side_effect = AssertionError("no model for unsupported itinerary generation")
    result = assistant_chat.run_with_knowledge(
        RunInput("run_d009_course", AssistantRequest(request_id="d009-course", message=question)),
        Mock(), festival,
    )
    assert result.answer == COURSE_GUIDANCE
    database.assert_not_called()
    festival.run.assert_not_called()
