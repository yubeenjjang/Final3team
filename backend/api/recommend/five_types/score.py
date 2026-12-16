"""맞춤 추천 5유형 점수·근거 충실도·상태 결정 계산기(점수표 v1.1 4절)."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from api.recommend.five_types.questions import (
    FIVE_TYPES,
    LOW_COVERAGE_THRESHOLD,
    TYPE_PASS_THRESHOLDS,
    QUESTIONS_BY_TYPE,
    RULE_ID,
    QuestionSpec,
)
from api.recommend.five_types.sources import FestivalSourceBundle
from api.recommend.five_types.verify import VerifiedAnswer

ALLOWED_EVIDENCE_FIELDS = frozenset({
    "overview",
    "program",
    "subevent",
    "agelimit",
    "playtime",
    "festivaltype",
    "cat3",
    "visit_forecast",
    "USE_TRGT",
    "THEMECODE",
    "usetimefestival",
    "bookingplace",
    "pet_api",
})

# 030_five_types.sql의 festival_tags_check2에 따른 반려견 대표 근거 필드.
PET_ALLOWED_EVIDENCE_FIELDS = frozenset({
    "overview",
    "program",
    "subevent",
    "agelimit",
    "pet_api",
})

MAX_EVIDENCE_QUOTE_LEN = 300


@dataclass(frozen=True)
class TypeDecision:
    festival_id: str
    tag: str
    decision: str
    pending_reason: str | None
    score: int | None
    coverage: int | None
    evidence_field: str | None
    evidence_quote: str | None
    conditions: tuple[str, ...]
    unknown_items: tuple[str, ...]
    missing_fields: tuple[str, ...]
    answers_json: dict[str, Any]
    source_checksum: str
    rule_id: str = RULE_ID

    def as_dict(self) -> dict[str, Any]:
        return {
            "festival_id": self.festival_id,
            "tag": self.tag,
            "decision": self.decision,
            "pending_reason": self.pending_reason,
            "score": self.score,
            "coverage": self.coverage,
            "evidence_field": self.evidence_field,
            "evidence_quote": self.evidence_quote,
            "conditions": list(self.conditions),
            "unknown_items": list(self.unknown_items),
            "missing_fields": list(self.missing_fields),
            "answers": self.answers_json,
            "source_checksum": self.source_checksum,
            "rule_id": self.rule_id,
        }


def _select_representative_evidence(
    tag: str,
    questions: tuple[QuestionSpec, ...],
    verified_answers: Mapping[str, VerifiedAnswer],
) -> tuple[str | None, str | None]:
    """점수가 가장 큰 yes 질문의 첫 검증 통과 인용을 대표 근거로 고른다."""
    allowed_fields = PET_ALLOWED_EVIDENCE_FIELDS if tag == "pet" else ALLOWED_EVIDENCE_FIELDS
    ranked = sorted(
        enumerate(questions),
        key=lambda pair: (-pair[1].points, pair[0]),
    )
    for _, q in ranked:
        ans = verified_answers[q.qid]
        if ans.verdict != "yes":
            continue
        for ev in ans.evidence:
            if ev.verified and ev.field in allowed_fields:
                quote = ev.quote.strip()
                if len(quote) > MAX_EVIDENCE_QUOTE_LEN:
                    quote = quote[:MAX_EVIDENCE_QUOTE_LEN]
                return ev.field, quote
    return None, None


def determine_status(
    tag: str,
    verdicts: Mapping[str, str],
    *,
    score: int,
    coverage: int,
    has_conditions: bool,
    evidence_field: str | None,
    pass_threshold: int | None = None,
) -> tuple[str, str | None, str | None]:
    """확정된 답에서 상태, 보류 이유, 별도 결정 사유를 순서대로 계산한다.

    pass_threshold를 주지 않으면 유형별 기준선(TYPE_PASS_THRESHOLDS)을 쓴다.
    """
    if pass_threshold is None:
        pass_threshold = TYPE_PASS_THRESHOLDS[tag]
    questions = QUESTIONS_BY_TYPE[tag]
    if any(
        (q.required and verdicts[q.qid] == "no") or (q.exclude_on_yes and verdicts[q.qid] == "yes")
        for q in questions
    ):
        return "excluded", None, None
    if any(q.required and verdicts[q.qid] == "unknown" for q in questions):
        return "pending", "required_unknown", None
    if score >= pass_threshold:
        if tag == "pet" and evidence_field is None:
            # 추천에 필수인 대표 근거를 저장할 수 없으므로 보류한다.
            return "pending", "required_unknown", "pet_no_storable_evidence"
        return ("conditional" if has_conditions else "recommended"), None, None
    if coverage < LOW_COVERAGE_THRESHOLD:
        return "pending", "low_coverage", None
    return "below", None, None


def evaluate_type(
    tag: str,
    bundle: FestivalSourceBundle,
    verified_answers: Mapping[str, VerifiedAnswer],
) -> TypeDecision:
    questions = QUESTIONS_BY_TYPE[tag]

    # 배점 합계 (yes만 배점 반영, unknown/no는 0점)
    score = sum(q.points for q in questions if verified_answers[q.qid].verdict == "yes")

    # 근거 충실도 (4-2절): (yes 수 + no 수) / 유형 질문 수 * 100, 소수점 아래 버림
    decided_count = sum(
        1 for q in questions if verified_answers[q.qid].verdict in ("yes", "no")
    )
    coverage = (decided_count * 100) // len(questions)

    # 이용 조건 (4-1절): 그 유형에서 yes로 판정된 답에 붙은 conditions만 수집
    type_conditions: list[str] = []
    for q in questions:
        ans = verified_answers[q.qid]
        if ans.verdict == "yes":
            for cond in ans.conditions:
                cleaned = cond.strip()
                if cleaned and cleaned not in type_conditions:
                    type_conditions.append(cleaned)

    unknown_items = tuple(
        q.qid for q in questions if verified_answers[q.qid].verdict == "unknown"
    )
    evidence_field, evidence_quote = _select_representative_evidence(
        tag, questions, verified_answers,
    )

    decision, pending_reason, decision_reason = determine_status(
        tag, {q.qid: verified_answers[q.qid].verdict for q in questions},
        score=score, coverage=coverage, has_conditions=bool(type_conditions), evidence_field=evidence_field,
    )

    items_payload = []
    for q in questions:
        ans = verified_answers[q.qid]
        item_dict: dict[str, Any] = {
            "qid": q.qid,
            "verdict": ans.verdict,
            "points": q.points if ans.verdict == "yes" else 0,
            "evidence": [ev.as_dict() for ev in ans.evidence],
            "conditions": list(ans.conditions),
            "reason": ans.reason,
        }
        if ans.downgrade_reason is not None:
            item_dict["original_verdict"] = ans.original_verdict
            item_dict["downgrade_reason"] = ans.downgrade_reason
        items_payload.append(item_dict)

    answers_json = {
        "rule_id": RULE_ID,
        "items": items_payload,
        "unknown_items": list(unknown_items),
        "missing_fields": list(bundle.missing_fields),
        "conditions": list(type_conditions),
    }
    if decision_reason is not None:
        answers_json["decision_reason"] = decision_reason

    return TypeDecision(
        festival_id=bundle.festival_id,
        tag=tag,
        decision=decision,
        pending_reason=pending_reason,
        score=score,
        coverage=coverage,
        evidence_field=evidence_field,
        evidence_quote=evidence_quote,
        conditions=tuple(type_conditions),
        unknown_items=unknown_items,
        missing_fields=bundle.missing_fields,
        answers_json=answers_json,
        source_checksum=bundle.source_checksum,
        rule_id=RULE_ID,
    )


def evaluate_festival(
    bundle: FestivalSourceBundle,
    verified_answers: Mapping[str, VerifiedAnswer],
) -> dict[str, TypeDecision]:
    """축제 1개에 대해 5유형 전체 점수·충실도·상태를 계산한다."""
    return {
        tag: evaluate_type(tag, bundle, verified_answers)
        for tag in FIVE_TYPES
    }
