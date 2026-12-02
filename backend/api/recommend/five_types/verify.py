"""LLM 응답 형식·인용·반려견 출처 검증기(점수표 v1.1 2-2절, 3-4절)."""

import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any

from api.recommend.five_types.questions import QUESTIONS, QUESTION_BY_ID, QUESTIONS_BY_TYPE
from api.recommend.five_types.sources import FestivalSourceBundle

logger = logging.getLogger(__name__)

VALID_VERDICTS = frozenset({"yes", "no", "unknown"})


def normalize_whitespace(text: str) -> str:
    """공백과 줄바꿈만 단일 공백으로 정리한다(글자는 바꾸지 않음)."""
    return re.sub(r"\s+", " ", text).strip()


@dataclass(frozen=True)
class VerifiedEvidence:
    source_id: str
    field: str
    quote: str
    verified: bool
    failure_reason: str | None = None

    def as_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "source_id": self.source_id,
            "field": self.field,
            "quote": self.quote,
            "verified": self.verified,
        }
        if self.failure_reason is not None:
            data["failure_reason"] = self.failure_reason
        return data


@dataclass(frozen=True)
class VerifiedAnswer:
    qid: str
    verdict: str
    original_verdict: str
    evidence: tuple[VerifiedEvidence, ...]
    conditions: tuple[str, ...]
    reason: str
    downgrade_reason: str | None = None


def _verify_single_evidence(
    item: Any,
    normalized_sources: Mapping[tuple[str, str], str],
) -> VerifiedEvidence:
    if not isinstance(item, Mapping):
        return VerifiedEvidence("", "", "", False, "invalid_evidence_shape")
    source_id = str(item.get("source_id") or "").strip()
    field = str(item.get("field") or "").strip()
    quote = str(item.get("quote") or "")
    norm_quote = normalize_whitespace(quote)
    if not source_id or not field:
        return VerifiedEvidence(source_id, field, quote, False, "missing_source_key")
    if not norm_quote:
        return VerifiedEvidence(source_id, field, quote, False, "empty_quote")
    source_text = normalized_sources.get((source_id, field))
    if source_text is None:
        return VerifiedEvidence(source_id, field, quote, False, "source_not_found")
    if norm_quote not in source_text:
        return VerifiedEvidence(source_id, field, quote, False, "quote_not_in_source")
    return VerifiedEvidence(source_id, field, quote, True, None)


def _normalized_sources(bundle: FestivalSourceBundle) -> dict[tuple[str, str], str]:
    return {key: normalize_whitespace(value) for key, value in bundle.text_map().items()}


def count_submitted_evidence(raw_response: Mapping[str, Any], bundle: FestivalSourceBundle) -> dict[str, int]:
    """중복·미등록 질문을 포함해 모델이 제출한 인용과 인용이 빠진 yes/no를 센다."""
    counts = {"submitted": 0, "passed": 0, "missing_yes_no": 0}
    normalized_sources = _normalized_sources(bundle)
    entries = raw_response.get("answers")
    if not isinstance(entries, list):
        return counts
    for entry in entries:
        if not isinstance(entry, Mapping):
            continue
        evidence = entry.get("evidence")
        if isinstance(evidence, list) and evidence:
            counts["submitted"] += len(evidence)
            counts["passed"] += sum(_verify_single_evidence(item, normalized_sources).verified for item in evidence)
        elif str(entry.get("verdict") or "").strip().lower() in ("yes", "no"):
            counts["missing_yes_no"] += 1
    return counts


def _clean_conditions(raw_conditions: Any) -> tuple[str, ...]:
    if not isinstance(raw_conditions, list):
        return ()
    cleaned: list[str] = []
    for entry in raw_conditions:
        if not isinstance(entry, str):
            continue
        text = normalize_whitespace(entry)
        if text and text not in cleaned:
            cleaned.append(text)
    return tuple(cleaned)


def _verify_pet_sources(answers: dict[str, VerifiedAnswer], festival_id: str) -> None:
    """P1~P4의 모든 인용은 검증을 통과한 PG1 허용 인용과 출처를 공유해야 한다."""
    gate = answers["PG1"]
    allowed_sources = {ev.source_id for ev in gate.evidence} if gate.verdict == "yes" else set()

    for question in QUESTIONS_BY_TYPE["pet"]:
        answer = answers[question.qid]
        if answer.qid == "PG1" or answer.verdict == "unknown":
            continue
        if all(ev.source_id in allowed_sources for ev in answer.evidence):
            continue

        reason = "pet_source_mismatch" if allowed_sources else "pet_permission_unverified"
        logger.warning(
            "반려견 출처 규칙으로 %s 판정을 unknown으로 변경: festival_id=%s qid=%s reason=%s",
            answer.verdict, festival_id, answer.qid, reason,
        )
        answers[answer.qid] = replace(answer, verdict="unknown", conditions=(), downgrade_reason=reason)


