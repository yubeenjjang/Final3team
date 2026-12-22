import os
from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text

from api.recommend.nol_types import PROMPT_VERSION, RULE_ID
from api.recommend.nol_types.store import save_decisions
from api.routers.festivals.recommendations import fetch_recommended, recommended_festivals
from shared.db.session import user_db_session

pytestmark = pytest.mark.db

_TODAY = date(2040, 12, 21)


@pytest.fixture
def recommended_database(use_user_db):
    use_user_db(os.environ["TEST_DB_APP_URL"])
    engine = create_engine(os.environ["TEST_DB_URL"], hide_parameters=True)
    prefix = f"fst_{uuid4().hex[:12]}"
    now = datetime.now(timezone.utc)
    festivals = [
        {"id": prefix + suffix, "region": region, "start": _TODAY + timedelta(days=start),
         "end": _TODAY + timedelta(days=end), "status": "ongoing" if start <= 0 else "upcoming"}
        for suffix, region, start, end in [
            ("A", "SEOUL", -1, 2), ("B", "SEOUL", 1, 2), ("C", "BUSAN", 2, 4),
            ("D", "SEOUL", 5, 6), ("E", "SEOUL", 1, 2),
        ]
    ]
    tag_data = [
        ("A", "pet", 201.5, "recommended", ["반려견 최상위"]),
        ("A", "solo", 1.2, "recommended", ["혼자 하위"]),
        ("B", "solo", 23.2, "recommended", ["혼자 최상위"]),
        ("C", "pet", 100.4, "recommended", ["반려견 하위"]),
        ("C", "solo", 12.2, "recommended", ["혼자 중하위"]),
        ("D", "pet", 150.2, "recommended", ["공통", "반려견 이유", "네 번째"]),
        ("D", "solo", 14.2, "recommended", ["공통", "혼자 이유"]),
        ("E", "pet", 75.5, "recommended", ["이전 추천"]),
        ("E", "pet", 0.0, "excluded", []),
    ]
    tags = [{
        "festival_id": prefix + suffix, "tag": tag, "decision": decision, "status": "candidate",
        "score": min(100, round(raw_score)), "rule_id": RULE_ID, "prompt_version": PROMPT_VERSION,
        "answers": {"raw_score": raw_score, "reasons": reasons},
        "source_checksum": decision, "verified_by": "rule", "decided_at": now,
        "evidence_field": "title" if tag == "pet" and decision == "recommended" else None,
        "evidence_quote": "시험" if tag == "pet" and decision == "recommended" else None,
    } for suffix, tag, raw_score, decision, reasons in tag_data]
    try:
        with engine.begin() as db:
            db.execute(text("""
                INSERT INTO public.festivals (
                    festival_id, title, region_code, category, source_class_level2, review_status,
                    event_status, start_date, end_date, published_at, last_synced_at
                ) VALUES (
                    :id, :id, :region, 'festival', 'EV01', 'approved',
                    :status, :start, :end, now(), now()
                )
            """), festivals)
            first = save_decisions(db, tags)
            latest = [row for row in tags if row["answers"]["reasons"] != ["이전 추천"]]
            second = save_decisions(db, latest)
            assert (first.inserted, first.skipped) == (len(tags), 0)
            assert (second.inserted, second.skipped) == (0, len(latest))
        yield prefix
    finally:
        try:
            with engine.begin() as db:
                key = {"ids": [festival["id"] for festival in festivals]}
                db.execute(text("DELETE FROM public.festival_tags WHERE festival_id = ANY(:ids)"), key)
                db.execute(text("DELETE FROM public.festivals WHERE festival_id = ANY(:ids)"), key)
        finally:
            engine.dispose()


@pytest.mark.asyncio
async def test_recommended_sorts_rules_and_filters_through_app_session(recommended_database):
    prefix = recommended_database

    async with user_db_session() as db:
        role, rls = (await db.execute(text(
            "SELECT current_user, row_security_active('public.festival_tags')"
        ))).one()
        assert (role, rls) == ("noldaga_app", True)

        pet, total = await fetch_recommended(db, ["pet"], "ALL", None, None, _TODAY, 0, 10)
        assert total == 3
        assert [item.festival_id for item in pet] == [prefix + suffix for suffix in "ADC"]
        assert [item.score for item in pet] == [100, 100, 100]

        both, total = await fetch_recommended(db, ["pet", "solo"], "ALL", None, None, _TODAY, 0, 10)
        assert total == 4
        assert [item.festival_id for item in both] == [prefix + suffix for suffix in "ABDC"]
        assert both[2].score == 14 and both[2].applied_tags == ["pet", "solo"]
        assert both[2].recommendation_reason == ["공통", "혼자 이유", "반려견 이유"]

        filtered, total = await fetch_recommended(
            db, ["pet", "solo"], "SEOUL", _TODAY, _TODAY + timedelta(days=2), _TODAY, 0, 10,
        )
        assert total == 2
        assert [item.festival_id for item in filtered] == [prefix + suffix for suffix in "BA"]

        start_only, total = await fetch_recommended(
            db, ["pet", "solo"], "SEOUL", _TODAY + timedelta(days=3), None, _TODAY, 0, 10,
        )
        assert total == 1
        assert [item.festival_id for item in start_only] == [prefix + "D"]


@pytest.mark.asyncio
@pytest.mark.parametrize("change", [
    "published_at = NULL",
    "review_status = 'hidden'",
    "source_class_level2 = NULL",
])
async def test_app_only_reads_tags_for_public_festivals(recommended_database, change):
    festival_id = recommended_database + "A"
    query = text("SELECT tag FROM public.festival_tags WHERE festival_id = :id")
    async with user_db_session() as db:
        assert (await db.execute(query, {"id": festival_id})).scalars().all()

    engine = create_engine(os.environ["TEST_DB_URL"], hide_parameters=True)
    try:
        with engine.begin() as db:
            db.execute(text(f"UPDATE public.festivals SET {change} WHERE festival_id = :id"), {"id": festival_id})
        async with user_db_session() as db:
            assert (await db.execute(query, {"id": festival_id})).scalars().all() == []
    finally:
        engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize(("region", "total", "fallback"), [
    ("ALL", 3, None),
    ("JEJU", 0, "all_festivals"),
])
async def test_recommended_empty_page_keeps_total_and_only_falls_back_without_candidates(
    recommended_database, region, total, fallback,
):
    async with user_db_session() as db:
        result = await recommended_festivals(
            auth=(None, db), scenarios="pet", region=region,
            date_from=_TODAY, date_to=_TODAY + timedelta(days=6), page=4, page_size=1,
        )
        assert (result.items, result.total, result.fallback) == ([], total, fallback)
