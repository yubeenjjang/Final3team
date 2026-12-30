# Backend

FastAPI 서버와 AI Agent 작업을 만드는 폴더입니다.

| 폴더 | 역할 |
| --- | --- |
| `api/` | HTTP 요청을 받고 인증·기능 처리·응답을 담당 |
| `api/routers/` | 축제·경로·계정·커뮤니티·AI·관리자 기능의 API 주소 |
| `api/schemas/` | 기능별 요청·응답 데이터 형식 |
| `api/services/` | 기능별 처리 규칙 |
| `api/repositories/` | 기능별 DB 조회·저장 코드 |
| `api/providers/` | TMAP·카카오·TourAPI 등 외부 데이터 연결 |
| `api/ingestion/` | 축제 원본 수집·정규화·적재 |
| `api/realtime/` | 사용자 채팅 WebSocket과 Agent 진행 이벤트 중계 |
| `api/healing/` | 내부 경로 처리 지연 계측·복구 조치 실행·재검증 |
| `api/jobs/` | PostgreSQL 챗봇 큐와 별도 워커, 복구 워커, 보존 정책 및 Scheduler |
| `agents/` | Supervisor·Festival·Route·Diagnosis·Recovery 역할과 도구 실행 |
| `agents/roles/` | Supervisor·Festival·Route·Diagnosis·Recovery Agent |
| `agents/tools/` | Agent가 사용하는 기능 호출 도구 |
| `agents/rag/` | 공식 안내문 검색과 출처 확인 |
| `agents/healing/` | Agent의 호출 재시도·폴백과 worker 상태 점검 |
| `shared/` | API·Agent가 함께 사용하는 코드 |
| `shared/contracts/` | 작업 ID·상태·복구 조치 등 공통 데이터 형식 |
| `shared/db/` | DB 연결, 작업 상태 저장, 모델과 마이그레이션 실행기 |
| `tests/` | API·Agent·실시간·복구·통합·부하 시험 |

`api/requirements.txt`와 `agents/requirements.txt`는 각각 실행에 필요한 Python 패키지를 기록합니다. `requirements-dev.txt`에는 시험에 필요한 pytest를 둡니다.
전체 서비스와 환경 설정은 [로컬 실행 가이드](../Docs/RUN-LOCAL.md)를 따릅니다. API가 `ASSISTANT_PROVIDER=db`로 설정된 배포에서는 [Assistant worker](api/jobs/assistant_worker.py)가 [PostgreSQL 큐](api/jobs/assistant_queue.py)를 소비합니다. [Scheduler](api/jobs/scheduler.py)는 별도 프로세스로 실행됩니다. Redis는 실시간 이벤트 중계 등에 사용합니다. Celery 파일은 초기 뼈대입니다.

[MCP](agents/mcp_tools/README.md)는 축제 상세·날씨·혼잡 조회에 선택 적용할 수 있으며 기본 Festival 실행기는 HTTP를 사용합니다. RAG는 검색·출처 표시 경로가 구현돼 있고 기본 Compose의 `ASSISTANT_RAG_ENABLED`는 `false`입니다. 배포별 검증은 [Step 5 결과](../Docs/Step%205/놀다가_통합_테스트_결과서.md)를 참고하세요.

## 공통 시험

저장소 루트에서 `uv run --python 3.14 --with-requirements backend/api/requirements-realtime.txt --with-requirements backend/requirements-dev.txt python -m pytest backend/tests -q`로 실행합니다. `db`가 표시된 시험은 일회용 PostgreSQL의 `TEST_DB_URL`을 설정한 경우에 실행하며, 비어 있으면 자동으로 건너뜁니다.

DB 시험을 실행할 때는 서비스 계정(`noldaga_service`)용 `TEST_DB_URL`과 함께 앱 계정(`noldaga_app`)용 `TEST_DB_APP_URL`을 반드시 설정해야 합니다(`noldaga_service`는 `noldaga_app`으로 `SET ROLE`할 수 없으므로 `TEST_DB_APP_URL`이 비어 있으면 안내 후 중단합니다). 스키마 적용·테이블 초기화·DB 복제가 필요한 통합·수집 시험에는 관리자/소유자 계정용 `TEST_DB_MIGRATION_URL`도 함께 설정합니다.

## 로컬 DB 설정

프로젝트 루트의 `.env.example`을 `.env`로 복사한 뒤 DB 접속값을 채웁니다. `.env`는 Git에 올리지 않습니다. `load_db_settings()`는 로컬 `.env`를 읽지만, 운영체제에 이미 설정된 환경변수를 우선합니다. 모의 API만 실행할 때는 DB 설정이 필요하지 않습니다.

`get_db()`는 비회원 요청용입니다. 로그인 요청은 JWT 검증 후 `user_db_session(검증된_user_id)`을 사용합니다. 내부 작업과 워커는 `service_db_session()` 또는 `get_service_db()`를 사용합니다. 이 세션 함수는 실제 DB 연결 시점에 환경변수를 읽습니다.

DB 없이 `python -m unittest backend.tests.db.test_session`으로 세션 흐름을 확인할 수 있습니다. 실제 PostgreSQL에서 A→비회원→B의 연결 재사용 시험은 테스트 DB 설정 후 `DB_LIVE_TEST=1`을 지정해 같은 명령을 실행합니다.

## DB 스키마 적용

`DB_MIGRATION_DSN`에 스키마·역할 생성 권한이 있는 **관리자 계정**의 PostgreSQL 접속 문자열을 설정한 뒤, 프로젝트 루트에서 `python -m backend.shared.db.migrate`를 실행합니다. 실행기는 `Docs/Step 2/db/`의 적용 SQL을 번호순으로 읽고 `migration_meta.schema_migrations`에 파일 해시와 적용 시각을 기록합니다. 이미 적용한 파일은 건너뛰며 적용된 파일 내용이 달라지면 중단합니다. 사전 검사·되돌리기·시험 SQL은 [마이그레이션 실행기](shared/db/migrate.py)의 적용 대상에서 제외됩니다. 실제 비밀번호와 관리자 접속 문자열은 Git에 올리지 않습니다.

## WebSocket 서버 실행

저장소 루트에서 실행합니다. WebSocket 프로토콜 라이브러리는 실제 실행용 요구사항에 포함되어 있습니다.

```bash
uv run --python 3.14 --with-requirements backend/api/requirements-realtime.txt \
  uvicorn --app-dir backend api.main:app --host 127.0.0.1 --port 8000 --env-file .env
```

## 통합 시험 DB 복제

1. 로컬 PostgreSQL 17과 pgvector에 시험 전용 빈 DB를 준비하고 위의 실행기로 현재 체크아웃의 마이그레이션을 적용합니다.
2. 공통 시험 절에 따라 세 DB URL을 설정합니다. 모두 같은 클러스터의 같은 시험 DB를 가리켜야 합니다. 복제 전에 원본 DB의 다른 연결을 닫습니다.
3. 복제 계정에는 원본 DB 소유권과 `CREATEDB`, `postgres` 유지관리 DB 접속 권한 및 `noldaga_app` 역할 전환 권한이 필요합니다. 원본 DB 이름으로 `postgres`, `template0`, `template1`을 사용하지 않습니다.
4. 저장소 루트에서 `python -m pytest backend/tests/integration -m db -q -rs`를 실행합니다.

시험은 임시 복제본에서 API·워커·정기 작업을 검증하고 종료 후 복제본을 정리합니다. 공급원 응답과 챗봇 답변은 모의 데이터를 사용합니다.
