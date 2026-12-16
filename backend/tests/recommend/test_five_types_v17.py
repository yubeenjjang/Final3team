import os
from contextlib import contextmanager
from datetime import datetime, timedelta
from hashlib import sha256

import httpx2
import psycopg
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.orm import Session

from api.ingestion.festivals.normalize import KST
from api.jobs import scheduler
from api.recommend.five_types import cli, prompt_v17
from api.recommend.five_types.judgment_v17 import RESPONSE_SCHEMA, verify_judgment
from api.recommend.five_types.llm import FakeLLM, LLMError, OpenAIChatLLMClient
from api.recommend.five_types.sources import SourceTextItem, build_source_bundle
from api.routers.festivals.recommendations import recommended_festivals
from shared.db.migrate import SQL_DIR

_TITLE = "합주 체험 행사"
_SUMMARY = "방문객이 함께 악기 합주를 합니다."
_LABELS = ("가족", "친구", "연인", "반려견", "혼자")


def _response():
    data = {
        "판단": {label: {"단계": "일부", "인용": "", "이유": "다른 프로그램이 곁가지입니다."}
               for label in _LABELS},
        "추천": [{
            "유형": "친구", "프로그램": "악기 합주", "활동인용": "함께\t악기 합주",
            "중심인용": _TITLE, "이유": "공동 체험이 중심입니다(F5).",
        }],
        "보류": [{"유형": "가족", "이유": "어린이 참여 제한 여부를 확인하기 어렵습니다."}],
    }
    data["판단"]["친구"] = {"단계": "충분", "인용": "악기 합주", "이유": "합주를 함께 합니다."}
    data["판단"]["가족"]["단계"] = "충분"
    data["판단"]["반려견"]["단계"] = "알 수 없음"
    data["판단"]["연인"]["단계"] = "거의 없음"
    return data


@pytest.fixture
def bundle():
    return build_source_bundle(
        "fst_v17unit", _TITLE, [SourceTextItem("tourapi", "overview", _SUMMARY, "source-hash")],
    )


def test_v17_prompt_envelope_matches_local_trial(bundle):
    # 12/14 시험 프롬프트 첫 파일의 공식 원문 구간 전후 UTF-8 SHA-256.
    prompt = prompt_v17.build_prompt(bundle)
    head, rest = prompt.split("[축제 원문]\n", 1)
    source, task = rest.split("[할 일]\n", 1)
    assert sha256((head + "[축제 원문]\n").encode()).hexdigest() == (
        "aad7c6c920aa45799afadae08e38f27d7ed679e76f65c7c8301ea0fe13583ca8"
    )
    assert sha256(("[할 일]\n" + task).encode()).hexdigest() == (
        "799ac22e7fe9f23ee6c10881b16eb80c050c33e962234c39baedf6df132e8e04"
    )
    assert source == f"축제명: {_TITLE}\n\n[tourapi/overview]\n{_SUMMARY}\n\n"


@pytest.mark.parametrize("field", ["활동인용", "중심인용", "인용"])
def test_v17_rejects_forged_quote_only_for_affected_type(bundle, field):
    raw = _response()
    row = raw["판단"]["친구"] if field == "인용" else raw["추천"][0]
    row[field] = "원문에 없는 참가자 전용 연주회"
    decisions = verify_judgment(raw, bundle)
    excluded = decisions["friends_activity"]
    assert excluded.decision == "excluded" and excluded.evidence_quote is None
    assert excluded.answers_json["제외"] == {"사유": "QUOTE_NOT_IN_SOURCE", "항목": [field]}
    assert row[field] not in str(excluded.answers_json)
    assert decisions["family_relaxed"].decision == "pending"


def test_v17_trims_representative_evidence_to_300_characters():
    long_quote = "가" * 325
    bundle = build_source_bundle(
        "fst_v17long", _TITLE, [SourceTextItem("tourapi", "program", _SUMMARY + long_quote, "hash")],
    )
    raw = _response()
    raw["추천"][0]["활동인용"] = long_quote
    decision = verify_judgment(raw, bundle)["friends_activity"]
    assert decision.evidence_quote == long_quote[:300]
    assert decision.answers_json["추천"]["활동인용"] == long_quote


