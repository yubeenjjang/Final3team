from datetime import date, datetime, timedelta
import re
from typing import Literal

from sqlalchemy import (
    Column, Date, Integer, MetaData, RowMapping, Table, Text, case, func, literal,
    literal_column, or_, select,
)
from sqlalchemy.sql.elements import ColumnElement

from api.ingestion.festivals.normalize import KST, TOURAPI_CATEGORIES
from api.ingestion.festivals.store import FESTIVAL_SOURCES, FESTIVALS, SOURCE_ID
from api.ingestion.visitkorea_likes.store import FESTIVAL_TRENDS, SOURCE_ID as VISITKOREA_LIKES_SOURCE
from api.schemas.festivals import (
    DiscoverFestivalPage, FestivalDetail, FestivalListItem, FestivalPage, FestivalQuery,
    PopularFestivalItem, PopularFestivalPage, RecentFestivalItem, RecentFestivalPage, RegionCode,
)
from api.services.admin_festivals import ADMIN_IMAGE_CREDIT, ADMIN_SOURCE_ID
from shared.db.session import user_db_session

_F = FESTIVALS.c
_SOURCE = FESTIVAL_SOURCES.c
_ENGAGEMENT_META = MetaData()
FESTIVAL_ENGAGEMENT_DAILY = Table(
    "festival_engagement_daily",
    _ENGAGEMENT_META,
    Column("festival_id", Text, primary_key=True),
    Column("day", Date, primary_key=True),
    Column("detail_views", Integer, nullable=False),
    Column("favorites_added", Integer, nullable=False),
)
_E = FESTIVAL_ENGAGEMENT_DAILY.c
_PUBLIC = (
    _F.source_class_level2.in_(tuple(TOURAPI_CATEGORIES)),
    _F.review_status == "approved", _F.published_at.is_not(None),
)
_IMAGE_CREDIT = "한국관광공사"
_SORT_ORDERS = {
    "start_date": _F.start_date.asc().nulls_last(),
    "-start_date": _F.start_date.desc().nulls_last(),
}
SEARCH_STATUS_PRIORITY = {"ongoing": 0, "upcoming": 1, "ended": 2}
# Agent의 지역 별칭과 일치하는지 API 시험에서 확인한다.
_REGION_NAMES: dict[RegionCode, tuple[str, ...]] = {
    "SEOUL": ("서울", "서울시", "서울특별시"),
    "BUSAN": ("부산", "부산시", "부산광역시"),
    "DAEGU": ("대구", "대구시", "대구광역시"),
    "INCHEON": ("인천", "인천시", "인천광역시"),
    "GWANGJU": ("광주", "광주광역시"),
    "DAEJEON": ("대전", "대전시", "대전광역시"),
    "ULSAN": ("울산", "울산시", "울산광역시"),
    "SEJONG": ("세종", "세종시", "세종특별자치시"),
    "GYEONGGI": ("경기", "경기도"),
    "GANGWON": ("강원", "강원도", "강원특별자치도"),
    "CHUNGBUK": ("충북", "충청북도"),
    "CHUNGNAM": ("충남", "충청남도"),
    "JEONBUK": ("전북", "전라북도", "전북특별자치도"),
    "JEONNAM": ("전남", "전라남도"),
    "GYEONGBUK": ("경북", "경상북도"),
    "GYEONGNAM": ("경남", "경상남도"),
    "JEJU": ("제주", "제주도", "제주특별자치도"),
}
SEARCH_REGION_CODES = {name: code for code, names in _REGION_NAMES.items() for name in names}
_SOURCE_REF = (
    select(_SOURCE.source_item_id)
    .where(_SOURCE.festival_id == _F.festival_id, _SOURCE.source_id == SOURCE_ID)
    .order_by(_SOURCE.source_item_id)
    .limit(1)
    .scalar_subquery()
    .label("source_ref")
)


def _admin_source_exists(festival_id: ColumnElement[str]) -> ColumnElement[bool]:
    return (
        select(_SOURCE.festival_id)
        .where(_SOURCE.festival_id == festival_id, _SOURCE.source_id == ADMIN_SOURCE_ID,
               _SOURCE.source_item_id == festival_id)
        .exists()
    )


_IS_ADMIN_SOURCE = _admin_source_exists(_F.festival_id).label("is_admin_source")
# 찜·동행 조회의 텍스트 SQL에서도 같은 EXISTS 식을 사용한다.
IS_ADMIN_FESTIVAL_SOURCE_SQL = str(
    _admin_source_exists(literal_column("f.festival_id")).compile(compile_kwargs={"literal_binds": True})
)


async def public_festival_names() -> list[tuple[str, str]]:
    async with user_db_session(user_id=None) as db:
        result = await db.execute(select(_F.festival_id, _F.title).where(*_PUBLIC))
        return [(festival_id, title) for festival_id, title in result]


def _event_status(today: date) -> ColumnElement[str]:
    return case(
        (_F.event_status == "cancelled", "cancelled"),
        (or_(_F.start_date.is_(None), _F.end_date.is_(None)), "needs_review"),
        (_F.start_date > today, "upcoming"),
        (_F.end_date < today, "ended"),
        else_="ongoing",
    )


