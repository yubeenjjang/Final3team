"""축제 원문 묶기·중복 제거·빈 필드 목록·묶음 해시 계산."""

import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import Connection, select

from api.ingestion.festivals.store import FESTIVAL_SOURCE_TEXTS, FESTIVALS, SOURCE_ID as TOURAPI_SOURCE_ID

EXPECTED_SOURCE_FIELDS: tuple[str, ...] = (
    "overview",
    "program",
    "subevent",
    "playtime",
    "agelimit",
    "usetimefestival",
    "bookingplace",
    "eventplace",
    "USE_TRGT",
    "THEMECODE",
    "IS_FREE",
    "PRO_TIME",
)

_FIELD_PRIORITY: dict[str, int] = {name: idx for idx, name in enumerate(EXPECTED_SOURCE_FIELDS)}


def _norm_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


@dataclass(frozen=True)
class SourceTextItem:
    source_id: str
    field: str
    text: str
    raw_checksum: str
    fetched_at: datetime | None = None


@dataclass(frozen=True)
class FestivalSourceBundle:
    festival_id: str
    title: str
    start_date: date | None
    end_date: date | None
    items: tuple[SourceTextItem, ...]
    missing_fields: tuple[str, ...]
    source_checksum: str

    def text_map(self) -> dict[tuple[str, str], str]:
        return {(item.source_id, item.field): item.text for item in self.items}


def compute_bundle_checksum(items: Sequence[SourceTextItem]) -> str:
    """LLM에 넘긴 원문 묶음 전체의 확인값(각 원문의 raw_checksum·글을 결정적으로 합쳐 해시)."""
    if not items:
        return hashlib.sha256(b"empty-source-bundle").hexdigest()
    parts = sorted(
        f"{item.source_id}|{item.field}|{item.raw_checksum}|{hashlib.sha256(item.text.encode('utf-8')).hexdigest()}"
        for item in items
    )
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()


def build_source_bundle(
    festival_id: str,
    title: str,
    raw_items: Sequence[SourceTextItem],
    *,
    start_date: date | None = None,
    end_date: date | None = None,
    fallback_summary: str | None = None,
    fallback_checksum: str | None = None,
) -> FestivalSourceBundle:
    """원문 목록과 festivals.summary를 묶어 중복을 제거하고 빈 필드 목록을 만든다."""
    ordered = sorted(
        raw_items,
        key=lambda item: (item.source_id, _FIELD_PRIORITY.get(item.field, 999), item.field),
    )

    candidates: list[SourceTextItem] = [item for item in ordered if item.text and item.text.strip()]

    # festival_source_texts에 tourapi overview가 없으면 festivals.summary로 보강한다.
    has_tourapi_overview = any(
        item.source_id == TOURAPI_SOURCE_ID and item.field == "overview" for item in candidates
    )
    if not has_tourapi_overview and fallback_summary and fallback_summary.strip():
        summary_text = fallback_summary.strip()
        summary_checksum = fallback_checksum or hashlib.sha256(summary_text.encode("utf-8")).hexdigest()
        candidates.insert(
            0,
            SourceTextItem(
                source_id=TOURAPI_SOURCE_ID,
                field="overview",
                text=summary_text,
                raw_checksum=summary_checksum,
                fetched_at=None,
            ),
        )

    # 빈 필드 목록은 중복 제거 전 실제 값이 있었던 필드 집합을 기준으로 계산한다.
    present_fields = {item.field for item in candidates}
    missing_fields = tuple(field for field in EXPECTED_SOURCE_FIELDS if field not in present_fields)

    # 같은 (source_id, field) 및 같은 source_id 내 동일 본문 중복 제거(예: detailInfo2 ↔ overview·program).
    # 서로 다른 출처(예: tourapi/usetimefestival="무료" vs seoul_culture/IS_FREE="무료")는 둘 다 유지한다.
    deduped: list[SourceTextItem] = []
    seen_keys: set[tuple[str, str]] = set()
    seen_texts_by_source: dict[str, set[str]] = {}
    for item in candidates:
        key = (item.source_id, item.field)
        if key in seen_keys:
            continue
        norm_text = _norm_ws(item.text)
        source_seen = seen_texts_by_source.setdefault(item.source_id, set())
        if norm_text in source_seen:
            continue
        seen_keys.add(key)
        source_seen.add(norm_text)
        deduped.append(item)

    items_tuple = tuple(deduped)
    return FestivalSourceBundle(
        festival_id=festival_id,
        title=title,
        start_date=start_date,
        end_date=end_date,
        items=items_tuple,
        missing_fields=missing_fields,
        source_checksum=compute_bundle_checksum(items_tuple),
    )


def load_festival_sources(connection: Connection, festival_id: str) -> FestivalSourceBundle | None:
    """DB에서 festival_id의 festivals.summary와 festival_source_texts를 읽어 묶는다."""
    festival = connection.execute(
        select(
            FESTIVALS.c.festival_id,
            FESTIVALS.c.title,
            FESTIVALS.c.start_date,
            FESTIVALS.c.end_date,
            FESTIVALS.c.summary,
        ).where(FESTIVALS.c.festival_id == festival_id)
    ).mappings().one_or_none()
    if festival is None:
        return None

    st = FESTIVAL_SOURCE_TEXTS.c
    rows = connection.execute(
        select(st.source_id, st.field, st.text, st.raw_checksum, st.fetched_at).where(
            st.festival_id == festival_id
        )
    ).mappings().all()

    items = [
        SourceTextItem(
            source_id=row["source_id"],
            field=row["field"],
            text=row["text"],
            raw_checksum=row["raw_checksum"],
            fetched_at=row["fetched_at"],
        )
        for row in rows
    ]
    return build_source_bundle(
        festival_id=festival["festival_id"],
        title=festival["title"],
        raw_items=items,
        start_date=festival["start_date"],
        end_date=festival["end_date"],
        fallback_summary=festival["summary"],
    )
