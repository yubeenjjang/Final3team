import hashlib
import os
import re
import secrets
from datetime import date, datetime
from typing import Annotated
from unicodedata import normalize

from fastapi import APIRouter, Path, Query

from api.errors import ApiError
from api.ingestion.festivals.normalize import KST, _event_status
from api.mocks.admin_festivals import mock_festival_store
from api.mocks.store import get_public_mock_festival, public_mock_festivals
from api.schemas.festivals import (
    FESTIVAL_ID_PATTERN,
    DiscoverFestivalPage,
    DiscoverFestivalQuery,
    FestivalDetail,
    FestivalListItem,
    FestivalPage,
    FestivalQuery,
    PopularFestivalItem,
    PopularFestivalPage,
    PopularFestivalQuery,
    RecentFestivalItem,
    RecentFestivalPage,
    RecentFestivalQuery,
)
from api.services import festival_store

router = APIRouter()


def uses_festival_db() -> bool:
    return os.environ.get("FESTIVAL_DATA") == "db"


def _validate_period(date_from: date | None, date_to: date | None) -> None:
    if date_from is None or date_to is None:
        return
    days = (date_to - date_from).days
    if not 0 <= days <= 366:
        raise ApiError(
            422,
            "VALIDATION_ERROR",
            "date_from은 date_to 이하여야 하며 두 날짜의 차이는 366일 이하여야 합니다.",
        )


def _overlaps(
    festival: FestivalDetail, date_from: date | None, date_to: date | None
) -> bool:
    if date_from is None and date_to is None:
        return True
    if festival.start_date is None or festival.end_date is None:
        return False
    return (date_from is None or festival.end_date >= date_from) and (
        date_to is None or festival.start_date <= date_to
    )


def _start_date_key(festival: FestivalDetail, descending: bool) -> tuple[bool, int]:
    if festival.start_date is None:
        return True, 0
    ordinal = festival.start_date.toordinal()
    return False, -ordinal if descending else ordinal


def _search_order_key(festival: FestivalDetail) -> tuple[int, bool, int, str, str]:
    status = festival.event_status
    priorities = festival_store.SEARCH_STATUS_PRIORITY
    sort_date = festival.end_date if status in ("ongoing", "ended") else festival.start_date
    ordinal = sort_date.toordinal() if sort_date is not None else 0
    return (
        priorities.get(status, len(priorities)),
        sort_date is None,
        -ordinal if status == "ended" else ordinal,
        normalize("NFC", festival.name),
        festival.festival_id,
    )


@router.get("/festivals")
async def list_festivals(query: Annotated[FestivalQuery, Query()]) -> FestivalPage:
    _validate_period(query.date_from, query.date_to)
    if uses_festival_db():
        return await festival_store.list_festivals(query)

    term = query.q.casefold() if query.q is not None else ""
    compact_term = re.sub(r"\s+", "", term)
    search_region = festival_store.SEARCH_REGION_CODES.get(compact_term)
    statuses = query.statuses
    matches = [
        festival
        for festival in public_mock_festivals()
        if (query.region == "ALL" or festival.region_code == query.region)
        and (not statuses or festival.event_status in statuses)
        and (
            term in festival.name.casefold()
            or term in (festival.venue_name or "").casefold()
            or compact_term in re.sub(r"\s+", "", festival.name.casefold())
            or compact_term in re.sub(r"\s+", "", (festival.venue_name or "").casefold())
            or festival.region_code == search_region
        )
        and _overlaps(festival, query.date_from, query.date_to)
    ]
    if query.q is not None or query.sort == "name":
        matches.sort(key=_search_order_key)
    else:
        descending = query.sort == "-start_date"
        matches.sort(key=lambda festival: _start_date_key(festival, descending))

    offset = (query.page - 1) * query.page_size
    return FestivalPage(
        items=matches[offset : offset + query.page_size],
        total=len(matches),
        page=query.page,
        page_size=query.page_size,
    )


def _mock_engagement_7d() -> dict[str, tuple[int, int]]:
    return {}


