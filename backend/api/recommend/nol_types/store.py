"""규칙 점수의 원점수, 판정, 추천 근거를 festival_tags에 저장한다."""

import hashlib
import json
from datetime import datetime

from sqlalchemy import Connection
from sqlalchemy.dialects.postgresql import insert

from api.ingestion.festivals.normalize import KST
from api.recommend.five_types.store import FESTIVAL_TAGS, SaveSummary

from . import PROMPT_VERSION, RULE_ID
from .classifier import Classification
from .reasons import PET_QUOTE_KINDS, QUOTE_KINDS, QUOTE_LIMIT, build_reasons

_TAGS = {
    "가족": "family_relaxed",
    "혼자": "solo",
    "연인": "couple_photo",
    "친구": "friends_activity",
    "반려견": "pet",
}


def source_checksum(raw: dict, class_code: str | None, subway_m: int | None) -> str:
    payload = {
        "title": raw["title"],
        "start_date": raw.get("start_date"),
        "end_date": raw.get("end_date"),
        "texts": raw["texts"],
        "class_code": class_code,
        "subway_m": subway_m,
        "rule_id": RULE_ID,
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def build_rows(
    raw: dict,
    classified: dict[str, Classification],
    class_code: str | None,
    subway_m: int | None,
) -> list[dict]:
    decided_at = datetime.now(KST)
    checksum = source_checksum(raw, class_code, subway_m)
    rows = []
    for kind, tag in _TAGS.items():
        result = classified[kind]
        raw_score = result["점수"]
        blocked = result["막힘"]
        evidence = result["근거"]
        quote_kinds = PET_QUOTE_KINDS if tag == "pet" else QUOTE_KINDS
        quote = next((entry for entry in evidence
                      if entry["kind"] in quote_kinds and entry["field"] and entry["word"]), None)

        decision = "recommended"
        if blocked is not None:
            decision = "excluded"
        elif tag == "pet" and quote is None:
            decision = "below"

        rows.append({
            "festival_id": raw["festival_id"],
            "tag": tag,
            "status": "candidate",
            "decision": decision,
            "score": min(100, max(0, round(raw_score))),
            "coverage": None,
            "pending_reason": None,
            "answers": {
                "version": PROMPT_VERSION,
                "raw_score": round(float(raw_score), 6),
                "reasons": build_reasons(evidence),
                "why": result["이유"],
                "blocked": blocked,
            },
            "rule_id": RULE_ID,
            "prompt_version": PROMPT_VERSION,
            "source_checksum": checksum,
            "verified_by": "rule",
            "model": None,
            "evidence_field": quote["field"] if quote else None,
            "evidence_quote": quote["word"][:QUOTE_LIMIT] if quote else None,
            "decided_at": decided_at,
        })
    return rows


def save_decisions(connection: Connection, rows: list[dict]) -> SaveSummary:
    if not rows:
        return SaveSummary(inserted=0, skipped=0)
    tags = FESTIVAL_TAGS.c
    stmt = (
        insert(FESTIVAL_TAGS).values(rows)
        .on_conflict_do_nothing(index_elements=[
            tags.festival_id, tags.tag, tags.source_checksum, tags.rule_id, tags.prompt_version,
        ])
        .returning(tags.tag_id)
    )
    inserted = len(connection.execute(stmt).all())
    return SaveSummary(inserted=inserted, skipped=len(rows) - inserted)
