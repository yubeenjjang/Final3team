"""Render A07 verification explicitly without inferring route/control matches."""

from datetime import datetime
from urllib.parse import urlsplit


_KINDS = {"subway_station", "subway_line", "bus_stop", "bus_route", "road_segment"}
_ID_KINDS = {"facility": {"subway_station", "bus_stop"}, "tmap_station": {"subway_station", "bus_stop"},
             "seoul_subway": {"subway_line"}, "seoul_bus": {"bus_route"},
             "tago_bus": {"bus_route"}, "its_link": {"road_segment"}}
_MISSING = {"targets", "target_ids", "source_published_at", "effective_from", "effective_to", "source_url"}
_LABELS = {"targets": "통제 대상", "target_ids": "대상 ID", "source_published_at": "원문 게시 시각",
           "effective_from": "효력 시작", "effective_to": "효력 종료", "source_url": "원문 주소",
           "verification": "확인 상태", "source": "발행 출처"}


def _time(value):
    try:
        return isinstance(value, str) and datetime.fromisoformat(value).utcoffset() is not None
    except ValueError:
        return False


def _url(value):
    if not isinstance(value, str) or len(value) > 2048:
        return None
    try:
        parsed = urlsplit(value)
        return value if (parsed.scheme in {"http", "https"} and parsed.hostname
                         and parsed.username is None and parsed.password is None) else None
    except ValueError:
        return None


def present_notice(item, *, stale=False):
    """Return display text and narrow evidence; unknown titles never become claims.

    API verification and actual required metadata must agree. These checks do
    not establish that a notice affects a queried route or is active right now.
    """
    if not isinstance(item, dict) or not all(isinstance(item.get(k), str) and item[k].strip()
                                           for k in ("notice_id", "title")):
        raise ValueError("invalid notice identity")
    # Preserve the old missing-evidence failure while treating complete legacy
    # records without W93 metadata conservatively as unverified.
    if "verification" not in item and not all(item.get(k) for k in
            ("source", "published_at", "effective_from", "effective_to")):
        raise ValueError("missing legacy notice evidence")
    source = item.get("source") if isinstance(item.get("source"), str) else None
    verification = item.get("verification")
    valid_verification = (isinstance(verification, dict)
        and verification.get("status") in {"verified", "unverified"}
        and isinstance(verification.get("missing"), list)
        and all(isinstance(k, str) and k in _MISSING for k in verification["missing"]))
    missing = set(verification["missing"]) if valid_verification else {"verification"}
    if not source or not source.strip():
        missing.add("source")
    targets = []
    raw_targets = item.get("targets")
    valid_targets = isinstance(raw_targets, list) and len(raw_targets) <= 50
    if valid_targets:
        for target in raw_targets:
            if (not isinstance(target, dict) or not isinstance(target.get("kind"), str)
                    or target["kind"] not in _KINDS or not isinstance(target.get("name"), str)
                    or not target["name"].strip()):
                valid_targets = False
                break
            targets.append({key: target[key] for key in ("kind", "name", "id", "id_system", "line")
                            if isinstance(target.get(key), str) and target[key].strip()})
    if not valid_targets:
        targets = []
    if item.get("type") != "operation":
        if not targets:
            missing.add("targets")
        elif any(not target.get("id") or target.get("kind") not in _ID_KINDS.get(target.get("id_system"), set())
                 for target in targets):
            missing.add("target_ids")
    for field in ("source_published_at", "effective_from", "effective_to"):
        if not _time(item.get(field)):
            missing.add(field)
    if _time(item.get("effective_from")) and _time(item.get("effective_to")):
        if datetime.fromisoformat(item["effective_from"]) >= datetime.fromisoformat(item["effective_to"]):
            missing.update(("effective_from", "effective_to"))
    url = _url(item.get("source_url"))
    if url is None:
        missing.add("source_url")
    verified = bool(valid_verification and verification["status"] == "verified" and not missing)
    evidence = {"notice_id": item["notice_id"], "title": item["title"], "source": source,
                "source_url": url, "published_at": item.get("published_at") if _time(item.get("published_at")) else None,
                "source_published_at": item.get("source_published_at") if _time(item.get("source_published_at")) else None,
                "effective_from": item.get("effective_from") if _time(item.get("effective_from")) else None,
                "effective_to": item.get("effective_to") if _time(item.get("effective_to")) else None,
                "targets": targets, "verification": {"status": "verified" if verified else "unverified",
                                                        "missing": sorted(missing)},
                "current_control_confirmed": False, "freshness": "stale" if stale else "ok"}
    # A verified publication is not proof that this route intersects its target.
    timing = (f"출처 {source[:120] if source else '확인 불가'}, 원문 게시 {evidence['source_published_at'] or '확인 불가'}, "
              f"서비스 승인 {evidence['published_at'] or '확인 불가'}, "
              f"효력 {evidence['effective_from'] or '확인 불가'}~{evidence['effective_to'] or '확인 불가'}")
    if verified and not stale and source:
        target_text = ", ".join(f"{t['name'][:80]}" + (f"({t['line'][:40]})" if t.get("line") else "")
                                for t in targets[:5]) or "운영 안내"
        answer = f"[공지 근거 확인됨] {item['title'][:250]} / 대상 {target_text} ({timing})"
    else:
        reason = ", ".join(_LABELS[k] for k in sorted(missing)) or "확인 상태 또는 자료 최신성"
        answer = f"[확인 불가] 공지 {item['notice_id'][:80]}의 현재 통제 여부를 확정할 수 없습니다. 확인 필요: {reason} ({timing})"
    return answer, evidence
