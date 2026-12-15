"""v1.7 응답 계약, 원문 인용 검증과 저장용 판정 변환."""

from collections import Counter
from typing import Any

from api.recommend.five_types.llm import LLMError
from api.recommend.five_types.prompt_v17 import RULE_ID
from api.recommend.five_types.score import (
    ALLOWED_EVIDENCE_FIELDS,
    MAX_EVIDENCE_QUOTE_LEN,
    PET_ALLOWED_EVIDENCE_FIELDS,
    TypeDecision,
)
from api.recommend.five_types.sources import FestivalSourceBundle

_LEVELS = ("충분", "일부", "거의 없음", "알 수 없음")
_LABEL_TO_TAG = {
    "가족": "family_relaxed", "친구": "friends_activity", "연인": "couple_photo",
    "반려견": "pet", "혼자": "solo",
}
_TEXT = {"type": "string"}
_LEVEL = {"type": "string", "enum": list(_LEVELS)}
_LABEL = {"type": "string", "enum": list(_LABEL_TO_TAG)}
_REC_QUOTES = ("활동인용", "중심인용")


def _object(**properties: Any) -> dict[str, Any]:
    return {
        "type": "object", "additionalProperties": False,
        "required": list(properties), "properties": properties,
    }


_JUDGMENT = _object(단계=_LEVEL, 인용=_TEXT, 이유=_TEXT)
_RECOMMENDATION = _object(유형=_LABEL, 프로그램=_TEXT, 활동인용=_TEXT, 중심인용=_TEXT, 이유=_TEXT)
_HOLD = _object(유형=_LABEL, 이유=_TEXT)
RESPONSE_SCHEMA = _object(
    판단=_object(**dict.fromkeys(_LABEL_TO_TAG, _JUDGMENT)),
    추천={"type": "array", "items": _RECOMMENDATION},
    보류={"type": "array", "items": _HOLD},
)


def _norm(text: str) -> str:
    return " ".join(text.split())


def _valid_row(row: Any, fields: dict[str, Any], *, allow_empty: tuple[str, ...] = ()) -> bool:
    return isinstance(row, dict) and row.keys() == fields["properties"].keys() and all(
        isinstance(value, str) and "\x00" not in value and (name in allow_empty or value.strip())
        for name, value in row.items()
    )


def _validate(raw: dict[str, Any]) -> None:
    judgments, recs, holds = (raw.get(key) for key in ("판단", "추천", "보류"))
    if (
        not isinstance(judgments, dict) or set(judgments) != set(_LABEL_TO_TAG)
        or not all(_valid_row(row, _JUDGMENT, allow_empty=("인용",)) and row["단계"] in _LEVELS
                   for row in judgments.values())
        or not isinstance(recs, list)
        or not all(_valid_row(row, _RECOMMENDATION, allow_empty=_REC_QUOTES) for row in recs)
        or not isinstance(holds, list)
        or not all(_valid_row(row, _HOLD) for row in holds)
    ):
        raise LLMError("5유형 v1.7 응답 형식 오류")
    sufficient = Counter(label for label, row in judgments.items() if row["단계"] == "충분")
    if Counter(row["유형"] for row in recs + holds) != sufficient:
        raise LLMError("5유형 v1.7 추천·보류와 충분 판정 불일치")


def verify_judgment(raw: dict[str, Any], bundle: FestivalSourceBundle) -> dict[str, TypeDecision]:
    if not isinstance(raw, dict):
        raise LLMError("5유형 v1.7 응답 형식 오류")
    _validate(raw)
    recs = {row["유형"]: row for row in raw["추천"]}
    holds = {row["유형"]: row for row in raw["보류"]}
    source_fields = [(None, _norm(bundle.title))]
    if bundle.start_date or bundle.end_date:
        source_fields.append((None, f"{bundle.start_date or '?'} ~ {bundle.end_date or '?'}"))
    source_fields.extend((item.field, _norm(item.text)) for item in bundle.items)

    decisions = {}
    for label, tag in _LABEL_TO_TAG.items():
        judgment = raw["판단"][label]
        rec = recs.get(label)
        hold = holds.get(label)
        quotes = {"인용": _norm(judgment["인용"])}
        if rec:
            quotes.update((key, _norm(rec[key])) for key in _REC_QUOTES)
        matches = {
            key: [field for field, source in source_fields if quote and quote in source]
            for key, quote in quotes.items()
        }
        invalid = [key for key, fields in matches.items() if (key in _REC_QUOTES or quotes[key]) and not fields]
        answers = {"판단": {**judgment, "인용": "" if "인용" in invalid else judgment["인용"]}}
        decision = "excluded"
        pending_reason = evidence_field = evidence_quote = None
        if invalid:
            answers["제외"] = {"사유": "QUOTE_NOT_IN_SOURCE", "항목": invalid}
        elif rec:
            allowed_fields = PET_ALLOWED_EVIDENCE_FIELDS if tag == "pet" else ALLOWED_EVIDENCE_FIELDS
            representative = next(
                ((key, field) for key in (*_REC_QUOTES, "인용")
                 for field in matches[key] if field in allowed_fields),
                None,
            )
            if tag == "pet" and representative is None:
                answers["제외"] = {"사유": "PET_EVIDENCE_FIELD_REQUIRED"}
            else:
                key, evidence_field = representative or ("활동인용", None)
                evidence_quote = quotes[key][:MAX_EVIDENCE_QUOTE_LEN].rstrip()
                decision = "recommended"
                answers["추천"] = rec
        elif hold:
            decision = "pending"
            pending_reason = "insufficient_core_evidence"
            answers["보류"] = hold

        decisions[tag] = TypeDecision(
            festival_id=bundle.festival_id, tag=tag, decision=decision,
            pending_reason=pending_reason, score=None, coverage=None,
            evidence_field=evidence_field, evidence_quote=evidence_quote,
            conditions=(), unknown_items=(), missing_fields=bundle.missing_fields,
            answers_json=answers, source_checksum=bundle.source_checksum, rule_id=RULE_ID,
        )
    return decisions