@pytest.mark.parametrize("invalid", ["missing_type", "bad_level", "duplicate"])
def test_v17_rejects_invalid_response_contract(bundle, invalid):
    raw = _response()
    if invalid == "missing_type":
        del raw["판단"]["혼자"]
    elif invalid == "bad_level":
        raw["판단"]["혼자"]["단계"] = "적당함"
    else:
        raw["보류"].append({"유형": "친구", "이유": "추천과 중복"})
    with pytest.raises(LLMError):
        verify_judgment(raw, bundle)


def test_v17_client_rejects_malformed_json(bundle):
    def respond(request):
        payload = request.read().decode()
        assert '"role":"system"' not in payload
        assert "five_types_judgment" in payload
        return httpx2.Response(200, json={"choices": [{"message": {"content": "{bad json"}}]})

    with httpx2.Client(transport=httpx2.MockTransport(respond)) as http:
        llm = OpenAIChatLLMClient(api_key="fixture", http_client=http, response_schema=RESPONSE_SCHEMA)
        with pytest.raises(LLMError, match="JSON 응답 파싱 실패"):
            llm.judge(system_prompt="", user_prompt=prompt_v17.build_prompt(bundle))


@pytest.fixture
def pg_engine():
    url = make_url(os.environ.get("TEST_DB_MIGRATION_URL") or os.environ["TEST_DB_URL"])
    engine = create_engine(url, hide_parameters=True)
    try:
        yield engine
    finally:
        engine.dispose()


def _seed(connection, suffix, *, start, end, class_code="EV01", status="upcoming", summary=_SUMMARY):
    festival_id = f"fst_V17{suffix}"
    connection.execute(text("""
        INSERT INTO public.festivals (festival_id, title, region_code, category, source_class_level2,
                                      review_status, published_at, start_date, end_date, event_status, summary)
        VALUES (:id, :title, 'SEOUL', :category, :class_code, 'approved', now(), :start, :end, :status, :summary)
    """), {
        "id": festival_id, "title": _TITLE,
        "category": {"EV01": "festival", "EV02": "performance", "EV03": "event"}[class_code],
        "class_code": class_code, "start": start, "end": end, "status": status, "summary": summary,
    })
    return festival_id


def _legacy_tag(connection, festival_id, *, tag="friends_activity", quote="옛 근거"):
    connection.execute(text("""
        INSERT INTO public.festival_tags (
            festival_id, tag, status, decision, score, coverage, rule_id,
            evidence_field, evidence_quote, source_checksum, verified_by, model, prompt_version, decided_at
        ) VALUES (
            :id, :tag, 'candidate', 'recommended', 99, 100, 'v1.2',
            'overview', :quote, 'old', 'llm', 'fixture', 'five-types-v1.2', now() + interval '1 day'
        )
    """), {"id": festival_id, "tag": tag, "quote": quote})


def _delete_fixtures(connection, ids):
    connection.execute(text("DELETE FROM public.festival_tags WHERE festival_id = ANY(:ids)"), {"ids": ids})
    connection.execute(text("DELETE FROM public.festivals WHERE festival_id = ANY(:ids)"), {"ids": ids})


@pytest.mark.db
def test_migration_037_down_refuses_null_scores_and_coverage(pg_engine):
    dsn = pg_engine.url.set(drivername="postgresql").render_as_string(hide_password=False)
    up = (SQL_DIR / "037_five_types_v17.sql").read_text()
    down = (SQL_DIR / "037_five_types_v17_down.sql").read_text()
    with psycopg.connect(dsn, autocommit=True) as db, db.transaction(force_rollback=True):
        db.execute("INSERT INTO public.festivals (festival_id, title, region_code) VALUES ('fst_V17MIG001', '시험', 'SEOUL')")
        db.execute("""
            INSERT INTO public.festival_tags (festival_id, tag, rule_id, decision, source_checksum)
            VALUES ('fst_V17MIG001', 'solo', 'v1.7', 'excluded', 'migration-test')
        """)
        with pytest.raises(psycopg.errors.RaiseException, match="score 또는 coverage가 NULL"), db.transaction():
            db.execute(down, prepare=False)
        db.execute("UPDATE public.festival_tags SET score = 0, coverage = 0 WHERE festival_id = 'fst_V17MIG001'")
        db.execute(down, prepare=False)
        with pytest.raises(psycopg.errors.NotNullViolation), db.transaction():
            db.execute("UPDATE public.festival_tags SET score = NULL WHERE festival_id = 'fst_V17MIG001'")
        db.execute(up, prepare=False)
        db.execute("UPDATE public.festival_tags SET score = NULL, coverage = NULL WHERE festival_id = 'fst_V17MIG001'")


