import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from html.parser import HTMLParser
from typing import Any
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")
FESTIVAL_CATEGORY = "festival"
FESTIVAL_CLASS = "EV01"
CLASS_UNVERIFIED = "class_unverified"
NOT_FESTIVAL_CLASS = "not_festival_class"
COORDS_OUT_OF_RANGE = "coords_out_of_range"
TOURAPI_COMMON_TEXT_FIELDS = ("overview",)
TOURAPI_INTRO_TEXT_FIELDS = (
    "program", "subevent", "playtime", "agelimit",
    "usetimefestival", "bookingplace", "eventplace",
)
TOURAPI_SOURCE_TEXT_FIELDS = (*TOURAPI_COMMON_TEXT_FIELDS, *TOURAPI_INTRO_TEXT_FIELDS)
TOURAPI_CATEGORIES = {FESTIVAL_CLASS: FESTIVAL_CATEGORY, "EV02": "performance", "EV03": "event"}
REGION_CODES = {
    "11": "SEOUL",
    "26": "BUSAN",
    "27": "DAEGU",
    "28": "INCHEON",
    "29": "GWANGJU",
    "30": "DAEJEON",
    "31": "ULSAN",
    "36110": "SEJONG",
    "36": "SEJONG",
    "41": "GYEONGGI",
    "42": "GANGWON",
    "51": "GANGWON",
    "43": "CHUNGBUK",
    "44": "CHUNGNAM",
    "45": "JEONBUK",
    "52": "JEONBUK",
    "46": "JEONNAM",
    "47": "GYEONGBUK",
    "48": "GYEONGNAM",
    "50": "JEJU",
}
AREA_CODES = {
    "1": "SEOUL",
    "2": "INCHEON",
    "3": "DAEJEON",
    "4": "DAEGU",
    "5": "GWANGJU",
    "6": "BUSAN",
    "7": "ULSAN",
    "8": "SEJONG",
    "31": "GYEONGGI",
    "32": "GANGWON",
    "33": "CHUNGBUK",
    "34": "CHUNGNAM",
    "35": "GYEONGBUK",
    "36": "GYEONGNAM",
    "37": "JEONBUK",
    "38": "JEONNAM",
    "39": "JEJU",
}


@dataclass
class FestivalRecord:
    source_item_id: str
    title: str | None
    start_date: date | None
    end_date: date | None
    venue_name: str | None
    address: str | None
    latitude: float | None
    longitude: float | None
    coords_source: str | None
    region_code: str | None
    category: str
    source_class_level1: str | None
    source_class_level2: str | None
    source_class_code: str | None
    summary: str | None
    admission_fee_text: str | None
    image_url: str | None
    thumbnail_url: str | None
    image_copyright_type: str | None
    official_url: str | None
    organizer: str | None
    event_status: str
    source_updated_at: datetime | None
    review_status: str
    publishable: bool
    issues: list[str]
    raw_checksum: str
    listing_updated_at: datetime | None

    def __post_init__(self) -> None:
        # 기존 레코드 필드 계약(festivals.jsonl·test_I3_record_fields)을 유지하면서 원문 필드를 전달한다.
        self.source_texts: dict[str, str | None] = {}


def _text(value: Any) -> str | None:
    return (str(value).strip() or None) if value is not None else None


def _region(item: dict[str, Any]) -> str | None:
    code = _text(item.get("lDongRegnCd"))
    if code == "12":
        district = _text(item.get("lDongSignguCd")) or ""
        if re.fullmatch(r"[0-9]{3}", district) and 200 <= int(district) <= 399:
            return "GWANGJU"
        return "JEONNAM"
    return REGION_CODES.get(code or "") or AREA_CODES.get(_text(item.get("areacode")) or "")


def _parse_date(value: Any) -> date | None:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{8}", value):
        return None
    try:
        return datetime.strptime(value, "%Y%m%d").date()
    except ValueError:
        return None


def _dates(item: dict[str, Any], issues: list[str]) -> tuple[date | None, date | None]:
    start = _parse_date(item.get("eventstartdate"))
    end = _parse_date(item.get("eventenddate"))
    if start is None or end is None:
        issues.append("date_invalid")
    elif end < start:
        issues.append("date_invalid")
        return None, None
    return start, end


def _coordinates(latitude: Any, longitude: Any) -> tuple[float, float] | None:
    try:
        lat, lng = float(latitude), float(longitude)
        if 33 <= lat <= 39 and 124 <= lng <= 132:
            return round(lat, 6), round(lng, 6)
    except (TypeError, ValueError, OverflowError):
        pass
    return None


def _images(
    item: dict[str, Any], issues: list[str]
) -> tuple[str | None, str | None, str | None]:
    image = _text(item.get("firstimage"))
    if image is None:
        return None, None, None
    copyright_type = _text(item.get("cpyrhtDivCd"))
    if copyright_type not in {"Type1", "Type3"}:
        issues.append("image_copyright_unknown")
        return None, None, None
    return image, _text(item.get("firstimage2")), copyright_type


def _event_status(start: date | None, end: date | None, today: date) -> str:
    if start is None or end is None:
        return "needs_review"
    if today < start:
        return "upcoming"
    if today > end:
        return "ended"
    return "ongoing"