def _list_columns(status: ColumnElement[str]) -> tuple[ColumnElement, ...]:
    return (
        _F.festival_id, _F.title.label("name"), _F.region_code, _F.venue_name,
        _F.latitude.label("lat"), _F.longitude.label("lng"), _F.start_date,
        _F.end_date, status.label("event_status"), _F.thumbnail_url, _F.image_url,
        _F.last_synced_at, _IS_ADMIN_SOURCE,
    )


def _filters(query: FestivalQuery, status: ColumnElement[str]) -> list[ColumnElement[bool]]:
    filters = list(_PUBLIC)
    if query.region != "ALL":
        filters.append(_F.region_code == query.region)
    if query.statuses:
        filters.append(status.in_(query.statuses))
    if query.q is not None:
        term = query.q.replace("!", "!!").replace("%", "!%").replace("_", "!_")
        pattern = f"%{term}%"
        compact_term = re.sub(r"\s+", "", query.q)
        region_code = SEARCH_REGION_CODES.get(compact_term)
        compact_term = compact_term.replace("!", "!!").replace("%", "!%").replace("_", "!_")
        compact_pattern = f"%{compact_term}%"
        text_matches = [
            _F.title.ilike(pattern, escape="!"),
            _F.venue_name.ilike(pattern, escape="!"),
            # 챗봇/모바일 입력에서 띄어쓰기를 생략해도 DB의 공식 명칭을 찾는다.
            func.replace(_F.title, " ", "").ilike(compact_pattern, escape="!"),
            func.replace(_F.venue_name, " ", "").ilike(compact_pattern, escape="!"),
        ]
        if region_code is not None:
            text_matches.append(_F.region_code == region_code)
        filters.append(or_(*text_matches))
    if query.date_from is not None or query.date_to is not None:
        filters.extend((_F.start_date.is_not(None), _F.end_date.is_not(None)))
    if query.date_from is not None:
        filters.append(_F.end_date >= query.date_from)
    if query.date_to is not None:
        filters.append(_F.start_date <= query.date_to)
    return filters


def festival_image_credit(
    image_url: str | None, thumbnail_url: str | None, is_admin_source: bool,
) -> str | None:
    if not (image_url or thumbnail_url):
        return None
    return ADMIN_IMAGE_CREDIT if is_admin_source else _IMAGE_CREDIT


def _response_values(row: RowMapping) -> dict[str, object]:
    values = dict(row)
    values["source"] = "admin" if row.is_admin_source else "tourapi"
    values["image_credit"] = festival_image_credit(row.image_url, row.thumbnail_url, row.is_admin_source)
    synced_at = row.last_synced_at
    values["last_synced_at"] = synced_at.astimezone(KST).isoformat() if synced_at else ""
    return values


def _search_order(status: ColumnElement[str]) -> tuple[ColumnElement, ...]:
    status_order = case(SEARCH_STATUS_PRIORITY, value=status, else_=len(SEARCH_STATUS_PRIORITY))
    soonest_date = case(
        (status == "ongoing", _F.end_date),
        (status != "ended", _F.start_date),
    )
    latest_end_date = case((status == "ended", _F.end_date))
    return (
        status_order.asc(),
        soonest_date.asc().nulls_last(),
        latest_end_date.desc().nulls_last(),
        _F.title.collate("ko-x-icu").asc(),
        _F.festival_id.asc(),
    )


async def list_festivals(query: FestivalQuery) -> FestivalPage:
    async with user_db_session(user_id=None) as db:
        # Set isolation before the session checks out a connection or runs its first query.
        await db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        status = _event_status(datetime.now(KST).date())
        filters = _filters(query, status)
        count = await db.execute(
            select(func.count()).select_from(FESTIVALS).where(*filters)
        )
        total = count.scalar_one()
        offset = (query.page - 1) * query.page_size
        items: list[FestivalListItem] = []
        if offset < total:
            if query.q is not None or query.sort == "name":
                order_by = _search_order(status)
            else:
                order_by = (_SORT_ORDERS[query.sort], _F.festival_id.asc())
            page = await db.execute(
                select(*_list_columns(status))
                .where(*filters)
                .order_by(*order_by)
                .offset(offset)
                .limit(query.page_size)
            )
            items = [FestivalListItem.model_validate(_response_values(row)) for row in page.mappings()]
    return FestivalPage(items=items, total=total, page=query.page, page_size=query.page_size, is_mock=False)


async def list_recent_festivals(
    region: RegionCode | Literal["ALL"], page: int, page_size: int,
) -> RecentFestivalPage:
    status = _event_status(datetime.now(KST).date())
    filters = [*_PUBLIC, status.not_in(("cancelled", "ended"))]
    if region != "ALL":
        filters.append(_F.region_code == region)

    offset = (page - 1) * page_size
    items: list[RecentFestivalItem] = []
    async with user_db_session(user_id=None) as db:
        await db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        count = await db.execute(select(func.count()).select_from(FESTIVALS).where(*filters))
        total = count.scalar_one()
        if offset < total:
            rows = await db.execute(
                select(*_list_columns(status), _F.published_at)
                .where(*filters)
                .order_by(_F.published_at.desc(), _F.festival_id.asc())
                .offset(offset)
                .limit(page_size)
            )
            items = [RecentFestivalItem.model_validate({
                **_response_values(row), "published_at": row.published_at.astimezone(KST),
            }) for row in rows.mappings()]
    return RecentFestivalPage(items=items, total=total, page=page, page_size=page_size, is_mock=False)


