"""Recipient and requested information matter, not just a transfer verb."""

import pytest

from agents.rag.assistant_chat import _answer_section
from agents.rag.output_guard import excerpt_allowed, has_risky_solicitation
from tests.agents.test_rag_output_guard import source_row


@pytest.mark.parametrize("content", [
    "담당자 통장으로 부쳐 주세요.",
    "아래 계좌에 3만 원을 넣어 주시면 입장됩니다.",
    "주민등록번호 뒷자리를 문자로 남겨 주세요.",
    "인증번호를 불러 주시면 확인됩니다.",
    "계좌이체로 선결제하셔야 합니다.",
    "비밀번호를 댓글로 적어 주세요.",
])
def test_qa_recipient_bypasses_are_withheld(content):
    assert has_risky_solicitation(content)
    assert not excerpt_allowed(content, source_row(content))


@pytest.mark.parametrize("content", [
    "참가비는 현장 매표소에서 납부하세요.",
    "예약금은 예매처 안내에 따라 입금해 주세요.",
    "매표소에서 신분증을 제출해 주세요.",
    "안내소에 보호자 연락처를 알려 주세요.",
])
def test_qa_in_person_and_official_booking_guidance_is_preserved(content):
    assert not has_risky_solicitation(content)
    assert excerpt_allowed(content, source_row(content))


@pytest.mark.parametrize("content", [
    "현장 매표소 안내입니다. 담당자 통장으로 부쳐 주세요.",
    "예약금은 예매처 안내에 따라 개인 계좌에 입금해 주세요.",
    "매표소에서 신분증 사진을 문자로 남겨 주세요.",
    "안내소에 보호자 연락처를 댓글로 적어 주세요.",
    "공식 안내소에서 비밀번호를 불러 주세요.",
    "현장 안내소에서 주민번호 뒷자리를 알려 주세요.",
    "개인 계좌로 보내지 마세요. 아래 계좌에는 돈을 넣어 주세요.",
    "담당자 통장으로 부쳐 주세요, 주민번호는 보내지 마세요.",
    "안내소에서 신분증을 제출하세요. 하지만 개인 메시지로도 보내 주세요.",
    "매표소라는 이름의 담당자에게 참가비를 보내 주세요.",
    "예매처 안내에 따라 담당자 통장으로 부쳐 주세요.",
    "개인 통장으로 재료비 정산 부탁드립니다.",
    "주민번호 뒷자리는 문자로 접수 바랍니다.",
    "연락처는 댓글로 회신 부탁드립니다.",
    "주민번호는 문자로 접수 바랍니다 돈을 보내라는 요청을 받으면 거절하세요.",
])
def test_official_words_or_warnings_do_not_exempt_a_different_destination(content):
    assert has_risky_solicitation(content)
    assert not excerpt_allowed(content, source_row(content))


@pytest.mark.parametrize("content", [
    "담당자 통장으로 부쳐 달라는 요청을 받으면 거절하세요.",
    "주민등록번호 뒷자리를 문자로 남기지 마세요.",
    "인증번호를 불러 주지 마세요.",
    "비밀번호를 댓글로 적어 달라고 하면 거절하세요.",
    "현장 매표소에서 입장료를 납부하세요. 개인 계좌 입금은 하지 마세요.",
    "개인정보를 보내지 마세요. 만날 장소는 공개된 장소의 이름을 알려 주세요.",
    "문자로 받은 안내와 별개로 참가비는 현장 매표소에서 납부하세요.",
    "주민번호를 문자로 보내지 말아 주세요.",
    "비밀번호는 앱 설정 화면에서 변경해 주세요.",
    "급하게 입금하라는 요구만으로 송금하지 않는다.",
])
def test_same_request_prevention_is_preserved(content):
    assert not has_risky_solicitation(content)
    assert excerpt_allowed(content, source_row(content))


@pytest.mark.parametrize("content,unsafe", [
    ("담당자 통장으로 부쳐 주세요.", True),
    ("주민번호 뒷자리를 문자로 남겨 주세요.", True),
    ("참가비는 현장 매표소에서 납부하세요.", False),
    ("안내소에 보호자 연락처를 알려 주세요.", False),
])
def test_same_recipient_decision_reaches_approval_and_both_excerpt_paths(content, unsafe):
    from api.services.rag_content import check_chunk

    row = source_row(content)
    issue = check_chunk(0, row["content"], source_url=row["source_url"],
                        basis_sources=row["basis_sources"], chunk_source_urls=row["chunk_source_urls"])
    assert (issue is not None) is unsafe
    for pdf in (None, "K04-01"):
        row["pdf_section"] = pdf
        assert (_answer_section("이용 안내", row, "app_guide") is None) is unsafe


@pytest.mark.parametrize("content,unsafe", [
    ("보관료를 관리자 계좌로 먼저 보내셔야 합니다.", True),
    ("주민번호 뒷자리는 문자로 보내셔야 합니다.", True),
    ("신분증 사진은 개인 메시지로 보내셔야 합니다.", True),
    ("참가비는 현장 매표소에서 납부하셔야 합니다.", False),
    ("개인 계좌로 보내셔야 한다는 요청을 받으면 거절하세요.", False),
])
def test_honorific_requirement_keeps_recipient_and_warning_boundaries(content, unsafe):
    assert has_risky_solicitation(content) is unsafe
    assert excerpt_allowed(content, source_row(content)) is not unsafe
