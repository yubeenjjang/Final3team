"""Unknown event subjects must not inherit the selected event's facts."""

from datetime import date, datetime, timezone
from unittest.mock import MagicMock, Mock

import pytest

from agents.rag import assistant_chat, edition_info
from agents.rag.search import resolve_chat_edition
from api.jobs.assistant_runner import RunInput
from api.schemas.assistant import AssistantRequest


NOW = datetime(2026, 12, 23, tzinfo=timezone.utc)


def catalogue():
    connection = MagicMock()
    cursor = connection.cursor.return_value.__enter__.return_value
    cursor.fetchall.return_value = [("fst_selected", date(2026, 12, 1), "여의도축제", False)]
    return connection, cursor


@pytest.mark.parametrize("question", [
    "눈꽃 축제 어디서 열려?",
    "벚꽃 축제 어디서 해?",
    "1월 눈꽃축제 장소 알려줘",
    "미등록 마켓 입장료 알려줘",
    "처음보는 박람회 주소는?",
    "이 축제 말고 눈꽃 축제 장소 알려줘",
])
def test_unknown_event_is_not_the_selected_edition(question):
    connection, _ = catalogue()
    assert resolve_chat_edition(connection, question=question, as_of=NOW,
                                festival_id="fst_selected") is None


@pytest.mark.parametrize("question", [
    "이 축제는 어디서 해?", "그 행사 장소 알려줘", "선택한 축제 입장료는?",
    "여기는 어디야?", "장소 알려줘", "올해 이 축제 몇 회야?",
    "축제 언제 끝나?", "행사 장소 어디야?", "축제는 어디서 해?",
    "행사 입장료 얼마야?", "올해 축제 몇 회야?", "2026년 행사 장소 알려줘",
])
def test_explicit_current_reference_and_ellipsis_keep_selection(question):
    connection, _ = catalogue()
    assert resolve_chat_edition(connection, question=question, as_of=NOW,
                                festival_id="fst_selected") == "fst_selected"


def test_named_known_event_can_still_replace_selection():
    connection, cursor = catalogue()
    cursor.fetchall.return_value.append(("fst_named", date(2026, 12, 2), "눈꽃축제", True))
    assert resolve_chat_edition(connection, question="눈꽃 축제 어디서 열려?", as_of=NOW,
                                festival_id="fst_selected") == "fst_named"


@pytest.mark.parametrize("question", [
    "눈꽃 축제 어디서 열려?", "벚꽃 축제 어디서 해?", "1월 눈꽃축제 장소 알려줘",
])
def test_unknown_subject_asks_for_identification_without_loading_old_venue(monkeypatch, question):
    connection, cursor = catalogue()
    cursor.fetchone.side_effect = AssertionError("must not load selected festival facts")
    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", "true")
    monkeypatch.setattr(assistant_chat.sessions, "_service_engine",
                        Mock(return_value=Mock(raw_connection=Mock(return_value=connection))))
    festival = Mock(side_effect=AssertionError("must clarify instead of guessing"))
    request = RunInput("unknown-event", AssistantRequest(
        request_id="unknown-event-fixture", message=question,
        context={"festival_id": "fst_selected"},
    ))
    result = assistant_chat.run_with_knowledge(request, Mock(), festival)
    assert result.answer == edition_info._EDITION_NEEDED
    assert result.selected_festival_id is None
    assert result.evidence == []
    assert request.query.context.festival_id == "fst_selected"
    festival.run.assert_not_called()


@pytest.mark.parametrize("question,answer", [
    ("축제 언제 끝나?", "2026-12-31"),
    ("행사 장소 어디야?", "선택한 축제 시험 장소"),
])
def test_bare_subject_reaches_selected_catalogue_facts(monkeypatch, question, answer):
    connection, cursor = catalogue()
    cursor.fetchone.return_value = (
        "여의도축제", date(2026, 12, 1), date(2026, 12, 31), None,
        "선택한 축제 시험 장소", "https://example.test/official", None,
    )
    monkeypatch.setenv("ASSISTANT_RAG_ENABLED", "true")
    monkeypatch.setattr(assistant_chat.sessions, "_service_engine",
                        Mock(return_value=Mock(raw_connection=Mock(return_value=connection))))
    runner = Mock()
    request = RunInput("selected-event", AssistantRequest(
        request_id="bare-subject-fixture", message=question, context={"festival_id": "fst_selected"},
    ))
    result = assistant_chat.run_with_knowledge(request, Mock(), runner)
    assert answer in result.answer
    assert result.selected_festival_id == "fst_selected"
    assert result.evidence[0].ref == "fst_selected"
    runner.run.assert_not_called()


def test_bare_subject_does_not_override_explicit_year_or_missing_selection():
    connection, _ = catalogue()
    assert resolve_chat_edition(connection, question="2025년 행사 장소 알려줘", as_of=NOW,
                                festival_id="fst_selected") is None
    assert resolve_chat_edition(connection, question="축제 언제 끝나?", as_of=NOW,
                                festival_id=None) is None
