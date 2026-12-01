# 맞춤 추천 5유형 1차 구현 결과 보고 (2026-11-27)

- **작업 브랜치**: `ohyun-5type` (작업 폴더: `/home/koh15/work/Final3team-w5`, 기준 커밋 `cb3da74`)
- **기준 문서**: `5유형_점수표_v1.1_초안.md` (v1.1 확정본, 유빈님 확인 11/27), `0.1_5유형.md` ③ 구현 계획
- **제약 준수**: `git push` 미실행 · 외부 네트워크(OpenAI/TourAPI/서울 API) 미호출 · API 키 파일 미열람 · `LastPj` 읽기 전용

---

## 1. 단계별 commit 해시와 바꾼 파일 목록

| 단계 | 커밋 해시 | 커밋 메시지 | 변경 파일 |
|---|---|---|---|
| 1단계 (030 마이그레이션) | `58db45e` | `feat(db): 맞춤 추천 5유형 030 마이그레이션 추가` | `Docs/Step 2/db/030_five_types.sql` (신규)<br>`Docs/Step 2/db/030_five_types_down.sql` (신규)<br>`Docs/Step 2/db/tests_030_five_types.sql` (신규)<br>`Docs/Step 2/db/run_tests.sh` (수정)<br>`Docs/Step 2/db/results_2026-11-27.log` (신규) |
| 2단계 (원문 저장) | `4677438` | `feat(ingestion): TourAPI·서울 문화행사 원문 텍스트 저장 추가` | `backend/api/ingestion/festivals/normalize.py` (수정)<br>`backend/api/ingestion/festivals/store.py` (수정)<br>`backend/api/ingestion/seoul_culture/normalize.py` (수정)<br>`backend/api/ingestion/seoul_culture/store.py` (수정)<br>`backend/tests/ingestion/conftest.py` (수정)<br>`backend/tests/ingestion/test_source_texts.py` (신규)<br>`backend/tests/recommend/fixtures/축제_실제데이터_한국춤_빛초롱.json` (신규 복사) |
| 3단계 (5유형 분류 모듈) | `e4ab343` | `feat(recommend): 맞춤 추천 5유형(v1.1) 분류 모듈 및 시험 추가` | `backend/api/recommend/__init__.py` (신규)<br>`backend/api/recommend/five_types/__init__.py` (신규)<br>`backend/api/recommend/five_types/questions.py` (신규)<br>`backend/api/recommend/five_types/sources.py` (신규)<br>`backend/api/recommend/five_types/prompt.py` (신규)<br>`backend/api/recommend/five_types/llm.py` (신규)<br>`backend/api/recommend/five_types/verify.py` (신규)<br>`backend/api/recommend/five_types/score.py` (신규)<br>`backend/api/recommend/five_types/store.py` (신규)<br>`backend/api/recommend/five_types/cli.py` (신규)<br>`backend/tests/recommend/__init__.py` (신규)<br>`backend/tests/recommend/conftest.py` (신규)<br>`backend/tests/recommend/test_five_types.py` (신규)<br>`backend/tests/api/test_step1_common.py` (수정 — `_REAL_API_MODULES`에 `recommend/five_types/llm.py` 등록) |
| 보고서 | (이 커밋) | `docs(recommend): 맞춤 추천 5유형 1차 구현 결과 보고서 작성` | `backend/Doc/five_types/RESULT_1127.md` (신규) |

---

## 2. 시험 결과

### 2-1. DB 마이그레이션 전체 시험 (`run_tests.sh`, Docker `pgvector/pgvector:pg17`)
- **명령**:
  ```bash
  bash "/home/koh15/work/Final3team-w5/Docs/Step 2/db/run_tests.sh"
  ```
- **결과**: 전체 통과 (종료 코드 0; 001~030 적용·되돌리기·재적용 + 백업/복원 + 실행 계획 모두 PASS)
- **030 구간 및 마지막 출력**:
  ```text
  ## 5-17. 030_five_types 맞춤 추천 5유형 원문·태그 사전 검사·적용·되돌리기·재적용
  T030p PASS: 옛 tag 값이 있으면 030 적용 차단
  psql:<stdin>:42: NOTICE:  T030a PASS: festival_source_texts 저장·빈값/필드/중복 제약 통과
  psql:<stdin>:115: NOTICE:  T030b PASS: festival_tags 5유형·decision·pending_reason·pet_api·UNIQUE 제약 통과
  psql:<stdin>:127: NOTICE:  T030c PASS: 앱 계정 원문 테이블 접근 차단 및 decision 인덱스 확인
  psql:<stdin>:157: NOTICE:  T030d PASS: 되돌리기 후 005 스키마·제약·인덱스 정확히 복원
  ...
  AFTER-BACKUP TESTS PASSED
  Execution Time: 0.120 ms
  ## 끝 — 시험용 컨테이너는 지움 (AWS 서버 실행 아님)
  ```

