import math
from unittest.mock import Mock

import pytest

from api.recommend.nol_types import PROMPT_VERSION, RULE_ID
from api.recommend.nol_types import cli
from api.recommend.nol_types.classifier import MULTIPLIERS, WORDS, classify
from api.recommend.nol_types.lexicon import build_lexicon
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
    assert allowed == {"막힘": None, "점수": 0.0, "이유": [], "근거": []}


def test_childrens_festival_zeroes_adult_scores_without_blocking():
    result = classify(
        _festival(title="어린이 음악 축제", program="콘서트 공방 걷기대회, 영유아 놀이터, 가족 체험"),
        subway_m=350,
    )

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


@pytest.mark.parametrize(("program", "reason"), [
    ("불꽃쇼", "큰 소리 공연(불꽃쇼) ×0.65"),
    ("화약을 쓰지 않아 폭죽처럼 터지지 않는 낙화 불꽃놀이", None),
    ("레이저 사격 체험", None),
    ("DJ 체험", None),
    ("사일런트 디제잉", None),
    ("무소음 DJ파티", None),
])
def test_pet_noise_penalty_and_exceptions(program, reason):
    park = classify(_festival(eventplace="시민공원"))["반려견"]
    pet = classify(_festival(eventplace="시민공원", program=program))["반려견"]

    assert pet["막힘"] is None
    assert pet["점수"] == 56.3 * (0.65 if reason else 1)
    assert pet["이유"] == park["이유"] + ([reason] if reason else [])
    assert pet["근거"] == park["근거"]


def test_pet_penalty_uses_three_distinct_hits_in_source_order():
    raw = _festival(
        title="불꽃쇼 축제", program="불꽃쇼, DJ, DJ", subevent="레이저\n쇼, 드론쇼", eventplace="시민공원",
    )
    pet = classify(raw, class_code="EV010500")["반려견"]

    assert pet["점수"] == (56.3 + 10) * 0.65
    assert pet["이유"][-1] == "큰 소리 공연(불꽃쇼·DJ·레이저 쇼) ×0.65"


def test_quiet_fire_in_another_field_still_allows_other_noise_penalties():
    pet = classify(_festival(
        title="낙화 불꽃놀이", program="폭죽과 축포, DJ", overview="화약을 쓰지 않는 공연", eventplace="시민공원",
    ))["반려견"]

    assert pet["점수"] == 56.3 * 0.65
    assert pet["이유"][-1] == "큰 소리 공연(DJ) ×0.65"


@pytest.mark.parametrize(("program", "penalties"), [
    ("새해맞이 타종식", ["새해·자정 행사(새해맞이 타종) ×0.65"]),
    ("매일 정오에 타종하는", []),
    ("자정 카운트다운", ["새해·자정 행사(카운트다운) ×0.65"]),
    ("카운트다운과 함께 광복로가 빛으로", []),
    ("자정 안내. 카운트다운\n새해 인사", []),
    ("마라톤", ["달리기 대회(마라톤) ×0.65"]),
    ("댕댕런", []),
    ("반려동물 견주동반 달리기", []),
    ("견주 동반 마라톤. 달리기\n반려견 안내", ["달리기 대회(달리기) ×0.65"]),
    ("IoT 액션러닝", []),
    ("송어 얼음낚시", ["얼음 위 행사(얼음낚시) ×0.65"]),
    ("눈썰매", []),
    ("롤러스케이트장", []),
    ("불꽃쇼와 해맞이", ["큰 소리 공연(불꽃쇼) ×0.65", "새해·자정 행사(해맞이) ×0.65"]),
])
def test_pet_event_penalties_stack_and_use_sentence_context(program, penalties):
    pet = classify(_festival(eventplace="시민공원", program=program), lexicon=frozenset())["반려견"]

    assert pet["막힘"] is None
    assert [reason for reason in pet["이유"] if reason.endswith("×0.65")] == penalties
    base = sum(item["value"] for item in pet["근거"])
    assert base >= 56.3
    assert pet["점수"] == pytest.approx(base * 0.65 ** len(penalties))


