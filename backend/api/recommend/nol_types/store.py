"""규칙 점수의 원점수, 판정, 추천 근거를 festival_tags에 저장한다."""

import hashlib
import json
from datetime import datetime

from sqlalchemy import Connection, text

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

_DECISION_FIELDS = (
    "source_checksum", "rule_id", "status", "decision", "score", "coverage",
    "pending_reason", "answers", "verified_by", "model", "evidence_field", "evidence_quote",
)

_LATEST = text("""
    SELECT DISTINCT ON (festival_id, tag) *
    FROM public.festival_tags
    WHERE festival_id = ANY(CAST(:ids AS text[])) AND prompt_version = :version
    ORDER BY festival_id, tag, decided_at DESC NULLS LAST, tag_id DESC
""")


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

    ids = list({row["festival_id"] for row in rows})
    latest = connection.execute(_LATEST, {"ids": ids, "version": PROMPT_VERSION}).mappings()
    latest_by_tag = {(row["festival_id"], row["tag"]): row for row in latest}
    changed = []
    for row in rows:
        key = (row["festival_id"], row["tag"])
        previous = latest_by_tag.get(key)
        if previous is not None and all(previous.get(field) == row.get(field) for field in _DECISION_FIELDS):
            continue
        changed.append(row)
        latest_by_tag[key] = row

    if changed:
        connection.execute(FESTIVAL_TAGS.insert().values(changed))
    return SaveSummary(inserted=len(changed), skipped=len(rows) - len(changed))
