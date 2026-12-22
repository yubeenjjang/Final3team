# W27 공식 문서 승인·검색 연결 계약 초안

> 2026-12-01 기준. 기획서 FR-K01~K05, WBS W27, DB 001·009·029 스키마를 기준으로 한다. 승인 API는 `main`에 병합됐다. 공개 축제→승인 문서 답변 연결은 `dayoung`에 있으며 `main` 병합 전이다. 실제 서비스의 A06 챗봇까지 연결 완료로 해석하지 않는다.

## 1. 현재 확인된 것

| 단계 | 현재 상태 | 근거 |
|---|---|---|
| 문서 준비 | 사람이 확인한 제목·공식 URL·축제 ID·효력기간과 본문 항목을 입력받아 청크로 나누고 `pending` 적재 가능 | `backend/agents/rag/ingest_pending.py` |
| 검색 | `approved`·축제 ID·효력기간·임베딩 모델/버전이 맞는 청크만 조회 | `backend/agents/rag/search.py` |
| 승인 상태 필터 | 별도 `rag_scratch`에서 `pending → approved → rejected`의 비노출→노출→비노출 재현 | `backend/agents/rag/check_pgvector_sample.py`, RAG 샘플 기록 |
| 답변 | 짧게 바꿔 쓴 공식 안내 샘플 11문항의 답변/보류 검증 | `backend/agents/rag/evaluate_answers.py` |
| 관리자 승인 | A83~A85 목록·상세·승인/반려 API가 `main`에 병합됐다. 운영자 권한·checksum 검사·이력·개정본 효력 종료를 일회용 DB에서 확인했다. | `backend/api/routers/admin/rag_documents.py`, DB 029, 12/1 W27 시험 증빙 |

## 2. 실제 연결 시 지킬 계약

1. **수집 후보:** 공개 축제 ID, 공식 원문 URL, 발행 기관, 제목, 확인된 게시 시각, 효력 시작·끝, 수집 시각, 본문 항목, checksum을 묶어 `pending`으로 저장한다. 게시 시각을 알 수 없으면 추정하지 않는다. 날짜만 있는 종료일은 다음 날 0시 KST를 배타적 상한으로 저장한다. URL이나 모델 출력만으로 공식성을 승인하지 않는다.
2. **사람 검토:** 원문이 해당 축제의 안내인지, 출처가 공식인지, 내용·효력기간·기존 승인본과 충돌하지 않는지 확인한다. 승인/거절 요청자는 서버가 검증한 JWT와 `profiles.role`로 판정한다. 요청 문장 속 “관리자” 표현은 권한이 아니다.
3. **승인 기록:** A85 `POST /api/v1/admin/rag-documents/{document_id}/review`에 `decision`(`approve`/`reject`)과 검토한 `checksum`을 보낸다. 반려에는 `reason`이 필수다. 서버가 로그인한 운영자 ID·시각을 `approved_by`·`approved_at`으로 기록하고 `rag_document_events`에 이력을 남긴다. 이미 처리·checksum 불일치·빈 조각은 409로 거절한다. 승인 시 3절의 대체 조건에 맞는 기존 승인본의 `effective_to`를 새 문서 `effective_from`으로 닫고 `supersede` 이력을 남긴다. 새 문서의 `effective_from`이 없으면 승인 시각을 쓴다.
4. **검색:** 선택한 공개 축제 ID, 기준 시각, `text-embedding-3-small`·1024차원·임베딩 버전을 전달한다. 검색 결과에는 문서 ID·출처 URL·발행 기관·게시/효력 시각·청크 ID·본문을 함께 보존한다. `pending`·`rejected`·만료·다른 축제 문서는 답변 근거로 전달하지 않는다.
5. **답변:** 검색 결과가 없거나 출처가 충돌하면 확인 불가로 끝낸다. 정적 공식 안내로 현재 혼잡·날씨·경로를 답하지 않는다. 답변에 채택한 문서 URL과 확인 시각을 표시하고, 선택 축제와 질문 속 축제명이 다르면 재선택을 요청한다.
6. A83 목록과 A84 상세는 DB 033의 `doc_key`, `recheck_at`과 계산값 `recheck_overdue`를 반환한다. `recheck_at`이 있고 DB 현재 시각이 기한에 도달하면 `recheck_overdue`는 `true`다. A84는 `basis_sources`도 반환한다. 근거 항목의 `title`, `publisher`, `url`, `checked_at`, `recheck_at`은 선택 필드이며 저장된 값을 표시한다. 재확인 기한과 경과 여부는 관리자 화면 표시용이다. 검색은 4번의 승인·효력 조건을 따른다.

## 3. API·DB 담당자와 확정할 항목

