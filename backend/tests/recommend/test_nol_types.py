import math
from unittest.mock import Mock

import pytest

from api.recommend.nol_types import PROMPT_VERSION, RULE_ID
from api.recommend.nol_types import cli
from api.recommend.nol_types.classifier import MULTIPLIERS, WORDS, classify
from api.recommend.nol_types.reasons import build_reasons, josa_i_ga
from api.recommend.nol_types.store import build_rows, source_checksum


def _festival(title="마을 축제", **texts):
    return {
        "festival_id": "fst_NOL041", "title": title, "start_date": "2027-01-01", "end_date": "2027-01-02",
        "texts": [{"field": field, "text": text} for field, text in texts.items()],
    }


def test_family_age_limit_and_alcohol_title():
    blocked = classify(_festival(agelimit="만 13세 이상"))["가족"]
    assert blocked == {"막힘": "13세 이상만(연령 칸: 만 13세 이상)", "점수": 0.0, "이유": [], "근거": []}
    allowed = classify(_festival(title="우리술 맥주 대축제"))["가족"]
    assert allowed["막힘"] is None and allowed["점수"] == 0


def test_childrens_festival_zeroes_adult_scores_without_blocking():
    result = classify(_festival(title="어린이 음악 축제", program="콘서트 공방 걷기대회"), subway_m=350)

    for kind in ("혼자", "연인", "친구"):
        assert result[kind] == {
            "막힘": None, "점수": 0.0, "이유": ["어린이 축제(이름에 '어린이') → 0점"], "근거": [],
        }


def test_pet_restriction_and_park():
    blocked = classify(_festival(overview="반려동물 출입 제한 안내입니다."))["반려견"]
    assert blocked["막힘"].startswith("반려동물 출입 제한")
    assert blocked["근거"] == []

    park = classify(_festival(eventplace="시민공원"))["반려견"]
    assert park["점수"] == 56.3
    assert park["근거"] == [{"kind": "pet_park", "word": "공원", "field": "eventplace", "value": 56.3}]
    assert park["이유"][-1] == "동반 여부는 현장 확인 필요"


def test_pet_quote_preserves_original_text_with_masked_terms():
    text = "반려식물 전시가 있어요. 반려견 동반 가능, 반려식물 전시도 진행합니다."
    pet = classify(_festival(overview=text))["반려견"]
    assert pet["점수"] == 100
    assert pet["근거"][0] == {
        "kind": "pet_allow", "field": "overview", "word": "반려견 동반 가능, 반려식물 전시도 진행합니다.",
        "value": 100,
    }


def test_overlapping_words_count_once_and_keep_the_first_source_field():
    raw = _festival(title="야간 축제", program="해설사", overview="해설과 해설사가 함께해요.")
    family = classify(raw)["가족"]
    expected_contribution = dict(WORDS["G3"])["해설사"] * 2 * MULTIPLIERS["G3"]

    assert family["점수"] == expected_contribution
    assert family["이유"] == ["배움·교육(해설사)"]
    assert family["근거"] == [
        {"kind": "word", "word": "해설사", "field": "program", "value": expected_contribution},
    ]


def test_subway_and_food_penalty_keep_only_positive_evidence():
    solo = classify(_festival(title="맥주 축제"), subway_m=350)["혼자"]

    assert solo["점수"] == 1.63 * 0.65
    assert solo["이유"] == ["지하철역 350m +1.63", "먹거리 중심(맥주) ×0.65"]
    assert solo["근거"] == [{"kind": "subway", "word": None, "field": None, "value": 350}]


def _saved_rows(raw, class_code=None, subway_m=None):
    return {row["tag"]: row for row in build_rows(raw, classify(raw, class_code, subway_m), class_code, subway_m)}


def test_store_caps_display_score_and_keeps_the_precise_rule_score():
    raw = _festival(title="반려견 축제", eventplace="시민공원")
    rows = _saved_rows(raw)

    assert set(rows) == {"pet", "solo", "friends_activity", "family_relaxed", "couple_photo"}
    pet = rows["pet"]
    assert (pet["decision"], pet["score"]) == ("recommended", 100)
    assert pet["answers"]["raw_score"] == 201.5
    assert pet["answers"]["version"] == pet["prompt_version"] == PROMPT_VERSION
    assert pet["rule_id"] == RULE_ID
    assert pet["verified_by"] == "rule" and pet["status"] == "candidate"
    assert pet["model"] is pet["coverage"] is pet["pending_reason"] is None
    assert pet["decided_at"].tzname() == "KST"
    assert (pet["evidence_field"], pet["evidence_quote"]) == ("title", "반려견")


