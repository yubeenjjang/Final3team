import re
from collections.abc import Iterator
from contextlib import contextmanager
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from api.errors import ApiError
from api.providers.quota import QuotaGuard
from api.schemas import admin_management as schema
from shared.db.session import service_db_session

_CODE = re.compile(r"[a-zA-Z0-9_.-]{1,80}")


@contextmanager
def _read_session() -> Iterator[Session]:
    try:
        with service_db_session() as db:
            db.execute(text("SET TRANSACTION READ ONLY"))
            yield db
    except (SQLAlchemyError, ValueError):
        raise ApiError(503, "ADMIN_DATA_UNAVAILABLE", "관리 데이터를 불러올 수 없어요.", True) from None


def _page(query: schema.PageQuery, sql: str, **params):
    with _read_session() as db:
        rows = db.execute(text(sql), {
            **params, "take": query.page_size + 1, "skip": query.offset,
        }).mappings().all()
        return {"items": [dict(item) for item in rows[:query.page_size]], "page": query.page,
                "has_next": len(rows) > query.page_size}


def members(query: schema.MemberQuery):
    return _page(query, """
        SELECT u.user_id, p.display_name, p.role, u.status, u.created_at, u.last_login_at
        FROM public.users u JOIN public.profiles p USING (user_id)
        WHERE (CAST(:status AS text) IS NULL OR u.status = :status)
          AND (CAST(:q AS text) IS NULL
               OR strpos(lower(coalesce(p.display_name, '')), lower(:q)) > 0
               OR CAST(u.user_id AS text) = lower(:q))
        ORDER BY u.created_at DESC, u.user_id DESC LIMIT :take OFFSET :skip
    """, status=query.status, q=query.q)


_RELATED_REPORT = """
    (r.target_type = 'user' AND r.target_id = CAST(:id AS text))
    OR (r.target_type = 'companion_post' AND EXISTS (
        SELECT 1 FROM public.companion_posts p WHERE p.post_id = r.target_id AND p.author_id = :id
    ))
    OR (r.target_type = 'chat_message' AND EXISTS (
        SELECT 1 FROM public.chat_messages m
        WHERE m.message_id = CASE WHEN r.target_id ~ '^[0-9]{1,19}$'
            THEN CASE WHEN CAST(r.target_id AS numeric) <= 9223372036854775807
                THEN CAST(r.target_id AS bigint) END END
          AND m.sender_id = :id
    ))
"""


def _member(db: Session, user_id: UUID, *, lock: bool = False) -> dict:
    clause = " FOR UPDATE OF u, p" if lock else ""
    row = db.execute(text("""
        SELECT u.user_id, p.display_name, p.role, u.status, u.created_at, u.last_login_at
        FROM public.users u JOIN public.profiles p USING (user_id)
        WHERE u.user_id = :id
    """ + clause), {"id": user_id}).mappings().one_or_none()
    if row is None:
        raise ApiError(404, "MEMBER_NOT_FOUND", "회원을 찾을 수 없어요.")
    return dict(row)


def member_detail(user_id: UUID) -> dict:
    with _read_session() as db:
        params = {"id": user_id}
        member = _member(db, user_id)
        reports = db.execute(text(f"""
            SELECT r.report_id, r.target_type, r.status, r.reason, m.action, r.created_at,
                   count(*) FILTER (WHERE r.status IN ('received', 'reviewing')) OVER () AS pending
            FROM public.reports r LEFT JOIN public.report_moderation m USING (report_id)
            WHERE {_RELATED_REPORT}
            ORDER BY r.created_at DESC, r.report_id DESC LIMIT 50
        """), params).mappings().all()
        events = db.execute(text("""
            SELECT event_id, actor_id, action, previous_value, new_value, reason, report_id, created_at
            FROM public.member_management_events WHERE user_id = :id
            ORDER BY event_id DESC LIMIT 50
        """), params).mappings().all()
        return {"member": member, "reports": [dict(row) for row in reports],
                "open_report_count": reports[0]["pending"] if reports else 0,
                "events": [dict(row) for row in events]}


def change_member(user_id: UUID, actor_id: UUID, change: schema.MemberChange) -> dict:
    if user_id == actor_id:
        raise ApiError(409, "SELF_MEMBER_CHANGE", "본인의 역할이나 상태는 변경할 수 없어요.")
    with service_db_session() as db:
        db.execute(text("SELECT pg_advisory_xact_lock(hashtext('noldaga:member-management'))"))
        actor = _member(db, actor_id, lock=True)
        if actor["role"] != "admin" or actor["status"] != "active":
            raise ApiError(403, "FORBIDDEN", "활성 관리자만 회원을 변경할 수 있어요.")
        member = _member(db, user_id, lock=True)
        if member["status"] == "deleted":
            raise ApiError(409, "MEMBER_DELETED", "탈퇴한 회원은 변경할 수 없어요.")
        field = "role" if change.role is not None else "status"
        old = member[field]
        new = change.role if change.role is not None else change.status
        if old == new:
            return member
        if member["role"] == "admin" and member["status"] == "active":
            count = db.scalar(text("""
                SELECT count(*) FROM public.users u JOIN public.profiles p USING (user_id)
                WHERE u.status = 'active' AND p.role = 'admin'
            """))
            if count <= 1:
                raise ApiError(409, "LAST_ADMIN", "마지막 활성 관리자는 변경할 수 없어요.")
        if change.report_id and not db.scalar(text(f"""
            SELECT 1 FROM public.reports r WHERE r.report_id = :report AND ({_RELATED_REPORT})
        """), {"id": user_id, "report": change.report_id}):
            raise ApiError(422, "UNRELATED_REPORT", "이 회원과 관련된 신고만 연결할 수 있어요.")
        params = {"id": user_id, "value": new}
        if field == "role":
            db.execute(text("UPDATE public.profiles SET role = :value WHERE user_id = :id"), params)
        else:
            db.execute(text("UPDATE public.users SET status = :value WHERE user_id = :id"), params)
        db.execute(text("""
            INSERT INTO public.member_management_events
                (user_id, actor_id, action, previous_value, new_value, reason, report_id)
            VALUES (:id, :actor, :action, :old, :value, :reason, :report)
        """), {**params, "actor": actor_id, "action": f"{field}_changed", "old": old,
               "reason": change.reason, "report": change.report_id})
        return {**member, field: new}