| 결정 | 제안 | 확정 전 구현 경계 |
|---|---|---|
| 관리자 API 경로·권한 | `ohyun 4f81832`: A83 목록, A84 상세, A85 승인/반려. JWT 문구가 아니라 DB `profiles.role`의 `operator`·`admin`으로 판정 | 공개 챗봇/수집기가 승인 상태를 직접 바꾸지 않음 |
| 승인 쓰기 권한 | 승인 API 뒤 `noldaga_service`가 기록하고 DB 029의 이력은 추가만 허용. `noldaga_app`에는 문서·이력 권한을 주지 않음 | 서비스 DB 적용·병합 뒤 권한 시험 재확인 |
| 개정본 대체 | 같은 `festival_id`(`NULL`끼리 포함)의 다른 승인본 중 효력 종료가 비어 있거나 대체 시각보다 늦은 문서가 대상이다. 새 문서에 `doc_key`가 있으면 같은 키의 승인본과, 키가 비어 있고 `source_url`이 같은 승인본을 닫는다. 새 문서의 키가 비어 있으면 `source_url`이 같은 승인본을 닫는다. | 한 트랜잭션에서 새 문서에 키가 있으면 `noldaga.rag.key:` 문서 키 잠금부터 잡고, 이어 기존 `noldaga.rag:` URL 잠금을 잡는다. 새 문서에 키가 비어 있으면 URL 잠금만 잡는다. 미래에 개정본이 시작하면 효력 경계 전까지 기존본을 검색할 수 있다. |
| 운영 검색 호출 위치 | W27 검색 함수를 백엔드 서비스에서 호출하고, W59 챗봇 연결 시 Supervisor→Festival 입력 계약에 맞춤 | 현재 샘플 평가기를 운영 API로 노출하지 않음 |
| 수집 방식 | 공식 사이트별 허용 범위·원문 구조 확인 후 수동 검토 또는 제한된 수집 어댑터 선택 | 임의 URL을 자동 크롤링·승인하지 않음 |

## 4. 수용 시험

- 승인 전 문서가 검색되지 않고, 관리자가 승인한 문서만 선택 축제의 유효기간 안에서 검색된다.
- 거절·만료·다른 축제·다른 임베딩 버전 문서는 제외된다.
- 관리자 권한이 없는 승인 요청은 실패하고 문서 상태·`approved_by`·`approved_at`이 바뀌지 않는다.
- 같은 문서 키의 개정본은 URL이 바뀌어도 승인 시 기존본을 대체한다. 키가 없는 기존본은 URL이 같은 개정본이 승인될 때 닫힌다. 새 문서는 `pending` 동안 검색되지 않으며, 승인 후에는 효력 경계 직전까지 기존본이 검색되고 경계부터 개정본이 검색된다. 출처·날짜가 실제로 충돌하는 다른 공식 문서들은 답변 단계에서 보류한다.
- A83·A84에 문서 키, 재확인 기한과 경과 여부가 표시되며, A84에는 저장된 근거 목록도 표시된다. 재확인 기한이 지난 승인본은 유효기간 내에 계속 검색된다.
- 근거가 없는 질문, 당일 혼잡·날씨 질문은 정적 RAG 답변으로 확정하지 않는다.

현재 별도 시험 DB의 10/10과 11문항 답변 시험은 **검색 필터와 샘플 판단의 부분 검증**이다. 위 관리자 권한·개정본·운영 API 수용 시험 결과로 대체하지 않는다.

**12/1 연속 시험:** A85 API 승인 전후를 같은 일회용 PostgreSQL에서 `dayoung` 검색·답변 연결 함수로 확인했다. 승인 전 답변 보류, 승인 후 문서 ID·출처 URL 인용, 개정본 효력 경계, 반려·권한·checksum 오류를 검사했다. `document_id`·`chunk_id`는 UUID에서 문자열로 정규화해 답변 인용과 연결한다. 임베딩 벡터와 답변 생성기는 고정 시험 값이다. 실제 공식 문서 적재·실제 모델 답변·A06 화면 연속 실행은 아직 별개다.

## 5. 공개 축제에서 승인 문서 답변까지 읽기 전용 연결

`backend/agents/rag/service_question.py`는 `public.festivals.published_at`을 먼저 확인한다. 비공개 축제면 임베딩·답변 모델을 호출하지 않고 보류한다. 공개 축제면 DB의 `title`과 선택 ID를 `answer_festival_question`에 전달한다. 이후 2절의 승인·효력기간·모델 버전 필터와 출처 검증을 그대로 거친다. 서비스 DB 접속은 읽기 전용 트랜잭션으로 수행한다.

`backend/`에서 DB 환경변수(`DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER_USERNAME`, `DB_USER_PASSWORD`, `DB_SERVICE_USERNAME`, `DB_SERVICE_PASSWORD`)가 설정된 상태라면 다음 명령으로 한 축제를 확인할 수 있다. OpenAI 키는 설정돼 있지 않으면 숨김 입력으로 받는다. `--embedding-version`에는 적재 때 기록한 실제 버전을 넣는다.

```bash
python -m agents.rag.service_question --festival-id '<공개 축제 ID>' --question '공식 안내에 따른 운영 시간은?' --embedding-version '<적재 버전>'
```

이 경로는 운영 DB에 공식 문서가 `pending` 적재되고 A85로 승인된 뒤 검색·답변을 읽기 전용으로 확인하는 수단이다. **현재 단위 시험은 공개/비공개 분기와 함수 연결만 확인했다.** 같은 DB에서 `pending → 승인 → 답변 → 개정본 대체`를 끝까지 확인한 결과와 A06 워커 연결은 별도로 남긴다.