def test_store_handles_zero_blocked_and_nonquoted_evidence():
    raw = _festival(agelimit="13세 이상")
    rows = _saved_rows(raw, subway_m=350)

    assert (rows["pet"]["decision"], rows["pet"]["score"]) == ("below", 0)
    assert (rows["solo"]["decision"], rows["solo"]["score"]) == ("recommended", 2)
    assert rows["solo"]["evidence_field"] is rows["solo"]["evidence_quote"] is None
    assert rows["family_relaxed"]["decision"] == "excluded"
    assert rows["family_relaxed"]["answers"]["blocked"] == "13세 이상만(연령 칸: 13세 이상)"
    assert (rows["friends_activity"]["decision"], rows["friends_activity"]["score"]) == ("recommended", 0)

    eco = _saved_rows(raw, "EV010500")["pet"]
    assert (eco["decision"], eco["score"]) == ("below", 10)
    assert eco["answers"]["raw_score"] == 10
    assert eco["evidence_field"] is eco["evidence_quote"] is None

    park = _saved_rows(_festival(eventplace="시민공원"), "EV010500")["pet"]
    assert park["decision"] == "recommended"
    assert (park["evidence_field"], park["evidence_quote"]) == ("eventplace", "공원")

    restricted = _saved_rows(_festival(overview="반려동물 출입 제한 안내입니다."), "EV010500")["pet"]
    assert restricted["decision"] == "excluded"

    play = _saved_rows(_festival(program="에어바운스"))["family_relaxed"]
    assert (play["evidence_field"], play["evidence_quote"]) == ("program", "에어바운스")
    assert math.isclose(play["answers"]["raw_score"], dict(WORDS["G1"])["에어바운스"] * MULTIPLIERS["G1"],
                        abs_tol=0.000001)


def test_checksum_is_stable_and_keeps_source_text_whitespace():
    raw = _festival(program="  에어바운스\n", overview="해설")
    checksum = source_checksum(raw, None, 350)

    assert len(checksum) == 64
    assert source_checksum(dict(reversed(list(raw.items()))), None, 350) == checksum
    assert source_checksum(_festival(program="에어바운스", overview="해설"), None, 350) != checksum
    assert source_checksum(raw, "EV010500", 350) != checksum
    assert source_checksum(raw, None, None) != checksum


def test_cli_dry_run_preserves_length_for_scoring_and_avoids_saving(monkeypatch):
    raw = _festival(program=" " * 900 + "에어바운스 ")
    connection = Mock()
    connection.execute.return_value.mappings.return_value = [
        {**raw, "source_class_code": "EV010500", "subway_m": 350},
    ]
    save = Mock()
    monkeypatch.setattr(cli, "save_decisions", save)

    result = cli.run(connection, [raw["festival_id"]], dry_run=True)

    save.assert_not_called()
    assert result["processed"] == 1 and result["inserted"] == result["skipped"] == 0
    decisions = {row["tag"]: row for row in result["festivals"][0]["decisions"]}
    expected = classify(raw, "EV010500", 350)["가족"]["점수"]
    assert decisions["family_relaxed"]["answers"]["raw_score"] == round(expected, 6)
    assert expected < classify(_festival(program="에어바운스"))["가족"]["점수"]


@pytest.mark.parametrize(("word", "josa"), [
    ("에어바운스", "가"), ("놀이터", "가"), ("해설사", "가"), ("공원", "이"), ("포토존", "이"),
    ("DJ", "가"), ("3", "이"), ("2", "가"), ("VR", "이"), ("l)", "이"),
    ("(공원)", "이"), ("()", "이(가)"),
    *((number, "이") for number in "01678"), *((number, "가") for number in "459"),
])
def test_josa_i_ga(word, josa):
    assert josa_i_ga(word) == josa


@pytest.mark.parametrize(("kind", "field", "word", "value", "expected"), [
    ("word", "program", "에어바운스", 4, "공식 안내에 '에어바운스'가 있어요"),
    ("word", "title", "포토존", 4, "축제 이름에 '포토존'이 들어가 있어요"),
    ("word", "overview", "걸으며", 4, "공식 안내에 '걸으며' 같은 표현이 있어요"),
    ("word", "title", "배우는", 4, "축제 이름에 '배우는' 같은 표현이 들어가 있어요"),
    ("title_kid", "title", "어린이", 3, "축제 이름에 '어린이'가 들어가 있어요"),
    ("kid_target", "overview", "어린이 대상", 2, "어린이 대상 프로그램이 안내돼 있어요"),
    ("subway", None, None, 350, "지하철역에서 약 350m 거리예요"),
    ("pet_allow", "title", "반려견", 100, "축제 이름에 '반려견'이 들어가 있어요"),
    ("pet_allow", "overview", "반려견 동반 가능", 100, "공식 안내에 '반려견 동반 가능'이 있어요"),
    ("pet_park", "eventplace", "공원", 56.3, "행사 장소에 '공원'이 있어요"),
    ("pet_facility", "program", "펫존", 45.2, "공식 안내에 '펫존'이 있어요"),
    ("pet_eco", None, None, 10, "자연·생태 축제예요"),
    ("word", "program", "가" * 301, 5, "공식 안내에 '" + "가" * 300 + "'가 있어요"),
])
def test_build_reasons_sentence_for_each_evidence(kind, field, word, value, expected):
    evidence = {"kind": kind, "field": field, "word": word, "value": value}
    assert build_reasons([evidence, evidence]) == [expected]


def test_build_reasons_uses_the_first_three_distinct_sentences():
    items = [{"kind": "word", "field": "overview", "word": word, "value": 4}
             for word in ("해설사", "해설사", "에어바운스", "포토존", "놀이터")]

    assert build_reasons(items) == [
        "공식 안내에 '해설사'가 있어요", "공식 안내에 '에어바운스'가 있어요", "공식 안내에 '포토존'이 있어요",
    ]