@pytest.mark.db
@pytest.mark.asyncio
async def test_v17_cli_stores_decisions_and_recommendation_uses_latest_under_rls(pg_engine, tmp_path):
    today = datetime.now(KST).date()
    with pg_engine.begin() as connection:
        ongoing = _seed(connection, "API001", start=today, end=today + timedelta(days=1))
        earlier = _seed(connection, "API002", start=today - timedelta(days=2), end=today)
        upcoming = _seed(connection, "API004", start=today + timedelta(days=1), end=today + timedelta(days=1))
        far = _seed(connection, "API003", start=today + timedelta(days=3), end=today + timedelta(days=4))
        excluded = _seed(connection, "API005", start=today, end=today)
        for festival_id in (ongoing, far):
            _legacy_tag(connection, festival_id)
        _legacy_tag(connection, ongoing, tag="family_relaxed")
        _legacy_tag(connection, ongoing, tag="couple_photo")
        _legacy_tag(connection, excluded)

    ids = [ongoing, earlier, upcoming, far, excluded]
    try:
        raw = _response()
        forged = _response()
        forged["추천"][0]["중심인용"] = "없는 중심 근거"
        for festival_id, answer in ((ongoing, raw), (earlier, raw), (upcoming, raw), (excluded, forged)):
            result = cli.run_cli(
                ["--festival-id", festival_id, "--out", str(tmp_path / "result.json")],
                llm_client=FakeLLM(answer), engine=pg_engine,
            )
            assert result["prompt_version"] == "five-types-v1.7"
            assert result["db"] == {"inserted": 5, "skipped": 0}

        with pg_engine.connect() as connection:
            rows = connection.execute(text("""
                SELECT tag, decision, score, coverage, evidence_quote, answers
                FROM public.festival_tags WHERE festival_id = :id AND prompt_version = 'five-types-v1.7'
            """), {"id": ongoing}).mappings()
            by_tag = {row["tag"]: row for row in rows}
            friend = by_tag["friends_activity"]
            assert friend["score"] is None and friend["coverage"] is None
            assert friend["evidence_quote"] == "함께 악기 합주"
            assert friend["answers"]["추천"]["이유"] == raw["추천"][0]["이유"]
            assert by_tag["family_relaxed"]["decision"] == "pending"
            assert by_tag["family_relaxed"]["answers"]["보류"] == raw["보류"][0]
            assert connection.scalar(text("""
                SELECT count(*) FROM public.festival_tags WHERE festival_id = :id AND score = 99
            """), {"id": ongoing}) == 3

        engine = create_async_engine(make_url(os.environ["TEST_DB_APP_URL"]), hide_parameters=True)
        try:
            async with engine.begin() as db:
                await db.execute(text("SET LOCAL ROLE noldaga_app"))
                page = await recommended_festivals((None, db), scenarios="friends_activity,family_relaxed,couple_photo")
                cards = {row["festival_id"]: row for row in page.model_dump()["items"]}
                assert [key for key in cards if key in ids] == [ongoing, earlier, upcoming, far]
                assert cards[ongoing]["score"] is None and cards[far]["score"] == 99
                assert cards[ongoing]["applied_tags"] == ["friends_activity"]
                assert cards[ongoing]["recommendation_reason"] == ["공식 안내에 '함께 악기 합주'이 있어요"]
                assert page.score_version == "five-types-v1.7"
                assert await db.scalar(text("""
                    SELECT count(*) FROM festival_tags
                    WHERE festival_id = :id AND decision IN ('pending', 'excluded')
                """), {"id": ongoing}) == 0
        finally:
            await engine.dispose()
    finally:
        with pg_engine.begin() as connection:
            _delete_fixtures(connection, ids)


@pytest.mark.parametrize("flag,key", [(None, "fixture"), ("false", "fixture"), ("true", ""), ("true", "  ")])
def test_daily_job_skips_when_disabled_or_key_missing(monkeypatch, flag, key):
    job = next(job for job in scheduler.JOBS if job.name == "classify_five_types")
    assert job.daily
    assert scheduler.JOBS.index(job) > next(i for i, j in enumerate(scheduler.JOBS) if j.name == "collect_festivals")
    monkeypatch.setattr(scheduler, "JOBS", (job,))
    if flag is None:
        monkeypatch.delenv("FIVE_TYPES_AUTO", raising=False)
    else:
        monkeypatch.setenv("FIVE_TYPES_AUTO", flag)
    monkeypatch.setenv("OPENAI_API_KEY", key)
    monkeypatch.setattr(scheduler, "_run_once", lambda *args: pytest.fail("판정 작업이 실행됨"))
    assert scheduler.run_due(datetime(2030, 1, 2, 6, tzinfo=KST)) == 0