def verify_answers(
    raw_response: Mapping[str, Any],
    bundle: FestivalSourceBundle,
) -> dict[str, VerifiedAnswer]:
    """LLM 응답을 검증하고, 인용 실패·형식 또는 출처 규칙 위반 답을 unknown으로 낮춘다."""
    normalized_sources = _normalized_sources(bundle)
    raw_answers = raw_response.get("answers")
    if not isinstance(raw_answers, list):
        logger.warning("5유형 LLM 응답에 answers 목록이 없어 전체 unknown 처리: festival_id=%s", bundle.festival_id)
        raw_answers = []

    verified: dict[str, VerifiedAnswer] = {}
    for entry in raw_answers:
        if not isinstance(entry, Mapping):
            logger.warning("5유형 응답 항목 형식 오류 무시: festival_id=%s", bundle.festival_id)
            continue
        qid = str(entry.get("qid") or "").strip()
        if qid not in QUESTION_BY_ID:
            logger.warning("요청하지 않은 qid 무시: festival_id=%s qid=%s", bundle.festival_id, qid)
            continue
        if qid in verified:
            logger.warning("중복 qid 무시(첫 응답 유지): festival_id=%s qid=%s", bundle.festival_id, qid)
            continue

        raw_verdict = str(entry.get("verdict") or "").strip().lower()
        reason = str(entry.get("reason") or "").strip()
        conditions = _clean_conditions(entry.get("conditions"))
        raw_evidence = entry.get("evidence")
        evidence_items = (
            tuple(_verify_single_evidence(ev, normalized_sources) for ev in raw_evidence)
            if isinstance(raw_evidence, list)
            else ()
        )

        if raw_verdict not in VALID_VERDICTS:
            logger.warning(
                "잘못된 verdict를 unknown으로 변경: festival_id=%s qid=%s verdict=%r",
                bundle.festival_id, qid, raw_verdict,
            )
            verified[qid] = VerifiedAnswer(
                qid=qid,
                verdict="unknown",
                original_verdict=raw_verdict,
                evidence=evidence_items,
                conditions=(),
                reason=reason,
                downgrade_reason="invalid_verdict",
            )
            continue

        if raw_verdict == "unknown":
            verified[qid] = VerifiedAnswer(
                qid=qid,
                verdict="unknown",
                original_verdict="unknown",
                evidence=evidence_items,
                conditions=conditions,
                reason=reason,
                downgrade_reason=None,
            )
            continue

        # yes / no 판정은 반드시 1개 이상의 검증 통과 인용이 있어야 한다.
        if not evidence_items:
            logger.warning(
                "인용 없는 %s 판정을 unknown으로 변경: festival_id=%s qid=%s",
                raw_verdict, bundle.festival_id, qid,
            )
            verified[qid] = VerifiedAnswer(
                qid=qid,
                verdict="unknown",
                original_verdict=raw_verdict,
                evidence=(),
                conditions=(),
                reason=reason,
                downgrade_reason="missing_evidence",
            )
            continue

        failed = [ev for ev in evidence_items if not ev.verified]
        if failed:
            logger.warning(
                "인용 검증 실패로 %s 판정을 unknown으로 변경: festival_id=%s qid=%s failed=%s",
                raw_verdict,
                bundle.festival_id,
                qid,
                [(ev.source_id, ev.field, ev.failure_reason) for ev in failed],
            )
            verified[qid] = VerifiedAnswer(
                qid=qid,
                verdict="unknown",
                original_verdict=raw_verdict,
                evidence=evidence_items,
                conditions=(),
                reason=reason,
                downgrade_reason="quote_verification_failed",
            )
            continue

        verified[qid] = VerifiedAnswer(
            qid=qid,
            verdict=raw_verdict,
            original_verdict=raw_verdict,
            evidence=evidence_items,
            conditions=conditions,
            reason=reason,
            downgrade_reason=None,
        )

    # 요청한 27개 질문 중 응답에서 빠진 질문은 unknown으로 채운다.
    for q in QUESTIONS:
        if q.qid not in verified:
            logger.warning("누락된 qid를 unknown으로 채움: festival_id=%s qid=%s", bundle.festival_id, q.qid)
            verified[q.qid] = VerifiedAnswer(
                qid=q.qid,
                verdict="unknown",
                original_verdict="missing",
                evidence=(),
                conditions=(),
                reason="응답 누락",
                downgrade_reason="missing_qid",
            )

    _verify_pet_sources(verified, bundle.festival_id)
    return verified
