from typing import Any
from unittest.mock import Mock

import pytest
from sqlalchemy import Connection
from sqlalchemy.dialects import postgresql

from api.recommend.five_types import FakeLLM, SourceTextItem, build_source_bundle, save_five_type_decisions
from api.recommend.five_types.cli import classify_bundle
from api.recommend.five_types.score import TypeDecision
from api.recommend.five_types.sources import FestivalSourceBundle
from tests.recommend.test_five_types import _full_response, _make_answer

TOUR_ALLOW = ("tourapi", "overview", "반려견은 야외에 한해 동반 가능합니다.")
TOUR_ZONE = ("tourapi", "subevent", "반려견은 야외 광장에 입장 가능하며 실내관은 출입 금지입니다.")
TOUR_LEASH = ("tourapi", "program", "야외 광장에서는 목줄 착용이 필수입니다.")
TOUR_WALK = ("tourapi", "program", "반려견 동반 산책 프로그램이 열립니다.")
TOUR_NO_LOUNGE = ("tourapi", "subevent", "반려견용 휴식 공간과 급수대는 운영하지 않습니다.")
SEOUL_ALLOW = ("seoul_culture", "USE_TRGT", "야외 광장에 반려견을 동반할 수 있습니다.")
SEOUL_ZONE = ("seoul_culture", "USE_TRGT", "반려견 동반은 야외 광장에 한하며 실내관은 출입 금지입니다.")
SEOUL_WALK = ("seoul_culture", "USE_TRGT", TOUR_WALK[2])
API_ALLOW = ("fixture_pet_api", "pet_api", "해당 축제의 야외 광장은 반려견 동반이 가능합니다.")
API_WATER = ("fixture_pet_api", "pet_api", "반려견용 급수대를 운영합니다.")
API_NO_LOUNGE = ("fixture_pet_api", "pet_api", "반려견용 휴식 공간과 급수대는 운영하지 않습니다.")


@pytest.fixture
def bundle() -> FestivalSourceBundle:
    return build_source_bundle(
        "fst_PETSOURCE", "반려견 출처 모의 축제",
        [
            SourceTextItem("tourapi", "overview", TOUR_ALLOW[2], "tour-common"),
            SourceTextItem("tourapi", "program", f"무료 관람. {TOUR_LEASH[2]} {TOUR_WALK[2]}", "tour-intro"),
            SourceTextItem("tourapi", "subevent", f"{TOUR_ZONE[2]} {TOUR_NO_LOUNGE[2]}", "tour-intro"),
            SourceTextItem(
                "seoul_culture", "USE_TRGT",
                f"누구나. {SEOUL_ALLOW[2]} {SEOUL_ZONE[2]} {SEOUL_WALK[2]}", "seoul",
            ),
            SourceTextItem("fixture_pet_api", "pet_api", f"{API_ALLOW[2]} {API_WATER[2]}", "api"),
        ],
    )


def _item(result: TypeDecision, qid: str) -> dict[str, Any]:
    return next(item for item in result.answers_json["items"] if item["qid"] == qid)


def _result(result: TypeDecision) -> tuple[int, int, str, str | None]:
    return result.score, result.coverage, result.decision, result.pending_reason


def test_same_source_across_fields_and_other_type_isolation(bundle: FestivalSourceBundle) -> None:
    shared = {
        "PG1": _make_answer("PG1", "yes", [TOUR_ALLOW]),
        "P1": _make_answer("P1", "yes", [TOUR_ZONE], conditions=["야외 광장만 허용"]),
        "SG1": _make_answer("SG1", "yes", [
            ("tourapi", "program", "무료 관람."), ("seoul_culture", "USE_TRGT", "누구나"),
        ]),
        "S1": _make_answer("S1", "yes", [TOUR_WALK]),
    }
    raw = _full_response({**shared, "P3": _make_answer("P3", "yes", [TOUR_WALK])})
    # PG1이 뒤에 와도 최종 검증 결과는 같다.
    raw["answers"].reverse()
    llm = FakeLLM(raw)
    same = classify_bundle(bundle, llm)
    assert _result(same["pet"]) == (80, 60, "conditional", None)
    assert same["pet"].conditions == ("야외 광장만 허용",)
    assert same["pet"].evidence_quote == TOUR_ALLOW[2]  # v1.2: PG1(40점)이 가장 큰 yes
    assert len(llm.calls) == 1

    cross = classify_bundle(bundle, FakeLLM(_full_response({
        **shared,
        "P1": _make_answer("P1", "yes", [SEOUL_ZONE], conditions=["야외 광장만 허용"]),
        "P3": _make_answer("P3", "yes", [TOUR_WALK]),
    })))
    assert _result(cross["pet"]) == (70, 40, "recommended", None)
    assert cross["pet"].conditions == ()
    item = _item(cross["pet"], "P1")
    assert (item["verdict"], item["original_verdict"], item["downgrade_reason"], item["points"]) == (
        "unknown", "yes", "pet_source_mismatch", 0,
    )
    assert item["evidence"][0]["verified"] is True  # 글자 일치와 출처 규칙은 별개
    assert _item(cross["solo"], "SG1")["verdict"] == "yes"
    assert {k: v for k, v in cross.items() if k != "pet"} == {k: v for k, v in same.items() if k != "pet"}