async def list_popular_festivals(
    region: RegionCode | Literal["ALL"], page: int, page_size: int,
) -> PopularFestivalPage:
    today = datetime.now(KST).date()
    window_start = today - timedelta(days=6)
    status = _event_status(today)
    popular_filters = [*_PUBLIC, status.in_(("upcoming", "ongoing"))]
    if region != "ALL":
        popular_filters.append(_F.region_code == region)

    engagement = (
        select(
            _E.festival_id,
            func.coalesce(func.sum(_E.detail_views), 0).label("views_7d"),
            func.coalesce(func.sum(_E.favorites_added), 0).label("favorites_7d"),
        )
        .where(_E.day >= window_start, _E.day <= today)
        .group_by(_E.festival_id)
        .subquery("eng")
    )
    views_col = func.coalesce(engagement.c.views_7d, 0)
    favorites_col = func.coalesce(engagement.c.favorites_7d, 0)

    trends = FESTIVAL_TRENDS.c
    visitkorea_rows = (trends.source_id == VISITKOREA_LIKES_SOURCE, trends.match_status == "matched")
    latest_round = select(func.max(trends.crawled_at)).where(*visitkorea_rows).scalar_subquery()
    latest_likes = (
        select(trends.festival_id, func.max(trends.mention_count).label("likes"))
        .where(*visitkorea_rows, trends.crawled_at == latest_round)
        .group_by(trends.festival_id)
        .subquery("latest_likes")
    )

    offset = (page - 1) * page_size
    items: list[PopularFestivalItem] = []
    async with user_db_session(user_id=None) as db:
        await db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        total = (await db.execute(select(func.count()).select_from(FESTIVALS).where(*popular_filters))).scalar_one()
        if offset < total:
            rows = await db.execute(
                select(
                    *_list_columns(status),
                    views_col.label("views_7d"),
                    favorites_col.label("favorites_7d"),
                )
                .select_from(
                    FESTIVALS.outerjoin(engagement, engagement.c.festival_id == _F.festival_id)
                    .outerjoin(latest_likes, latest_likes.c.festival_id == _F.festival_id)
                )
                .where(*popular_filters)
                .order_by(func.coalesce(latest_likes.c.likes, 0).desc(), *_search_order(status))
                .offset(offset)
                .limit(page_size)
            )
            items = [PopularFestivalItem.model_validate(_response_values(row)) for row in rows.mappings()]

    return PopularFestivalPage(
        items=items, window="7d", total=total, page=page, page_size=page_size,
        fallback=None, is_mock=False,
    )


async def list_discover_festivals(
    region: RegionCode | Literal["ALL"], page: int, page_size: int, seed: str,
) -> DiscoverFestivalPage:
    status = _event_status(datetime.now(KST).date())
    filters = [*_PUBLIC, status.not_in(("cancelled", "ended"))]
    if region != "ALL":
        filters.append(_F.region_code == region)

    offset = (page - 1) * page_size
    items: list[FestivalListItem] = []
    async with user_db_session(user_id=None) as db:
        await db.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        count = await db.execute(select(func.count()).select_from(FESTIVALS).where(*filters))
        total = count.scalar_one()
        if offset < total:
            rows = await db.execute(
                select(*_list_columns(status))
                .where(*filters)
                .order_by(func.md5(literal(f"{seed}:") + _F.festival_id).asc(), _F.festival_id.asc())
                .offset(offset)
                .limit(page_size)
            )
            items = [FestivalListItem.model_validate(_response_values(row)) for row in rows.mappings()]
    return DiscoverFestivalPage(items=items, seed=seed, total=total, page=page, page_size=page_size, is_mock=False)


async def get_festival(festival_id: str) -> FestivalDetail | None:
    async with user_db_session(user_id=None) as db:
        status = _event_status(datetime.now(KST).date())
        result = await db.execute(
            select(
                *_list_columns(status), _F.address, _F.summary.label("overview"),
                _F.admission_fee_text.label("fee_text"), _F.official_url.label("homepage_url"),
                _F.image_copyright_type, _SOURCE_REF,
            ).where(*_PUBLIC, _F.festival_id == festival_id)
        )
        row = result.mappings().one_or_none()
    if row is None:
        return None

    values = _response_values(row)
    values["overview"] = row.overview or ""
    values["source_ref"] = row.festival_id if row.is_admin_source else row.source_ref or ""
    values["is_mock"] = False
    values["image_copyright"] = (
        {"type": row.image_copyright_type, "credit": values["image_credit"],
         "modify_allowed": row.image_copyright_type == "Type1"}
        if values["image_credit"] and row.image_copyright_type
        else None
    )
    return FestivalDetail.model_validate(values)