@router.get("/festivals/popular")
async def list_popular_festivals(query: Annotated[PopularFestivalQuery, Query()]) -> PopularFestivalPage:
    if uses_festival_db():
        return await festival_store.list_popular_festivals(query.region, query.page, query.page_size)

    today = datetime.now(KST).date()
    engagement = _mock_engagement_7d()
    popular_candidates: list[tuple[PopularFestivalItem, datetime]] = []
    recent_candidates: list[tuple[PopularFestivalItem, datetime]] = []

    for festival, published_at in mock_festival_store.public_festivals_with_publication():
        if festival.event_status == "cancelled" or (query.region != "ALL" and festival.region_code != query.region):
            continue
        status = _event_status(festival.start_date, festival.end_date, today)
        if status == "ended":
            continue
        views_7d, favorites_7d = engagement.get(festival.festival_id, (0, 0))
        item = PopularFestivalItem.model_validate({
            **festival.model_dump(),
            "event_status": status,
            "views_7d": views_7d,
            "favorites_7d": favorites_7d,
        })
        pub_kst = published_at.astimezone(KST)
        recent_candidates.append((item, pub_kst))
        if status in ("upcoming", "ongoing"):
            popular_candidates.append((item, pub_kst))

    total_engagement = sum(item.views_7d + item.favorites_7d for item, _ in popular_candidates)
    if total_engagement < festival_store.POPULAR_MIN_ENGAGEMENT:
        fallback = "recent"
        ranked = sorted(recent_candidates, key=lambda pair: pair[0].festival_id)
        ranked.sort(key=lambda pair: pair[1], reverse=True)
    else:
        fallback = None
        ranked = sorted(popular_candidates, key=lambda pair: pair[0].festival_id)
        ranked.sort(key=lambda pair: pair[1], reverse=True)
        ranked.sort(
            key=lambda pair: (pair[0].views_7d + pair[0].favorites_7d, pair[0].favorites_7d, pair[0].views_7d),
            reverse=True,
        )

    matches = [item for item, _ in ranked]
    offset = (query.page - 1) * query.page_size
    return PopularFestivalPage(
        items=matches[offset : offset + query.page_size],
        window="7d",
        total=len(matches),
        page=query.page,
        page_size=query.page_size,
        fallback=fallback,
    )


@router.get("/festivals/recent")
async def list_recent_festivals(query: Annotated[RecentFestivalQuery, Query()]) -> RecentFestivalPage:
    if uses_festival_db():
        return await festival_store.list_recent_festivals(query.region, query.page, query.page_size)

    today = datetime.now(KST).date()
    matches: list[RecentFestivalItem] = []
    for festival, published_at in mock_festival_store.public_festivals_with_publication():
        if festival.event_status == "cancelled" or (query.region != "ALL" and festival.region_code != query.region):
            continue
        status = _event_status(festival.start_date, festival.end_date, today)
        if status != "ended":
            matches.append(RecentFestivalItem.model_validate({
                **festival.model_dump(), "event_status": status, "published_at": published_at.astimezone(KST),
            }))

    matches.sort(key=lambda festival: festival.festival_id)
    matches.sort(key=lambda festival: festival.published_at, reverse=True)
    offset = (query.page - 1) * query.page_size
    return RecentFestivalPage(
        items=matches[offset : offset + query.page_size],
        total=len(matches),
        page=query.page,
        page_size=query.page_size,
    )


@router.get("/festivals/discover")
async def list_discover_festivals(query: Annotated[DiscoverFestivalQuery, Query()]) -> DiscoverFestivalPage:
    today = datetime.now(KST).date()
    seed = query.seed if query.seed is not None else f"{today:%Y%m%d}-{secrets.token_hex(4)}"
    if uses_festival_db():
        return await festival_store.list_discover_festivals(query.region, query.page, query.page_size, seed)

    matches: list[FestivalListItem] = []
    for festival, _ in mock_festival_store.public_festivals_with_publication():
        if festival.event_status == "cancelled" or (query.region != "ALL" and festival.region_code != query.region):
            continue
        status = _event_status(festival.start_date, festival.end_date, today)
        if status != "ended":
            matches.append(FestivalListItem.model_validate({**festival.model_dump(), "event_status": status}))

    matches.sort(key=lambda festival: (
        hashlib.md5(f"{seed}:{festival.festival_id}".encode("utf-8"), usedforsecurity=False).hexdigest(),
        festival.festival_id,
    ))
    offset = (query.page - 1) * query.page_size
    return DiscoverFestivalPage(
        items=matches[offset : offset + query.page_size],
        seed=seed,
        total=len(matches),
        page=query.page,
        page_size=query.page_size,
    )


@router.get("/festivals/{festival_id}")
async def get_festival(
    festival_id: Annotated[str, Path(pattern=FESTIVAL_ID_PATTERN)],
) -> FestivalDetail:
    if uses_festival_db():
        festival = await festival_store.get_festival(festival_id)
    else:
        festival = get_public_mock_festival(festival_id)
    if festival is None:
        raise ApiError(404, "FESTIVAL_NOT_FOUND", "축제를 찾을 수 없습니다.")
    return festival