### 2-2. 백엔드 전체 오프라인 파이썬 시험 (`pytest`)
- **명령**:
  ```bash
  cd /home/koh15/work/Final3team-w5/backend && uv run --offline --with-requirements api/requirements.txt --with-requirements requirements-dev.txt pytest tests -q --ignore=tests/agents
  ```
- **결과**: **753 passed, 100 skipped, 0 failed** (기존 741 passed → 새 오프라인 단위 시험 12개 추가, 실패 0건)
- **마지막 출력**:
  ```text
  753 passed, 100 skipped, 26 warnings, 2 subtests passed in 53.84s
  ```

### 2-3. 일회용 PG17 Docker DB 통합 시험 (`tests/recommend` + `tests/ingestion`, `@pytest.mark.db` 포함)
- **명령**: 일회용 `pgvector/pgvector:pg17` 컨테이너 기동 → `python -m shared.db.migrate` (001~030 적용) → `TEST_DB_URL` 설정 후:
  ```bash
  uv run --offline --with-requirements api/requirements.txt --with-requirements requirements-dev.txt pytest tests/recommend tests/ingestion -q
  ```
- **결과**: **160 passed, 0 failed** (030 실DB 대상 `festival_source_texts` 업서트/변경분 갱신/빈값 삭제/서울 미연결 미저장 + `festival_tags` 5줄 저장/중복 건너뜀/버전 변경 재저장 + CLI `--festival-id --dry-run` / `--seoul-sample 2 --repeat 2` 전부 통과)
- **마지막 출력**:
  ```text
  160 passed, 18 warnings in 2.98s
  ```

---

## 3. 점수표 v1.1과 다르게 한 것 / 정하지 못한 것 / 걱정되는 것

1. **서울 문화행사 G1 제목 매칭 차이 (중요)**
   - 점수표 2-3절 G1은 "제목에서 공백·연도·'제N회'를 빼고 같고, 행사 기간이 겹치는 항목이 딱 1건"일 때 연결하도록 정의했다.
   - 이번 2단계는 기존 동작을 바꾸지 않기 위해 `api/ingestion/seoul_culture/store.py`의 기존 `_match` 규칙(`normalized_title` + 기간 겹침 + 500m 이내)을 그대로 재사용했다.
   - 기존 `normalized_title()`은 공백·기호는 제거하지만 연도(`2026`)나 `제N회`는 제거하지 않는다(`test_seoul_culture.py`가 `normalized_title(" ２０２７ 서울 빛-축제 ") == "2027서울빛축제"`를 고정 검사). 이 때문에 실제 데이터(`"2026 서울 한국춤 페스티벌"` vs TourAPI `"서울한국춤페스티벌"`)는 기존 `_match`에서 연결되지 않을 수 있다. 서울 문화행사 연결률을 높이려면 기존 `_match`에 연도/`제N회` 제거 보완을 넣을지 팀/오현 결정이 필요하다.

2. **`evidence_field` CHECK 범위와 `IS_FREE`·`PRO_TIME`·`eventplace`**
   - 점수표 8절과 030 지시에 따라 `festival_tags.evidence_field` CHECK에 `USE_TRGT`·`THEMECODE`·`usetimefestival`·`bookingplace`·`pet_api` 5개를 추가했다.
   - `festival_source_texts`에 저장되는 `IS_FREE`·`PRO_TIME`·`eventplace`는 `evidence_field` CHECK 목록에 빠져 있다. `score.py`에서는 대표 근거 선정 시 `ALLOWED_EVIDENCE_FIELDS`에 포함된 인용을 우선 선택해 DB 제약 위반을 방지했고(전체 인용은 `answers` JSONB에 원본 그대로 보존), 만약 `PRO_TIME` 등만 유일한 `yes` 근거인 경우에는 대표 근거 칸(`evidence_field`, `evidence_quote`)이 `NULL`이 될 수 있다.