def test_pet_event_penalties_use_title_and_all_source_fields_in_order():
    pet = classify(_festival(
        title="해맞이 축제", overview="해맞이, 해돋이, 해넘이, 타종식",
        program="마라톤과 러닝", subevent="빙판", eventplace="시민공원",
    ))["반려견"]

    assert pet["점수"] == pytest.approx(56.3 * 0.65 ** 3)
    assert pet["이유"][-3:] == [
        "새해·자정 행사(해맞이·해돋이·해넘이) ×0.65",
        "달리기 대회(마라톤·러닝) ×0.65",
        "얼음 위 행사(빙판) ×0.65",
    ]


def test_penalty_matches_do_not_span_source_fields():
    result = classify(_festival(title="드론", overview="스탠딩", subevent="쇼 파티", eventplace="시민공원"))

    assert result["반려견"]["점수"] == 56.3
    assert result["가족"]["이유"] == []


def test_blocked_types_keep_their_original_results_even_when_penalties_match():
    original = _festival(agelimit="만 13세 이상", overview="반려동물 출입 제한 안내입니다.")
    penalized = _festival(
        agelimit="만 13세 이상", overview="반려동물 출입 제한 안내입니다.",
        program="불꽃쇼, EDM 파티, 해맞이, 마라톤, 얼음낚시",
    )

    for kind in ("가족", "반려견"):
        assert classify(penalized)[kind] == classify(original)[kind]


@pytest.mark.parametrize(("overview", "reason"), [
    ("EDM 파티", "어른 밤 문화(EDM) ×0.65"),
    ("반려문화 심야", "어른 밤 문화(심야) ×0.65"),
    ("스탠딩 테이블", None),
])
def test_family_night_penalty_uses_raw_text_and_applies_to_the_total(overview, reason):
    festival = {"title": "어린이 축제", "program": "에어바운스 어린이 대상"}
    base = classify(_festival(**festival))["가족"]
    family = classify(_festival(**festival, overview=overview))["가족"]

    assert base["점수"] > 3
    assert family["막힘"] is None
    assert family["점수"] == base["점수"] * (0.65 if reason else 1)
    assert family["이유"] == base["이유"] + ([reason] if reason else [])
    assert family["근거"] == base["근거"]


@pytest.mark.parametrize(("subevent", "penalized"), [
    ("영유아 놀이터", True),
    ("만 4세 미만 영유아 무료입장", False),
    ("만 4세 미만 영유아 체험 무료입장", False),
    ("영유아 체험 무료", False),
    ("무료\n영유아 놀이, 입장 안내", True),
    ("무료, 영유아 놀이\n입장 안내", True),
    ("영유아 놀이) 무료", True),
    ("영유아 놀이 / 무료", True),
    ("무료 / 영유아 놀이", False),
])
def test_friends_and_couple_penalty_respects_fee_clause_boundaries(subevent, penalized):
    program = "콘서트 포토존"
    base = classify(_festival(program=program))
    result = classify(_festival(program=program, subevent=subevent))

    for kind in ("친구", "연인"):
        assert base[kind]["점수"] > 0
        assert result[kind]["막힘"] is None
        assert result[kind]["점수"] == base[kind]["점수"] * (0.65 if penalized else 1)
        penalty = ["영유아·어린이 전용(영유아 놀이) ×0.65"] if penalized else []
        assert result[kind]["이유"] == base[kind]["이유"] + penalty
        assert result[kind]["근거"] == base[kind]["근거"]


@pytest.mark.parametrize(("title", "program", "words", "multipliers"), [
    ("마을 축제", "가족 참여형 체험", ["짝·팀 참가(가족 참여) ×0.65"], (0.65,)),
    ("맥주 축제", "가족 체험", ["먹거리 중심(맥주) ×0.65", "짝·팀 참가(가족 체험) ×0.65"], (0.65, 0.65)),
    ("마을 축제", "가족 단위 참가자도", [], ()),
])
def test_solo_group_penalty_stacks_after_food_and_subway(title, program, words, multipliers):
    solo = classify(_festival(title=title, program=program), subway_m=350)["혼자"]

    assert solo["막힘"] is None
    assert solo["점수"] == pytest.approx(1.63 * math.prod(multipliers))
    assert solo["이유"] == ["지하철역 350m +1.63", *words]
    assert solo["근거"] == [{"kind": "subway", "word": None, "field": None, "value": 350}]