def test_pet_api_permission_does_not_authorize_tourapi(bundle: FestivalSourceBundle) -> None:
    result = classify_bundle(bundle, FakeLLM(_full_response({
        "PG1": _make_answer("PG1", "yes", [API_ALLOW]),
        "P2": _make_answer("P2", "yes", [TOUR_LEASH], conditions=["목줄 필수"]),
        "P4": _make_answer("P4", "yes", [API_WATER]),
    })))["pet"]
    assert _result(result) == (50, 40, "below", None)
    assert _item(result, "P2")["downgrade_reason"] == "pet_source_mismatch"
    assert _item(result, "P4")["verdict"] == "yes"


def test_mixed_sources_with_identical_quotes_downgrade_no() -> None:
    bundle = build_source_bundle(
        "fst_PETNO", "반려견 편의시설 없음 모의 축제",
        [
            SourceTextItem("fixture_pet_api", "pet_api", f"{API_ALLOW[2]} {API_NO_LOUNGE[2]}", "api"),
            SourceTextItem("tourapi", "subevent", TOUR_NO_LOUNGE[2], "tour-intro"),
        ],
    )
    raw = _full_response({
        "PG1": _make_answer("PG1", "yes", [API_ALLOW]),
        "P4": _make_answer("P4", "no", [API_NO_LOUNGE, TOUR_NO_LOUNGE]),
    })
    result = classify_bundle(bundle, FakeLLM(raw))["pet"]
    item = _item(result, "P4")
    assert (item["verdict"], item["original_verdict"], item["downgrade_reason"]) == (
        "unknown", "no", "pet_source_mismatch",
    )
    assert all(ev["verified"] for ev in item["evidence"])
    assert _result(result) == (40, 20, "pending", "low_coverage")


@pytest.mark.parametrize(
    "second_evidence", [TOUR_ALLOW, SEOUL_ZONE], ids=["same-source-different-field", "mixed-sources"],
)
def test_mixed_yes_citations_apply_conditions_only_when_all_sources_match(
    bundle: FestivalSourceBundle, second_evidence: tuple[str, str, str],
) -> None:
    raw = _full_response({
        "PG1": _make_answer("PG1", "yes", [TOUR_ALLOW]),
        "P1": _make_answer(
            "P1", "yes", [TOUR_ZONE, second_evidence],
            conditions=["야외 광장만 허용"], reason="허용 및 제한 구역 명시",
        ),
        "P3": _make_answer("P3", "yes", [TOUR_WALK]),
    })
    result = classify_bundle(bundle, FakeLLM(raw))["pet"]
    item = _item(result, "P1")
    assert item["reason"] == "허용 및 제한 구역 명시"
    assert item["evidence"] == [
        {"source_id": sid, "field": field, "quote": quote, "verified": True}
        for sid, field, quote in (TOUR_ZONE, second_evidence)
    ]
    if second_evidence == TOUR_ALLOW:
        assert _result(result) == (80, 60, "conditional", None)
        assert item["conditions"] == result.as_dict()["conditions"] == ["야외 광장만 허용"]
        assert (item["verdict"], item["points"]) == ("yes", 10)
        assert "downgrade_reason" not in item
    else:
        assert _result(result) == (70, 40, "recommended", None)
        assert item["conditions"] == result.as_dict()["conditions"] == []
        assert (item["verdict"], item["original_verdict"], item["downgrade_reason"], item["points"]) == (
            "unknown", "yes", "pet_source_mismatch", 0,
        )
        assert result.evidence_quote == TOUR_ALLOW[2]  # v1.2: PG1(40점)이 가장 큰 yes