@pytest.mark.db
def test_daily_job_caps_attempts_and_skips_completed_festivals(pg_engine, monkeypatch, capsys, tmp_path):
    now = datetime(2090, 1, 2, 6, tzinfo=KST)
    today = now.date()
    end = today + timedelta(days=5)
    job = next(job for job in scheduler.JOBS if job.name == "classify_five_types")
    monkeypatch.setattr(scheduler, "JOBS", (job,))
    monkeypatch.setenv("FIVE_TYPES_AUTO", "true")
    monkeypatch.setenv("OPENAI_API_KEY", "fixture")
    monkeypatch.setenv("FIVE_TYPES_DAILY_MAX_CALLS", "2")
    llm = FakeLLM(_response())
    monkeypatch.setattr(cli, "build_v17_client", lambda: llm)

    @contextmanager
    def service_session():
        with Session(pg_engine) as db, db.begin():
            db.execute(text("SET LOCAL ROLE noldaga_service"))
            yield db

    monkeypatch.setattr(scheduler, "service_db_session", service_session)
    with pg_engine.begin() as connection:
        done = _seed(connection, "JOB001", start=today + timedelta(days=3), end=end)
        chosen1 = _seed(connection, "JOB002", start=today + timedelta(days=2), end=end, class_code="EV02")
        chosen2 = _seed(connection, "JOB003", start=today + timedelta(days=1), end=end, class_code="EV03")
        later = _seed(connection, "JOB004", start=today - timedelta(days=1), end=end)
        expired = _seed(connection, "JOB005", start=today - timedelta(days=3), end=today - timedelta(days=1), status="ended")
        cancelled = _seed(connection, "JOB006", start=today + timedelta(days=4), end=end, status="cancelled")
        empty = _seed(connection, "JOB007", start=today + timedelta(days=4), end=end, summary=None)
        _legacy_tag(connection, later)
        existing = cli.classify_v17_batch(connection, [done], max_calls=1, llm=llm)
        assert existing["inserted"] == 5
    ids = [done, chosen1, chosen2, later, expired, cancelled, empty]
    llm.calls.clear()

    try:
        dry = cli.run_cli([
            "--public", "--live-only", "--unclassified-only", "--classes", "EV02,EV03",
            "--max-calls", "1", "--dry-run", "--out", str(tmp_path / "dry.json"),
        ], llm_client=llm, engine=pg_engine)
        assert dry["target_count"] == 2 and dry["calls"] == 1
        assert dry["runs"][0]["festivals"][0]["festival_id"] == chosen1
        llm.calls.clear()
        assert scheduler.run_due(now) == 0
        assert scheduler.run_due(now + timedelta(hours=1)) == 0
        assert len(llm.calls) == 2
        assert "calls=2 failures=0 inserted=10 skipped=0" in capsys.readouterr().out
        with pg_engine.begin() as connection:
            classified = connection.execute(text("""
                SELECT DISTINCT festival_id FROM public.festival_tags
                WHERE prompt_version = 'five-types-v1.7' AND festival_id = ANY(:ids)
            """), {"ids": ids}).scalars()
            assert set(classified) == {done, chosen1, chosen2}
            # 성공 회차 갱신이 실패한 상황을 재현한다. 이미 확보한 예산은 별도로 유지된다.
            connection.execute(text("DELETE FROM public.scheduled_job_runs WHERE job_name = 'classify_five_types'"))
        assert scheduler.run_due(now + timedelta(hours=2)) == 0
        assert len(llm.calls) == 2
        assert scheduler.run_due(now + timedelta(days=1)) == 0
        assert len(llm.calls) == 3
    finally:
        with pg_engine.begin() as connection:
            _delete_fixtures(connection, ids)
            connection.execute(text("""
                DELETE FROM public.scheduled_job_runs
                WHERE job_name IN ('classify_five_types', 'classify_five_types_budget')
            """))