def source_version(item: dict[str, Any]) -> datetime | None:
    value = item.get("modifiedtime")
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{14}", value):
        return None
    try:
        return datetime.strptime(value, "%Y%m%d%H%M%S").replace(tzinfo=KST)
    except ValueError:
        return None


def source_item_id(item: dict[str, Any]) -> str:
    return _text(item.get("contentid")) or ""


class _DetailHTML(HTMLParser):
    def __init__(self, value: str) -> None:
        super().__init__()
        self.parts: list[str] = []
        self.href: str | None = None
        self.feed(value)
        self.close()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "br":
            self.parts.append("\n")
        if self.href is None:
            for name, value in attrs:
                if name == "href":
                    self.href = value or ""
                    break

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def _detail_text(value: Any) -> str | None:
    content = _text(value)
    return _text("".join(_DetailHTML(content).parts)) if content else None


def extract_tourapi_source_texts(
    common: Mapping[str, Any] | None, intro: Mapping[str, Any] | None
) -> dict[str, str | None]:
    """detailCommon2·detailIntro2에서 5유형 판정용 원문 필드를 정리해 추출한다(요약·자르기 금지)."""
    texts: dict[str, str | None] = {}
    if common is not None:
        for field in TOURAPI_COMMON_TEXT_FIELDS:
            texts[field] = _detail_text(common.get(field))
    if intro is not None:
        for field in TOURAPI_INTRO_TEXT_FIELDS:
            texts[field] = _detail_text(intro.get(field))
    return texts


def _summary(value: Any) -> str | None:
    content = _detail_text(value)
    if content is None:
        return None
    content = content.replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"\n[^\S\n]*\n(?:[^\S\n]*\n)*", "\n\n", content)[:2000].rstrip()


def _official_url(value: str | None) -> str | None:
    if value is None:
        return None
    if "<" in value:
        value = _text(_DetailHTML(value).href) or ""
    scheme, separator, _ = value.partition("://")
    return value if separator and scheme.lower() in {"https", "http"} else None


def normalize_festival(
    item: dict[str, Any],
    common: dict[str, Any] | None = None,
    intro: dict[str, Any] | None = None,
    *,
    today: date,
    details_requested: bool = True,
) -> FestivalRecord:
    issues: list[str] = []
    title = _text(item.get("title"))
    region = _region(item)
    if title is None:
        issues.append("title_missing")
    if region is None:
        issues.append("region_unknown")
    start, end = _dates(item, issues)
    address_parts = [_text(item.get(field)) for field in ("addr1", "addr2")]
    address = " ".join(part for part in address_parts if part) or None
    coords = _coordinates(item.get("mapy"), item.get("mapx"))
    coords_source = "tourapi" if coords else None
    if coords is None:
        # 카카오 주소 검색 결과는 저장할 수 없어 좌표를 보정하지 않는다(DB 설계서 6-3 coords_source).
        # 좌표는 NULL로 두고 목록·상세에는 남기며, 지도 마커와 좌표가 필요한 기능에서만 빠진다.
        issues.append(COORDS_OUT_OF_RANGE)
    lat, lng = coords if coords is not None else (None, None)
    image, thumbnail, copyright_type = _images(item, issues)

    class_level1 = _text(item.get("lclsSystm1"))
    class_level2 = _text(item.get("lclsSystm2"))
    class_code = _text(item.get("lclsSystm3"))
    category = TOURAPI_CATEGORIES.get(class_level2, "unknown")
    if class_level2 is None:
        issues.append(CLASS_UNVERIFIED)
    elif class_level2 not in TOURAPI_CATEGORIES:
        issues.append(NOT_FESTIVAL_CLASS)
    publishable = (
        class_level2 in TOURAPI_CATEGORIES
        and all(value is not None for value in (title, start, end, region))
    )
    if details_requested and (not common or not intro):
        issues.append("detail_missing")
    raw_json = json.dumps([item, common, intro], sort_keys=True, ensure_ascii=False)
    source_texts = extract_tourapi_source_texts(common, intro)
    common = common or {}
    intro = intro or {}
    updated_at = source_version(item)
    record = FestivalRecord(
        source_item_id=source_item_id(item),
        title=title,
        start_date=start,
        end_date=end,
        venue_name=_text(intro.get("eventplace")),
        address=address,
        latitude=lat,
        longitude=lng,
        coords_source=coords_source,
        region_code=region,
        category=category,
        source_class_level1=class_level1,
        source_class_level2=class_level2,
        source_class_code=class_code,
        summary=_summary(common.get("overview")),
        admission_fee_text=_detail_text(intro.get("usetimefestival")),
        image_url=image,
        thumbnail_url=thumbnail,
        image_copyright_type=copyright_type,
        official_url=_official_url(_text(intro.get("eventhomepage")) or _text(common.get("homepage"))),
        organizer=_text(intro.get("sponsor1")),
        event_status=_event_status(start, end, today),
        source_updated_at=updated_at,
        review_status="approved" if publishable else "pending",
        publishable=publishable,
        issues=issues,
        raw_checksum=hashlib.sha256(raw_json.encode()).hexdigest(),
        listing_updated_at=updated_at,
    )
    record.source_texts = source_texts
    return record