@pytest.mark.parametrize(
    ("source_id", "field", "conditions"),
    [("seoul_culture", "USE_TRGT", ["야외 광장만 허용"]), ("tourapi", "playtime", [])],
    ids=["seoul-conditional", "tourapi-recommended"],
)
def test_pet_without_storable_representative_evidence_is_saved_as_pending(
    source_id: str, field: str, conditions: list[str],
) -> None:
    quotes = (SEOUL_ALLOW[2], SEOUL_ZONE[2], TOUR_WALK[2])
    bundle = build_source_bundle("fst_PETHOLD", "대표 근거 보류 모의 축제", [
        SourceTextItem(source_id, field, " ".join(quotes), "official"),
        SourceTextItem("fixture_pet_api", "pet_api", API_WATER[2], "other-source"),
    ])
    raw = _full_response({
        "PG1": _make_answer("PG1", "yes", [(source_id, field, quotes[0])]),
        "P1": _make_answer("P1", "yes", [(source_id, field, quotes[1])], conditions=conditions),
        "P3": _make_answer("P3", "yes", [(source_id, field, quotes[2])], reason="동반 프로그램 명시"),
        "P4": _make_answer("P4", "yes", [API_WATER]),
    })
    llm = FakeLLM(raw)
    result = classify_bundle(bundle, llm)["pet"]

    assert _result(result) == (80, 60, "pending", "required_unknown")
    assert (result.evidence_field, result.evidence_quote) == (None, None)
    assert result.unknown_items == ("P2", "P4")
    assert result.missing_fields == bundle.missing_fields
    assert result.conditions == tuple(conditions)
    assert result.answers_json["decision_reason"] == "pet_no_storable_evidence"
    assert result.answers_json["conditions"] == conditions
    assert _item(result, "P4")["downgrade_reason"] == "pet_source_mismatch"
    for qid, quote in zip(("PG1", "P1", "P3"), quotes, strict=True):
        item = _item(result, qid)
        assert item["verdict"] == "yes"
        assert item["evidence"] == [{"source_id": source_id, "field": field, "quote": quote, "verified": True}]
    assert _item(result, "P3")["reason"] == "동반 프로그램 명시"

    connection = Mock(spec=Connection)
    connection.dialect = postgresql.dialect()
    connection.execute.return_value.scalar_one_or_none.return_value = 1
    summary = save_five_type_decisions(connection, [result], model=llm.model)
    assert (summary.inserted, summary.skipped) == (1, 0)
    connection.execute.assert_called_once()
    params = connection.execute.call_args.args[0].compile(dialect=connection.dialect).params
    assert (params["tag"], params["status"], params["decision"], params["pending_reason"]) == (
        "pet", "candidate", "pending", "required_unknown",
    )
    assert (params["evidence_field"], params["evidence_quote"]) == (None, None)
    assert params["answers"] == result.as_dict()["answers"] == result.answers_json
    assert params["source_checksum"] == bundle.source_checksum


@pytest.mark.parametrize("stored_qid", ["P3", "P1", "PG1"])
def test_pet_keeps_an_eligible_quote_among_nonstorable_citations(stored_qid: str) -> None:
    quotes = {"PG1": TOUR_ALLOW, "P1": TOUR_ZONE, "P3": TOUR_WALK}
    stored = quotes[stored_qid]
    source_id, allowed_field, allowed_quote = stored
    bundle = build_source_bundle("fst_PETKEEP", "대표 근거 유지 모의 축제", [
        SourceTextItem(source_id, "playtime", " ".join(ev[2] for ev in quotes.values()), "tour-intro"),
        SourceTextItem(source_id, allowed_field, allowed_quote, "tour-allowed"),
    ])
    answers = {
        qid: _make_answer(qid, "yes", [(sid, "playtime", quote)])
        for qid, (sid, _, quote) in quotes.items()
    }
    answers[stored_qid]["evidence"].append({"source_id": source_id, "field": allowed_field, "quote": allowed_quote})
    result = classify_bundle(bundle, FakeLLM(_full_response(answers)))["pet"]

    assert _result(result) == (80, 60, "recommended", None)
    assert (result.evidence_field, result.evidence_quote) == (allowed_field, allowed_quote)
    assert "decision_reason" not in result.answers_json
    assert [ev["field"] for ev in _item(result, stored_qid)["evidence"]] == ["playtime", allowed_field]


def test_multiple_permission_sources_and_every_citation_checked(bundle: FestivalSourceBundle) -> None:
    result = classify_bundle(bundle, FakeLLM(_full_response({
        "PG1": _make_answer("PG1", "yes", [TOUR_ALLOW, SEOUL_ALLOW]),
        "P1": _make_answer("P1", "yes", [TOUR_ZONE, SEOUL_ZONE]),
        "P2": _make_answer("P2", "yes", [TOUR_LEASH, ("tourapi", "program", "원문에 없는 인용")]),
        "P3": _make_answer("P3", "yes", [TOUR_WALK], conditions=["야외 광장만 허용"]),
        "P4": _make_answer("P4", "yes", [API_WATER]),
    })))["pet"]
    assert _result(result) == (80, 60, "conditional", None)
    assert _item(result, "P1")["verdict"] == "yes"
    assert _item(result, "P2")["downgrade_reason"] == "quote_verification_failed"
    assert _item(result, "P4")["downgrade_reason"] == "pet_source_mismatch"