3. **`evidence_quote` 300자 길이 제한**
   - 005의 `char_length(evidence_quote) <= 300` 제약을 유지했다. 대표 근거 인용문이 300자를 넘으면 `score.py`가 앞 300자로 잘라 `evidence_quote`에 저장하며, 잘리지 않은 전체 인용은 `answers` JSONB에 그대로 저장한다.

4. **`festival_tags` RLS 정책(`festival_tags_public`)과 `status` vs `decision`**
   - 005의 `festival_tags_public` 정책(`USING (status = 'verified')`)은 기존 동작 보호를 위해 건드리지 않았다.
   - 3단계 `store.py`는 점수표 8절대로 `status = 'candidate'`로 저장한다. 추후 A38 추천 API를 붙일 때 `noldaga_app` 조회 정책을 `decision IN ('recommended', 'conditional')`으로 넓힐지, 아니면 사람 검수(`status = 'verified'`) 완료 후에만 앱에 노출할지 확정이 필요하다.

5. **TourAPI 기존 521개 축제 원문 재수집 시 `modifiedtime` 건너뛰기**
   - 기존 `api/ingestion/festivals/collect.py`의 `should_fetch_details`는 `modifiedtime`이 이미 DB에 저장된 `source_updated_at`보다 새롭지 않으면 `detailCommon2`·`detailIntro2`를 재요청하지 않는다.
   - 따라서 이미 DB에 들어 있는 521개 축제의 `festival_source_texts`를 최초 채우려면 `festival_source_texts`가 비어 있는 축제에 대해 상세를 한 번 다시 받도록 강제 수집 플래그(예: `--refetch-missing-texts`)를 추가하거나 일회성 백필 스크립트가 필요하다.

6. **LLM 실제 모델(`gpt-6.2-sol`) 파라미터 호환성 확인 필요**
   - `llm.py`는 백엔드 설치 패키지(`httpx2==2.16.0`)를 사용해 OpenAI Chat Completions API에 `temperature: 0`과 `response_format: {type: "json_schema", strict: true}`로 요청하도록 구현했다(기본 모델 `gpt-6.2-sol`, `FIVE_TYPES_MODEL` 환경변수로 변경 가능).
   - 실제 네트워크 호출을 하지 않았으므로, `gpt-6.2-sol`이 Chat Completions의 `temperature: 0` 및 `json_schema` strict 모드를 그대로 받는지(또는 Responses API / `temperature` 생략이 필요한지) 첫 1건 실호출 시 바로 점검해야 한다.

7. **반려동물 동반여행 API 미연동**
   - 구현 계획대로 이번 1차 구현에는 반려동물 API 수집을 포함하지 않았다(030 스키마의 `pet_api` 허용 제약만 선반영).

---

## 4. 다음에 할 일 (모두 오현 OK 필요)

1. **노트북 DB(및 개발 DB)에 030 마이그레이션 적용**
   - `DB_MIGRATION_DSN=... python -m shared.db.migrate` 실행 전, 대상 DB의 `festival_tags`에 옛 6개 태그 행이 없는지 확인(있으면 030 사전 검사가 자동 차단).
2. **TourAPI 원문 다시 받기(521건) 및 서울 문화행사 원문 적재**
   - TourAPI 일일 한도(기능별 1,000건) 안에서 `detailCommon2`·`detailIntro2` 521건 재수집(위 3-5절의 `modifiedtime` 건너뛰기 해소 방안 결정 후 실행).
   - 서울 문화행사 G1 제목 매칭 보완 여부(위 3-1절) 결정 후 `seoul_culture` 수집 실행.
3. **실제 LLM 호출 검증 (점수표 10-2절)**
   - ① 서울한국춤페스티벌·서울빛초롱축제 2건 `--dry-run` 실호출 → `gpt-6.2-sol` 호환성·인용 원문 일치율·6절 계산표 대조 확인
   - ② 조정용 서울 표본 30개 × 3회 반복(`--seoul-sample 30 --repeat 3 --out ...`) 실행 → 반복 일관성·unknown 비율 집계
   - ③ 다영·태경님 사람 판정 시트 작성 및 50·60·70 기준선 비교 후 확정
