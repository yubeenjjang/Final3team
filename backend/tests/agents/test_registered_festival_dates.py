"""Registered dates require collection provenance without weakening other fields."""
from datetime import date, datetime, timezone
from unittest.mock import MagicMock

import pytest

from agents.rag import edition_info

NOW = datetime(2027, 1, 1, 9, tzinfo=timezone.utc)
FETCHED = datetime(2026, 12, 30, 5, tzinfo=timezone.utc)
UPDATED = datetime(2026, 12, 29, 3, tzinfo=timezone.utc)
SOURCE = ("tourapi", "한국관광공사 TourAPI", "한국관광공사",
          "https://apis.data.go.kr/B551011/KorService2/detailCommon2?contentId=123", FETCHED, UPDATED, "verified", False)


def run(monkeypatch, *, sources=None, fields=("dates",), url=None, ends=date(2027, 1, 10)):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    connection = MagicMock()
    cursor = connection.cursor.return_value.__enter__.return_value
    cursor.fetchall.side_effect = [
        [("fst_123456", date(2027, 1, 3), "푸른봄마켓", True)],
        [SOURCE] if sources is None else sources,
    ]
    cursor.fetchone.return_value = (
        "푸른봄 마켓", date(2027, 1, 3), ends, "무료", "시민광장", url, "합성 자료",
    )
    result = edition_info.occurrence_answer(
        connection, question="푸른봄 마켓 일정이랑 장소, 입장료 알려줘",
        now=NOW, festival_id=None, fields=fields, require_edition=True,
    )
    return result, cursor


@pytest.mark.parametrize("url", [None, "", "http://example.org/official"])
def test_dates_with_public_provenance_are_labelled(monkeypatch, url):
    result, cursor = run(monkeypatch, url=url)
    assert "등록 정보 기준" in result.answer
    assert "2027-01-03" in result.answer and "2027-01-10" in result.answer
    assert "한국관광공사" in result.answer and SOURCE[3] in result.answer
    assert "수집 확인 시각: 2026-12-30T14:00:00+09:00" in result.answer
    assert "원본 갱신 시각: 2026-12-29T12:00:00+09:00" in result.answer
    assert "일정은 변경될 수" in result.answer
    assert "확인하기 어렵습니다" not in result.answer
    assert result.evidence[0].source_url == SOURCE[3]
    assert result.evidence[0].festival_edition.starts_on == date(2027, 1, 3)
    sql, params = cursor.execute.call_args.args
    assert params == {"id": "fst_123456"}
    assert "festival_review_queue" in sql and "date_unclear" in sql
    assert "festival_change_history" in sql and "latest.actor" in sql


def changed(index, value):
    row = list(SOURCE)
    row[index] = value
    return tuple(row)


@pytest.mark.parametrize("sources", [
    [], [SOURCE, SOURCE],
    [changed(0, "unknown")], [changed(1, "")], [changed(2, None)],
    [changed(3, None)], [changed(3, "http://apis.data.go.kr/item")],
    [changed(3, "https://apis.data.go.kr.evil.example/item")],
    [changed(3, "https://example.org/item")],
    [changed(3, "https://fixture-user@apis.data.go.kr/item")],
    [changed(3, "https://apis.data.go.kr/item?serviceKey=fixture")],
    [changed(3, "https://apis.data.go.kr/item#private")],
    [changed(4, None)], [changed(4, datetime(2026, 12, 30))],
    [changed(4, datetime(2028, 1, 1, tzinfo=timezone.utc))],
    [changed(5, NOW)], [changed(5, datetime(2026, 12, 29))],
    [changed(6, "disabled")], [changed(7, True)], [changed(7, None)],
])
def test_unknown_unverifiable_or_conflicting_provenance_abstains(monkeypatch, sources):
    result, _ = run(monkeypatch, sources=sources)
    assert "등록 정보 기준" not in result.answer
    assert "2027-01-03" not in result.answer
    assert "확인하기 어렵습니다" in result.answer
    assert result.evidence == []


def test_dates_never_authorize_fee_or_venue(monkeypatch):
    result, _ = run(monkeypatch, fields=("fee", "dates", "venue"))
    assert "등록 정보 기준" in result.answer
    assert "무료" not in result.answer and "시민광장" not in result.answer
    assert "확인하기 어렵습니다" in result.answer


def test_fee_and_venue_alone_do_not_use_collection_fallback(monkeypatch):
    result, cursor = run(monkeypatch, fields=("fee", "venue"))
    assert "무료" not in result.answer and "시민광장" not in result.answer
    assert result.evidence == []
    assert cursor.fetchall.call_count == 1


def test_missing_original_update_time_is_not_invented(monkeypatch):
    result, _ = run(monkeypatch, sources=[changed(5, None)])
    assert "등록 정보 기준" in result.answer and "수집 확인 시각" in result.answer
    assert "원본 갱신 시각" not in result.answer


def test_missing_end_date_is_explicit(monkeypatch):
    result, _ = run(monkeypatch, ends=None)
    assert "등록 정보 기준 개최 시작일은 2027-01-03" in result.answer
    assert "종료일은 확인하기 어렵습니다" in result.answer


def test_inverted_dates_abstain(monkeypatch):
    result, _ = run(monkeypatch, ends=date(2027, 1, 2))
    assert result.evidence == []
    assert "등록 정보 기준" not in result.answer


def test_existing_official_source_path_is_unchanged(monkeypatch):
    result, cursor = run(monkeypatch, fields=("fee", "dates", "venue"), url="https://example.org/official")
    assert "무료" in result.answer and "시민광장" in result.answer
    assert "등록 정보 기준" not in result.answer
    assert cursor.fetchall.call_count == 1


def test_seoul_public_portal_provenance(monkeypatch):
    source = ("seoul_culture", "서울 문화행사", "서울특별시",
              "https://culture.seoul.go.kr/culture/culture/cultureEvent/view.do?cultcode=123", FETCHED, None, "verified", False)
    result, _ = run(monkeypatch, sources=[source])
    assert "등록 정보 기준" in result.answer and "서울특별시" in result.answer
