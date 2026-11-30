import hashlib
import json
import re
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from urllib.parse import parse_qs, urlsplit

from api.ingestion.festivals.normalize import _coordinates, _detail_text, _event_status

SOURCE_ID = "seoul_culture"
SUPPLEMENT_FIELDS = ("official_url", "admission_fee_text")
SEOUL_SOURCE_TEXT_FIELDS = ("USE_TRGT", "THEMECODE", "IS_FREE", "PRO_TIME")
FESTIVAL_CLASSES = frozenset({
    "축제", "축제-문화/예술", "축제-전통/역사", "축제-자연/경관", "축제-시민화합", "축제-기타",
})
PORTAL_HOST = "culture.seoul.go.kr"
DETAIL_PATH = "/culture/culture/cultureEvent/view.do"


@dataclass(frozen=True)
class SeoulFestival:
    source_item_id: str
    source_url: str
    source_image_url: str | None
    raw_checksum: str
    title: str
    start_date: date
    end_date: date
    venue_name: str | None
    latitude: float | None
    longitude: float | None
    event_status: str
    official_url: str | None
    admission_fee_text: str | None
    source_texts: Mapping[str, str | None] = field(default_factory=dict)


def _text(value: object) -> str | None:
    if isinstance(value, str):
        return value.replace("\x00", "").strip() or None
    return None


def extract_seoul_source_texts(row: Mapping[str, object]) -> dict[str, str | None]:
    """서울 문화행사 응답에서 5유형 판정용 원문 필드를 정리해 추출한다."""
    return {
        name: _detail_text(_text(row.get(name)))
        for name in SEOUL_SOURCE_TEXT_FIELDS
    }


def _url(value: object) -> str | None:
    url = _text(value)
    if not url or any(character.isspace() for character in url):
        return None
    try:
        parts = urlsplit(url)
        if parts.scheme in {"http", "https"} and parts.hostname and parts.username is None:
            return url
    except ValueError:
        pass
    return None


def _item_id(url: str | None) -> str | None:
    if not url:
        return None
    parts = urlsplit(url)
    if parts.netloc.lower() != PORTAL_HOST or parts.path != DETAIL_PATH:
        return None
    codes = parse_qs(parts.query).get("cultcode", [])
    if len(codes) == 1 and re.fullmatch(r"[1-9][0-9]{0,19}", codes[0]):
        return codes[0]
    return None


def _date(value: object) -> date | None:
    if not isinstance(value, str) or not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}(?:[ T][0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?)?", value.strip(),
    ):
        return None
    try:
        return datetime.fromisoformat(value.strip()).date()
    except ValueError:
        return None


def normalized_title(value: str) -> str:
    return "".join(char for char in unicodedata.normalize("NFKC", value).casefold() if char.isalnum())


_YEAR_TOKEN_RE = re.compile(r"(?<![0-9])(?:19|20)[0-9]{2}(?![0-9])(?:\s*년)?")
_EDITION_TOKEN_RE = re.compile(r"(?:(?<![가-힣a-z0-9])제\s*)?(?<![0-9])[0-9]+\s*회")


def match_title_key(value: str) -> str:
    """서울 문화행사↔TourAPI 연결 비교용 제목 키를 만든다.

    NFKC·casefold 후 4자리 연도(1900~2099, '년' 포함)와 '제N회'/'N회'를 빼고
    영숫자만 남긴다. 연도·회차를 뺀 뒤 빈 문자열이 되면 원래 normalized_title을 쓴다.
    """
    normalized = unicodedata.normalize("NFKC", value).casefold()
    stripped = _YEAR_TOKEN_RE.sub(" ", normalized)
    stripped = _EDITION_TOKEN_RE.sub(" ", stripped)
    key = "".join(char for char in stripped if char.isalnum())
    return key or normalized_title(value)


def normalize_event(row: dict, today: date) -> tuple[SeoulFestival | None, str | None, str | None]:
    source_url = _url(row.get("HMPG_ADDR"))
    source_id = _item_id(source_url)
    start, end = _date(row.get("STRTDATE")), _date(row.get("END_DATE"))
    if start is None or end is None or end < start:
        return None, source_id, "DATE_INVALID"
    category = _text(row.get("CODENAME")) or ""
    if unicodedata.normalize("NFKC", category) not in FESTIVAL_CLASSES:
        return None, source_id, None
    title = _text(row.get("TITLE"))
    if not source_id or not source_url or not title or not normalized_title(title):
        return None, source_id, "REQUIRED_FIELD"

    lat, lng = _coordinates(row.get("LAT"), row.get("LOT")) or (None, None)
    fee = _text(row.get("USE_FEE"))
    if fee is None and _text(row.get("IS_FREE")) == "무료":
        fee = "무료"
    checksum = hashlib.sha256(json.dumps(row, sort_keys=True, ensure_ascii=True).encode()).hexdigest()
    return SeoulFestival(
        source_item_id=source_id, source_url=source_url, source_image_url=_url(row.get("MAIN_IMG")),
        raw_checksum=checksum, title=title, start_date=start, end_date=end, venue_name=_text(row.get("PLACE")),
        latitude=lat, longitude=lng, event_status=_event_status(start, end, today),
        official_url=_url(row.get("ORG_LINK")), admission_fee_text=fee,
        source_texts=extract_seoul_source_texts(row),
    ), source_id, None