def companions(query: schema.CompanionQuery):
    return _page(query, """
        SELECT p.post_id, p.festival_id, f.title AS festival_name, p.author_id,
               a.display_name AS author_name, p.status, p.meet_at, p.capacity,
               p.approved_count, p.memo, p.hidden_at, p.created_at
        FROM public.companion_posts p
        JOIN public.festivals f USING (festival_id)
        LEFT JOIN public.profiles a ON a.user_id = p.author_id
        WHERE (CAST(:status AS text) IS NULL OR p.status = :status)
          AND (CAST(:hidden AS boolean) IS NULL OR (p.hidden_at IS NOT NULL) = :hidden)
          AND (CAST(:q AS text) IS NULL
               OR strpos(lower(f.title), lower(:q)) > 0
               OR strpos(lower(coalesce(a.display_name, '')), lower(:q)) > 0
               OR p.post_id = :q OR p.festival_id = :q OR CAST(p.author_id AS text) = lower(:q))
        ORDER BY p.created_at DESC, p.post_id DESC LIMIT :take OFFSET :skip
    """, status=query.status, hidden=query.hidden, q=query.q)


def companion_reports(post_id: str, query: schema.PageQuery):
    return _page(query, """
        SELECT r.report_id, r.target_type, r.status, r.reason, m.action, r.created_at
        FROM public.reports r LEFT JOIN public.report_moderation m USING (report_id)
        WHERE r.target_type = 'companion_post' AND r.target_id = :post_id
        ORDER BY r.created_at DESC, r.report_id DESC LIMIT :take OFFSET :skip
    """, post_id=post_id)


def activity(query: schema.ActivityQuery):
    return _page(query, """
        WITH activity AS (
            SELECT 'festival:' || change_id AS record_id, 'festival' AS kind,
                   coalesce(CAST(actor_user_id AS text), after_value ->> 'reviewer') AS actor_id,
                   festival_id AS target, field AS action,
                   coalesce(reason, after_value ->> 'reason') AS reason, changed_at AS occurred_at
            FROM public.festival_change_history WHERE actor = 'admin'
            UNION ALL
            SELECT 'report:' || r.report_id, 'report', CAST(r.handled_by AS text), r.report_id,
                   m.action, m.note, r.handled_at
            FROM public.reports r JOIN public.report_moderation m USING (report_id)
            WHERE r.handled_at IS NOT NULL
            UNION ALL
            SELECT 'chat_access:' || access_id, 'chat_access', CAST(admin_id AS text),
                   coalesce(report_id, room_id), 'read_chat', reason, created_at
            FROM public.chat_admin_access
            UNION ALL
            SELECT 'rag_document:' || event_id, 'rag_document', CAST(actor AS text), CAST(document_id AS text),
                   action, reason, created_at
            FROM public.rag_document_events
            UNION ALL
            SELECT 'member:' || event_id, 'member', CAST(actor_id AS text), CAST(user_id AS text),
                   action, reason, created_at
            FROM public.member_management_events
            UNION ALL
            SELECT 'notice:' || event_id, 'notice', CAST(actor AS text), notice_id,
                   action, reason, created_at
            FROM public.notice_events
        )
        SELECT * FROM activity WHERE CAST(:kind AS text) IS NULL OR kind = :kind
        ORDER BY occurred_at DESC, record_id DESC LIMIT :take OFFSET :skip
    """, kind=query.kind)


def _issues(raw) -> list[dict[str, str]]:
    entries = raw.get("errors") if isinstance(raw, dict) else raw
    if not isinstance(entries, list):
        return []
    result = []
    for entry in entries[:20]:
        if not isinstance(entry, dict):
            continue
        stage, code = entry.get("stage"), entry.get("code")
        if isinstance(stage, str) and isinstance(code, str) and _CODE.fullmatch(stage) and _CODE.fullmatch(code):
            result.append({"stage": stage, "code": code})
    return result


def providers() -> schema.ProviderOverview:
    with _read_session() as db:
        sources = db.execute(text("""
            SELECT source_id, name, status, is_realtime, last_success_at
            FROM public.data_sources ORDER BY name, source_id
        """)).mappings().all()
        jobs = db.execute(text("""
            SELECT job_id, source_id, status, started_at, ended_at, scanned, inserted, updated, rejected, error
            FROM public.ingestion_jobs ORDER BY started_at DESC, job_id DESC LIMIT 20
        """)).mappings().all()
    quotas = []
    unavailable = []
    for label, options in (("route", {}), ("crowd", {"crowd": True}), ("festival_info", {"info": True})):
        try:
            status = QuotaGuard(**options).status()
        except (OSError, ValueError, KeyError):
            unavailable.append(label)
            continue
        for provider, counts in status.items():
            quotas.append({"provider": provider, **counts, "remaining": max(0, counts["limit"] - counts["used"])})
    return schema.ProviderOverview(
        sources=sources, quotas=quotas, unavailable_quota_groups=unavailable,
        recent_jobs=[{**job, "issues": _issues(job["error"])} for job in jobs],
    )
