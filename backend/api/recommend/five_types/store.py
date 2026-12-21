"""맞춤 추천 5유형 판정 결과 DB 저장(festival_tags, 030 스키마)."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import Connection, column, select, table, text
from sqlalchemy.dialects.postgresql import JSONB, insert as pg_insert

from api.ingestion.festivals.normalize import KST
from api.recommend.five_types.prompt import PROMPT_VERSION
from api.recommend.five_types.score import TypeDecision

FESTIVAL_TAGS = table(
    "festival_tags",
    column("tag_id"),
    column("festival_id"),
    column("tag"),
    column("status"),
    column("decision"),
    column("pending_reason"),
    column("score"),
    column("coverage"),
    column("answers", JSONB),
    column("rule_id"),
    column("evidence_field"),
    column("evidence_quote"),
    column("source_checksum"),
    column("verified_by"),
    column("model"),
    column("prompt_version"),
    column("decided_at"),
    column("created_at"),
)

LEGACY_CONFLICT_PREDICATE = "prompt_version IS DISTINCT FROM 'nol-types-v1'"


@dataclass(frozen=True)
class SaveSummary:
    inserted: int
    skipped: int


def save_five_type_decisions(
    connection: Connection,
    decisions: Sequence[TypeDecision],
    *,
    model: str,
    prompt_version: str = PROMPT_VERSION,
    decided_at: datetime | None = None,
) -> SaveSummary:
    """festival_tags에 축제 × 5유형 결과를 저장한다. 같은 키면 다시 쓰지 않는다."""
    if not decisions:
        return SaveSummary(inserted=0, skipped=0)

    timestamp = decided_at or datetime.now(KST)
    is_pg = connection.dialect.name == "postgresql"
    inserted = 0
    skipped = 0

    for item in decisions:
        row_values = {
            "festival_id": item.festival_id,
            "tag": item.tag,
            "status": "candidate",
            "decision": item.decision,
            "pending_reason": item.pending_reason,
            "score": item.score,
            "coverage": item.coverage,
            "answers": item.answers_json,
            "rule_id": item.rule_id,
            "evidence_field": item.evidence_field,
            "evidence_quote": item.evidence_quote,
            "source_checksum": item.source_checksum,
            "verified_by": "llm",
            "model": model,
            "prompt_version": prompt_version,
            "decided_at": timestamp,
        }
        if is_pg:
            stmt = (
                pg_insert(FESTIVAL_TAGS)
                .values(**row_values)
                .on_conflict_do_nothing(
                    index_elements=[
                        FESTIVAL_TAGS.c.festival_id,
                        FESTIVAL_TAGS.c.tag,
                        FESTIVAL_TAGS.c.source_checksum,
                        FESTIVAL_TAGS.c.rule_id,
                        FESTIVAL_TAGS.c.prompt_version,
                    ],
                    index_where=text(LEGACY_CONFLICT_PREDICATE),
                )
                .returning(FESTIVAL_TAGS.c.tag_id)
            )
            inserted_id = connection.execute(stmt).scalar_one_or_none()
            if inserted_id is not None:
                inserted += 1
            else:
                skipped += 1
        else:
            ft = FESTIVAL_TAGS.c
            exists = connection.execute(
                select(ft.tag_id).where(
                    ft.festival_id == item.festival_id,
                    ft.tag == item.tag,
                    ft.source_checksum == item.source_checksum,
                    ft.rule_id == item.rule_id,
                    ft.prompt_version == prompt_version,
                )
            ).first()
            if exists is not None:
                skipped += 1
                continue
            connection.execute(FESTIVAL_TAGS.insert().values(**row_values))
            inserted += 1

    return SaveSummary(inserted=inserted, skipped=skipped)
