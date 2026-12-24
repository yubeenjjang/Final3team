from contextlib import nullcontext
from dataclasses import dataclass
from time import sleep

import httpx2

URL = "https://korean.visitkorea.or.kr/kfes/list/selectWntyFstvlList.do"
PAGE_SIZE = 12
MAX_PAGES = 100


class VisitKoreaError(RuntimeError):
    pass


@dataclass(frozen=True)
class FestivalLikes:
    source_item_id: str
    count: int
    rank: int


@dataclass
class CollectionCounts:
    received: int = 0
    matched: int = 0
    pages: int = 0


def _request_page(client: httpx2.Client, start: int) -> httpx2.Response:
    for attempt in range(2):
        if start or attempt:
            sleep(1)
        try:
            response = client.post(
                URL,
                data={"startIdx": str(start), "searchType": "B", "searchDate": "",
                      "searchArea": "", "searchCate": ""},
                headers={"User-Agent": "festival-like-collector/1.0"},
                timeout=15.0,
                follow_redirects=False,
            )
        except httpx2.TransportError:
            continue
        if response.is_success:
            return response
        if response.status_code not in (408, 429) and not response.is_server_error:
            break
    raise VisitKoreaError("HTTP_ERROR")


def _read_page(response: httpx2.Response) -> tuple[int, list[dict]]:
    try:
        body = response.json()
    except ValueError:
        raise VisitKoreaError("INVALID_RESPONSE") from None
    if not isinstance(body, dict):
        raise VisitKoreaError("INVALID_RESPONSE")
    total, rows = body.get("totalCnt"), body.get("resultList")
    if (type(total) is not int or total < 0 or not isinstance(rows, list)
            or len(rows) > PAGE_SIZE or any(not isinstance(row, dict) for row in rows)):
        raise VisitKoreaError("INVALID_RESPONSE")
    return total, rows


def fetch_likes(counts: CollectionCounts, http_client: httpx2.Client | None = None) -> list[FestivalLikes]:
    records: dict[str, FestivalLikes] = {}
    total = None
    with nullcontext(http_client) if http_client is not None else httpx2.Client() as client:
        for page in range(MAX_PAGES):
            start = page * PAGE_SIZE
            counts.pages += 1
            page_total, rows = _read_page(_request_page(client, start))
            if total is None:
                total = page_total
                if total > MAX_PAGES * PAGE_SIZE:
                    raise VisitKoreaError("PAGE_LIMIT")
            if page_total != total or (start < total and not rows):
                raise VisitKoreaError("INCOMPLETE_LISTING")
            for rank, row in enumerate(rows, counts.received + 1):
                item_id, likes = row.get("cmsCntntsId"), row.get("likeCnt")
                if (isinstance(item_id, str) and item_id.isascii() and item_id.isdecimal()
                        and type(likes) is int and likes >= 0):
                    records.setdefault(item_id, FestivalLikes(item_id, likes, rank))
            counts.received += len(rows)
            if start + PAGE_SIZE >= total:
                break

    if len(records) * 10 < total * 9:
        raise VisitKoreaError("INCOMPLETE_LISTING")
    if not any(record.count for record in records.values()):
        raise VisitKoreaError("NO_LIKES")
    return list(records.values())