@pytest.mark.parametrize(
    ("verdict", "evidence", "gate_reason"),
    [
        (None, [], "missing_qid"),
        ("unknown", [TOUR_ALLOW], None),
        ("yes", [], "missing_evidence"),
        ("yes", [TOUR_ALLOW, ("seoul_culture", "USE_TRGT", "없는 허용 문구")], "quote_verification_failed"),
        ("no", [], "missing_evidence"),
        ("no", [("tourapi", "overview", "없는 금지 문구")], "quote_verification_failed"),
    ],
)
def test_no_verified_permission_cannot_anchor_scoring(
    bundle: FestivalSourceBundle, verdict: str | None, evidence: list[tuple[str, str, str]], gate_reason: str | None,
) -> None:
    raw = _full_response({
        "P1": _make_answer("P1", "yes", [TOUR_ZONE], conditions=["야외 광장만 허용"]),
        "P2": _make_answer("P2", "yes", [TOUR_LEASH]),
        "P3": _make_answer("P3", "yes", [TOUR_WALK]),
        "P4": _make_answer("P4", "no", [TOUR_NO_LOUNGE]),
    })
    raw["answers"] = [answer for answer in raw["answers"] if answer["qid"] != "PG1"]
    if verdict is not None:
        raw["answers"].append(_make_answer("PG1", verdict, evidence))
    result = classify_bundle(bundle, FakeLLM(raw))["pet"]
    assert _result(result) == (0, 0, "pending", "required_unknown")
    assert result.conditions == () and result.evidence_quote is None
    assert _item(result, "PG1").get("downgrade_reason") == gate_reason
    for qid in ("P1", "P2", "P3", "P4"):
        item = _item(result, qid)
        assert (item["verdict"], item["downgrade_reason"]) == ("unknown", "pet_permission_unverified")


def test_optional_no_only_counts_coverage_with_valid_same_source_evidence(bundle: FestivalSourceBundle) -> None:
    result = classify_bundle(bundle, FakeLLM(_full_response({
        "PG1": _make_answer("PG1", "yes", [TOUR_ALLOW]),
        "P1": _make_answer("P1", "unknown", [SEOUL_ZONE]),
        "P2": _make_answer("P2", "yes"),
        "P3": _make_answer("P3", "yes", [("missing_source", "program", TOUR_WALK[2])]),
        "P4": _make_answer("P4", "no", [TOUR_NO_LOUNGE]),
    })))["pet"]
    assert _result(result) == (40, 40, "below", None)
    assert _item(result, "P1")["verdict"] == "unknown" and "downgrade_reason" not in _item(result, "P1")
    assert _item(result, "P2")["downgrade_reason"] == "missing_evidence"
    assert _item(result, "P3")["evidence"][0]["failure_reason"] == "source_not_found"
    assert _item(result, "P4")["verdict"] == "no"


@pytest.mark.parametrize("conflict", [False, True], ids=["festival-wide-ban", "same-place-conflict"])
def test_verified_pg1_no_still_excludes(conflict: bool) -> None:
    ban = "야외 광장에 반려견 동반이 금지됩니다." if conflict else "본 축제 전체에 반려견 동반이 금지됩니다."
    bundle = build_source_bundle(
        "fst_PETBAN", "반려견 금지 모의 축제",
        [
            SourceTextItem("tourapi", "overview", "야외 광장에 반려견 동반이 가능합니다.", "tour-common"),
            SourceTextItem("tourapi", "program", TOUR_WALK[2], "tour-intro"),
            SourceTextItem("seoul_culture", "USE_TRGT", ban, "seoul"),
        ],
    )
    evidence = [("seoul_culture", "USE_TRGT", ban)]
    if conflict:
        evidence.append(("tourapi", "overview", "야외 광장에 반려견 동반이 가능합니다."))
    llm = FakeLLM(_full_response({
        "PG1": _make_answer("PG1", "no", evidence),
        "P3": _make_answer("P3", "yes", [TOUR_WALK]),
    }))
    result = classify_bundle(bundle, llm)["pet"]
    assert _result(result) == (0, 20, "excluded", None)
    assert _item(result, "PG1")["verdict"] == "no"
    assert all(ev["verified"] for ev in _item(result, "PG1")["evidence"])
    assert _item(result, "P3")["downgrade_reason"] == "pet_permission_unverified"
    system_prompt, _ = llm.calls[0]
    assert "축제 전체 동반 금지이거나 같은 장소·같은 프로그램에 허용과 금지가 함께 적혀 충돌하면 PG1은 no" in system_prompt
    assert "반려동물 동반여행 API의 이 축제 항목" in system_prompt
    assert "PG1의 yes 인용 중 하나와 source_id가 같아야 한다" in system_prompt
    assert "같은 source_id의 다른 field는 사용할 수 있다" in system_prompt
