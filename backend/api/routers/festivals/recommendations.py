"""A38: 저장된 5유형 판정과 사용자의 취향을 연결한 맞춤 추천."""

from datetime import date, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Query
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from api.auth.tokens import uses_auth_db
from api.deps import AuthenticatedSession
from api.errors import ApiError
from api.ingestion.festivals.normalize import KST
from api.recommend.nol_types import PROMPT_VERSION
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


async def fetch_recommended(
    db: AsyncSession,
    tags: list[str],
    region: RegionCode | Literal["ALL"],
    date_from: date | None,
    date_to: date | None,
    today: date,
    offset: int,
    limit: int,
) -> tuple[list[RecommendedFestivalItem], int]:
    rows = (await db.execute(text("""
        WITH eligible AS (
          SELECT f.festival_id, f.title, f.region_code, f.venue_name, f.latitude, f.longitude,
                 f.start_date, f.end_date, f.thumbnail_url, f.image_url, f.last_synced_at
          FROM public.festivals f
          WHERE f.review_status = 'approved' AND f.published_at IS NOT NULL
            AND f.event_status <> 'cancelled' AND f.end_date >= :today
            AND (:region = 'ALL' OR f.region_code = :region)
            AND ((CAST(:date_from AS date) IS NULL AND CAST(:date_to AS date) IS NULL)
                 OR (f.start_date IS NOT NULL AND f.end_date IS NOT NULL))
            AND (CAST(:date_from AS date) IS NULL OR f.end_date >= CAST(:date_from AS date))
            AND (CAST(:date_to AS date) IS NULL OR f.start_date <= CAST(:date_to AS date))
        ), latest AS (
          SELECT DISTINCT ON (t.festival_id, t.tag)
                 t.festival_id, t.tag, t.decision, t.status, t.score, t.answers
          FROM public.festival_tags t JOIN eligible f USING (festival_id)
          WHERE t.tag = ANY(CAST(:tags AS text[])) AND t.prompt_version = :version
          ORDER BY t.festival_id, t.tag, t.decided_at DESC NULLS LAST, t.tag_id DESC
        ), ranked AS (
          SELECT festival_id, tag, score, answers,
                 percent_rank() OVER (PARTITION BY tag ORDER BY (answers->>'raw_score')::numeric) AS tag_rank
          FROM latest
          WHERE decision = 'recommended' AND status IN ('candidate', 'verified')
        ), matched AS (
          SELECT festival_id, max(tag_rank) AS best_rank,
                 (array_agg(score ORDER BY tag_rank DESC, tag))[1] AS score,
                 array_agg(tag ORDER BY tag) AS applied_tags,
                 jsonb_agg(answers->'reasons' ORDER BY tag_rank DESC, tag) AS reason_groups
          FROM ranked
          GROUP BY festival_id
        )
        SELECT f.festival_id, f.title AS name, f.region_code, f.venue_name,
               f.latitude AS lat, f.longitude AS lng, f.start_date, f.end_date,
               CASE WHEN f.start_date > :today THEN 'upcoming' ELSE 'ongoing' END AS event_status,
               f.thumbnail_url, f.image_url, f.last_synced_at, m.score, m.applied_tags, m.reason_groups,
               EXISTS (SELECT 1 FROM public.festival_sources s
                       WHERE s.festival_id=f.festival_id AND s.source_id='admin'
                         AND s.source_item_id=f.festival_id) AS is_admin_source,
               count(*) OVER() AS total
        FROM eligible f JOIN matched m USING (festival_id)
        ORDER BY m.best_rank DESC, CASE WHEN f.start_date <= :today THEN 0 ELSE 1 END,
                 CASE WHEN f.start_date > :today THEN f.start_date END,
                 f.festival_id
        OFFSET :offset LIMIT :limit
    """), {
        "tags": tags, "version": PROMPT_VERSION, "region": region,
        "date_from": date_from, "date_to": date_to, "today": today,
        "offset": offset, "limit": limit,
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
        recommendation_reason=list(dict.fromkeys(
            reason for group in row["reason_groups"] for reason in (group or [])
        ))[:3],
    ) for row in rows]
    total = int(rows[0]["total"]) if rows else 0
    return items, total


@router.get("/festivals/recommended")
async def recommended_festivals(
    auth: AuthenticatedSession,
    scenarios: str | None = None,
    region: RegionCode | Literal["ALL"] = "ALL",
    date_from: Annotated[QueryDate | None, Query()] = None,
    date_to: Annotated[QueryDate | None, Query()] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=50)] = 20,
) -> RecommendedFestivalPage:
    if date_from is not None and date_to is not None and date_from > date_to:
        raise ApiError(422, "VALIDATION_ERROR", "시작일이 종료일보다 늦을 수 없어요.")
    selected = _parse_scenarios(scenarios)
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

    items, total = await fetch_recommended(
        db, selected, region, date_from, date_to, datetime.now(KST).date(),
        (page - 1) * page_size, page_size,
    )
    return RecommendedFestivalPage(
        items=items, total=total, page=page, page_size=page_size,
        fallback="all_festivals" if not items else None,
    )