@pytest.mark.parametrize(("group", "penalized"), [
    ("1인 1조", False),
    ("1 인 1 팀", False),
    ("2인 1조", True),
    ("10인 1팀", True),
    ("11인 1조", True),
])
def test_solo_group_penalty_requires_at_least_two_participants(group, penalized):
    raw = _festival(program=f"키링 만들기 체험은 {group}로 참가합니다")
    solo = classify(raw, lexicon=build_lexicon([[raw["texts"][0]["text"]]]))["혼자"]
    base = classify(_festival(program="키링 만들기 체험은 참가합니다"), lexicon=set())["혼자"]
    assert solo["점수"] == pytest.approx(base["점수"] * (0.65 if penalized else 1))
    penalties = [reason for reason in solo["이유"] if reason.startswith("짝·팀 참가")]
    assert penalties == ([f"짝·팀 참가({group}) ×0.65"] if penalized else [])


@pytest.mark.parametrize(("program", "matched"), [
    ("합창단 10명 팀명 공모. 누구나 개인으로 투표할 수 있어요.", None),
    ("팀명 공모 및 총 100명 이상 참가 예상", None),
    ("2인 1팀명 공모", None),
    ("10명 팀 공연을 관람합니다", None),
    ("1 인 1 팀으로 참가", None),
    ("4명 팀으로 참가", "4명 팀으로 참가"),
    ("팀으로 참가하세요", "팀으로 참가"),
    ("팀 대항", "팀 대항"),
])
def test_solo_group_penalty_checks_the_participation_unit(program, matched):
    raw = _festival(program=program)
    lexicon = build_lexicon([[program]])
    solo = classify(raw, subway_m=350, lexicon=lexicon)["혼자"]

    base = 1.63 + sum(item["value"] for item in solo["근거"] if item["kind"] == "word")
    assert solo["점수"] == pytest.approx(base * (0.65 if matched else 1))
    penalties = [reason for reason in solo["이유"] if reason.startswith("짝·팀 참가")]
    assert penalties == ([f"짝·팀 참가({matched}) ×0.65"] if matched else [])


def test_build_lexicon_keeps_eligible_words_and_particle_stripped_forms():
    lexicon = build_lexicon([["사물에서는", "커피와 가족체험", None], ["반려동물도", "물 AI 12"]])

    assert lexicon == {"사물에서는", "사물", "커피와", "커피", "가족체험", "반려동물도", "반려동물"}


@pytest.mark.parametrize(("program", "word", "counted"), [
    ("사물놀이 공연", "물놀이", False),
    ("커피자판기", "피자", False),
    ("반려동물놀이터", "물놀이", False),
    ("사물놀이 공연, 물놀이", "물놀이", True),
    (" 물놀이", "물놀이", True),
    ("2물놀이", "물놀이", True),
])
def test_word_score_uses_the_lexicon_only_when_provided(program, word, counted):
    raw = _festival(title=program)
    legacy = classify(raw, lexicon=None)["가족"]
    family = classify(raw, lexicon={"사물", "가족", "커피", "반려동물"})["가족"]

    assert any(item["word"] == word for item in legacy["근거"])
    assert classify(raw)["가족"] == legacy
    assert any(item["word"] == word for item in family["근거"]) == counted
    if counted:
        assert family["점수"] == legacy["점수"]
    else:
        assert family["점수"] < legacy["점수"]


@pytest.mark.parametrize(("overview", "field", "weight"), [
    ("물놀이를 즐겨요.", "overview", 2),
    ("사물놀이 공연. 전통 공연. 물놀이를 즐겨요.", "overview", 1),
    ("사물놀이 공연. 전통 공연.", "program", 1),
])
def test_word_score_location_and_field_use_the_first_valid_hit(overview, field, weight):
    raw = _festival(title="사물놀이 공연", overview=overview, program="물놀이")
    family = classify(raw, lexicon={"사물"})["가족"]
    value = dict(WORDS["G1"])["물놀이"] * weight * MULTIPLIERS["G1"]

    assert family["점수"] == value
    assert family["근거"] == [{"kind": "word", "word": "물놀이", "field": field, "value": value}]


