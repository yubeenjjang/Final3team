"""A38: 저장된 5유형 판정과 사용자의 취향을 연결한 맞춤 추천."""

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Query
from sqlalchemy import text

from api.auth.tokens import uses_auth_db
from api.deps import AuthenticatedSession
from api.errors import ApiError
from api.ingestion.festivals.normalize import KST
from api.routers.festivals.catalog import _validate_period
from api.schemas.festivals import QueryDate, RecommendedFestivalItem, RecommendedFestivalPage, RegionCode
router = APIRouter()

_SCENARIOS = {"family_relaxed", "friends_activity", "couple_photo", "pet", "solo"}


def _parse_scenarios(value: str | None) -> list[str]:
    if value is None:
        return []
    values = list(dict.fromkeys(part.strip() for part in value.split(",") if part.strip()))
    if not values or any(value not in _SCENARIOS for value in values):
        raise ApiError(422, "VALIDATION_ERROR", "축제 취향을 확인해 주세요.")
    return values


@router.get("/festivals/recommended")
async def recommended_festivals(
    auth: AuthenticatedSession,
    scenarios: str | None = None,
    region: RegionCode | Literal["ALL"] = "ALL",
    date_from: QueryDate | None = None,
    date_to: QueryDate | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=50)] = 20,
) -> RecommendedFestivalPage:
    selected = _parse_scenarios(scenarios)
    _validate_period(date_from, date_to)
    if auth is None:
        if uses_auth_db():
            raise ApiError(401, "UNAUTHORIZED", "로그인 후 맞춤 축제를 확인해 주세요.")
        return RecommendedFestivalPage(items=[], total=0, page=page, page_size=page_size, fallback="all_festivals")
    _, db = auth
    if not selected:
        row = (await db.execute(text("""
            SELECT scenarios FROM public.user_festival_preferences
            WHERE user_id = public.app_current_user()
        """))).mappings().one_or_none()
        selected = list(row["scenarios"]) if row is not None else []
    if not selected:
        return RecommendedFestivalPage(items=[], total=0, page=page, page_size=page_size, fallback="all_festivals")

    rows = (await db.execute(text("""
        WITH latest AS (
          SELECT DISTINCT ON (festival_id, tag)
                 festival_id, tag, decision, score, coverage, evidence_quote, status
          FROM public.festival_tags
          WHERE tag = ANY(CAST(:tags AS text[]))
          ORDER BY festival_id, tag, (prompt_version = 'five-types-v1.7') DESC NULLS LAST,
                   decided_at DESC NULLS LAST, tag_id DESC
        ), matched AS (
          SELECT festival_id, max(score) AS score,
                 array_agg(tag ORDER BY tag) AS applied_tags,
                 array_agg(DISTINCT evidence_quote) FILTER (WHERE evidence_quote IS NOT NULL) AS reasons
          FROM latest
          WHERE decision IN ('recommended', 'conditional')
            AND status IN ('candidate', 'verified')
          GROUP BY festival_id
        )
        SELECT f.festival_id, f.title AS name, f.region_code, f.venue_name,
               f.latitude AS lat, f.longitude AS lng, f.start_date, f.end_date,
               CASE WHEN f.start_date > :today THEN 'upcoming' ELSE 'ongoing' END AS event_status,
               f.thumbnail_url, f.image_url, f.last_synced_at, m.score, m.applied_tags, m.reasons,
               EXISTS (SELECT 1 FROM public.festival_sources s
                       WHERE s.festival_id=f.festival_id AND s.source_id='admin'
                         AND s.source_item_id=f.festival_id) AS is_admin_source,
               count(*) OVER() AS total
        FROM public.festivals f JOIN matched m USING (festival_id)
        WHERE f.review_status='approved' AND f.published_at IS NOT NULL
          AND f.event_status <> 'cancelled' AND f.end_date >= :today
          AND (:region = 'ALL' OR f.region_code = :region)
          AND (CAST(:date_from AS date) IS NULL OR (f.start_date IS NOT NULL AND f.end_date IS NOT NULL AND f.end_date >= CAST(:date_from AS date)))
          AND (CAST(:date_to AS date) IS NULL OR (f.start_date IS NOT NULL AND f.end_date IS NOT NULL AND f.start_date <= CAST(:date_to AS date)))
        ORDER BY CASE WHEN f.start_date <= :today THEN 0 ELSE 1 END,
                 CASE WHEN f.start_date > :today THEN f.start_date END,
                 f.festival_id
        OFFSET :offset LIMIT :limit
    """), {
        "tags": selected, "today": datetime.now(KST).date(),
        "region": region, "date_from": date_from, "date_to": date_to,
        "offset": (page - 1) * page_size, "limit": page_size,
    })).mappings().all()

    items = [RecommendedFestivalItem(
        festival_id=row["festival_id"], name=row["name"], region_code=row["region_code"],
        venue_name=row["venue_name"], lat=row["lat"], lng=row["lng"], start_date=row["start_date"],
        end_date=row["end_date"], event_status=row["event_status"], thumbnail_url=row["thumbnail_url"],
        image_url=row["image_url"],
        image_credit=("한국관광공사" if row["image_url"] or row["thumbnail_url"] else None),
        source=("admin" if row["is_admin_source"] else "tourapi"),
        last_synced_at=row["last_synced_at"].isoformat() if row["last_synced_at"] else "",
        score=row["score"], applied_tags=list(row["applied_tags"]),
        recommendation_reason=[f"공식 안내에 '{reason}'이 있어요" for reason in (row["reasons"] or [])[:3]],
    ) for row in rows]
    total = int(rows[0]["total"]) if rows else 0
    return RecommendedFestivalPage(
        items=items, total=total, page=page, page_size=page_size,
        fallback="all_festivals" if not items else None,
    )