일회용 PostgreSQL에 마이그레이션과 `TEST_DB_URL`·`TEST_DB_APP_URL`을 설정하면 `python -m pytest tests/api/test_rag_documents_postgres.py -q`에서 A85 승인 전 답변 보류, 승인 후 원본 인용, 개정본 효력 시작 후 새 문서 인용을 같은 DB로 검사한다. 답변 생성기는 시험용 고정 응답이고 임베딩 벡터도 시험용이므로 **실제 모델 품질 시험으로 세지 않는다**. 12/1 Mac 실행 결과는 아래에 기록했다.

### 12/1 맥북 일회용 DB 재현 명령

아래는 저장소 루트에서 실행한다. `rag_sample_only`는 이 시험 컨테이너에만 쓰는 비밀번호다. 운영 DB와 OpenAI 키는 사용하지 않는다. `docker run --rm`이므로 `docker stop` 뒤 시험 DB가 제거된다.

```bash
git pull origin dayoung
w27_work=$(mktemp -d)
python3.14 -m venv "$w27_work/venv"
"$w27_work/venv/bin/python" -m pip install -r backend/requirements-dev.txt -r backend/agents/requirements.txt -r backend/api/requirements.txt
w27_container="noldaga-w27-$(date +%s)"
docker run --name "$w27_container" --rm -e POSTGRES_DB=noldaga_test -e POSTGRES_PASSWORD=rag_sample_only -p 127.0.0.1:55433:5432 -d pgvector/pgvector:pg17
for w27_try in {1..20}; do docker exec "$w27_container" pg_isready -U postgres -d noldaga_test && break; sleep 1; done
cd backend
export DB_MIGRATION_DSN='postgresql://postgres:rag_sample_only@127.0.0.1:55433/noldaga_test'
"$w27_work/venv/bin/python" -m shared.db.migrate
docker exec "$w27_container" psql -U postgres -d noldaga_test -c "ALTER ROLE noldaga_app PASSWORD 'rag_sample_only'"
export TEST_DB_URL='postgresql+psycopg://postgres:rag_sample_only@127.0.0.1:55433/noldaga_test'
export TEST_DB_APP_URL='postgresql+psycopg://noldaga_app:rag_sample_only@127.0.0.1:55433/noldaga_test'
git rev-parse --short HEAD
"$w27_work/venv/bin/python" --version
"$w27_work/venv/bin/python" -m pytest tests/api/test_rag_documents_postgres.py -q -rs
docker stop "$w27_container"
unset DB_MIGRATION_DSN TEST_DB_URL TEST_DB_APP_URL
```

마이그레이션은 001부터 현재 마지막 번호까지 적용돼야 한다. 시험 출력이 `skipped`라면 `TEST_DB_URL` 또는 `TEST_DB_APP_URL`이 빠진 것이므로 통과로 기록하지 않는다. 결과를 기록할 때 실행 커밋, Python 버전, 적용된 마이그레이션 번호, pytest 통과/실패, 승인 전·후·개정본 인용 결과를 함께 남긴다. 이 명령은 실제 PostgreSQL·승인 API·벡터 검색을 연결하지만 임베딩과 답변 생성은 고정 시험 값이다. A06 챗봇 화면 연결은 W59 일정에서 별도로 검증한다.

**12/1 실행 결과:** 다영님 맥북의 `dayoung 30cb252`, Python 3.14.7, 일회용 `pgvector/pgvector:pg17`에서 마이그레이션 001~030 적용 후 위 시험이 **1 passed, 17 warnings in 0.70s**였다. 경고는 LangSmith의 Python 3.14 사용 중단 예정 API 경고다. [경로를 가린 실행 증빙](../../Step%203/evidence/rag/W27_mac_postgres_2026-12-01.txt)을 남겼다. 같은 DB에서 승인 API와 검색·답변 경계를 확인했으나 임베딩·답변 생성은 고정값이고 A06 챗봇은 시험하지 않았다. 일회용 컨테이너는 사용자 확인 후 종료됐다.

**실제 공식 원문 준비:** 12/8 대표 후보인 서울한국춤페스티벌의 [서울시 펀서울 원문 후보](../../Step%203/evidence/rag/W27_공식_원문_후보_2026-12-01.md)를 12/1 확인했다. 축제 ID·원문 URL·기간·안내 항목을 연결했고, 게시 시각·운영 주체 확인과 관리자 승인 전에는 `pending` 후보로만 취급한다. 이는 위 고정값 DB 시험과 다른 단계다.

**12/2 DB-20 보완:** `service_question.py`의 수동 점검 명령도 공통 `create_service_engine()`을 사용하도록 바꿨다. 조회 전 트랜잭션을 읽기 전용으로 설정하고 종료 시 rollback·연결 반납·엔진 정리를 수행한다. `backend/tests/db/test_worker_db_role.py`와 `backend/tests/agents/test_rag_service_question.py` 집중 시험은 Windows Python 3.12.15에서 **18 passed**였다. 이 결과는 실제 서비스 DB의 공식 문서 적재·모델 답변 시험이 아니다.