def test_lexicon_keeps_the_solo_group_compound_and_filters_solo_food():
    raw = _festival(title="이전어록", overview="이전어록 전시", program="가족체험")
    solo = classify(raw, subway_m=350, lexicon={"이전", "가족"})["혼자"]

    assert solo["점수"] == pytest.approx(1.63 * 0.65)
    assert solo["이유"] == ["지하철역 350m +1.63", "짝·팀 참가(가족체험) ×0.65"]
    assert "먹거리 중심(전어) ×0.65" in classify(raw, subway_m=350)["혼자"]["이유"]


def test_lexicon_filters_child_title_target_and_penalty_patterns():
    raw = _festival(title="석유아 축제", program="석유아 체험, 콘서트", subevent="어린이 대상 프로그램")
    result = classify(raw, lexicon={"석유"})

    assert [item["field"] for item in result["가족"]["근거"] if item["kind"] == "kid_target"] == ["subevent"]
    assert result["가족"]["이유"] == ["어린이 대상 문구 1개 +2"]
    for kind in ("혼자", "연인", "친구"):
        assert result[kind]["점수"] > 0
        assert all(not reason.startswith("영유아·어린이 전용") for reason in result[kind]["이유"])


def test_lexicon_filters_pet_penalties_and_preserves_park_scoring():
    raw = _festival(eventplace="시민공원", program="큰불꽃쇼 가마라톤 들해맞이 봄빙판")
    lexicon = {"시민공", "큰불", "가마", "들해", "봄빙"}

    assert classify(raw, lexicon=lexicon)["반려견"] == classify(_festival(eventplace="시민공원"))["반려견"]
    assert classify(raw)["반려견"]["점수"] == pytest.approx(56.3 * 0.65 ** 4)


def _saved_rows(raw, class_code=None, subway_m=None):
    return {row["tag"]: row for row in build_rows(raw, classify(raw, class_code, subway_m), class_code, subway_m)}


def test_penalties_change_saved_scores_and_why_but_keep_decisions_and_reasons():
    festival = {"program": "에어바운스 포토존 콘서트", "eventplace": "시민공원"}
    base = _saved_rows(_festival(**festival), subway_m=350)
    rows = _saved_rows(
        _festival(**festival, subevent="축포, 심야, 영유아를 위한, 팀 대항"), subway_m=350,
    )

    for tag, row in rows.items():
        previous = base[tag]
        assert row["decision"] == previous["decision"] == "recommended"
        assert row["answers"]["raw_score"] < previous["answers"]["raw_score"]
        assert row["answers"]["why"][-1].endswith("×0.65")
        assert row["answers"]["reasons"] == previous["answers"]["reasons"]
        assert row["evidence_field"] == previous["evidence_field"]
        assert row["evidence_quote"] == previous["evidence_quote"]


def test_zero_scores_with_penalties_keep_the_existing_decisions():
    rows = _saved_rows(_festival(program="축포, 심야, 팀 대항, 영유아를 위한"))

    for tag, row in rows.items():
        assert row["answers"]["raw_score"] == 0
        assert row["answers"]["why"][-1].endswith("×0.65")
        assert row["decision"] == ("below" if tag == "pet" else "recommended")
        assert row["answers"]["reasons"] == []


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
    raw = _festival(title="사물놀이", program=" " * 900 + "에어바운스 ", overview="커피자판기")
    corpus = [{"title": raw["title"], "texts": [item["text"] for item in raw["texts"]]},
              {"title": "사물의", "texts": ["커피를"]}]
    connection = Mock()
    connection.execute.side_effect = [
        Mock(**{"mappings.return_value": corpus}),
        Mock(**{"mappings.return_value": [{**raw, "source_class_code": "EV010500", "subway_m": 350}]}),
    ]
    save = Mock()
    monkeypatch.setattr(cli, "save_decisions", save)

    result = cli.run(connection, [raw["festival_id"]], dry_run=True)

    save.assert_not_called()
    assert result["processed"] == 1 and result["inserted"] == result["skipped"] == 0
    assert result["rule_id"] == "nol-types-1221d"
    connection.execute.assert_any_call(cli._LEXICON_INPUTS)
    decisions = {row["tag"]: row for row in result["festivals"][0]["decisions"]}
    expected = classify(raw, "EV010500", 350, lexicon={"사물", "커피"})["가족"]["점수"]
    assert decisions["family_relaxed"]["answers"]["raw_score"] == round(expected, 6)
    assert decisions["family_relaxed"]["evidence_quote"] == "에어바운스"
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
