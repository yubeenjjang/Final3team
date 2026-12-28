"""Customer phrasing changes do not change approved evidence or public boundaries."""
from agents.rag.customer_wording import customer_wording


def test_wheelchair_advice_uses_clear_polite_language():
    original = (
        "출발지부터 관람 구역까지 단차 없는 연속 동선이 있는지 확인한다. "
        "출입구의 경사로·폭, 바닥 상태, 이동 중 계단 유무와 장애인 화장실 위치를 함께 확인한다.\n"
        "주최 측의 무장애 동선과 해당 회차 출입구 운영 정보를 요청한다. "
        "경사로가 하나 있다고 해서 전체 동선이 이용 가능하다고 단정하지 않는다."
    )
    answer = customer_wording(original)
    assert "계단이나 턱 없이 이동할 수 있는지 확인해 주세요." in answer
    assert "장애인 화장실" in answer
    assert "운영팀에 문의해 주세요." in answer
    assert "중간에 계단이 있을 수 있으니" in answer
    assert "단정하지 않는다" not in answer


def test_preserves_conditions_negation_and_numbers():
    assert customer_wording("운영 시간이 다르다. 이용할 수 없다. 119에 신고한다.") == (
        "운영 시간이 달라요. 이용할 수 없어요. 119에 신고해 주세요."
    )


def test_keeps_existing_polite_text_links_and_attribution():
    original = "운영팀에 확인해 주세요. 참고: https://example.org/확인한다. CC BY 4.0"
    assert customer_wording(original) == original


def test_does_not_add_information_or_change_mid_sentence_verbs():
    assert customer_wording("기능을 제공한다면 운영팀에 문의한다.") == "기능을 제공한다면 운영팀에 문의해 주세요."
