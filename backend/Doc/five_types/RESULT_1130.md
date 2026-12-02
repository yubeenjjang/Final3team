# 맞춤 추천 5유형 후속 수정 2건 결과 보고 (2026-11-30)

- **작업 브랜치**: `ohyun-5type` (작업 폴더: `/home/koh15/work/Final3team-w5`, 시작 HEAD `0b84269`)
- **참고 문서**: `5유형_점수표_v1.1_초안.md` 2-3절 G1, `backend/Doc/five_types/RESULT_1127.md` 3절 1·5번, `backend/tests/recommend/fixtures/축제_실제데이터_한국춤_빛초롱.json`
- **제약 준수**: `git push` 미실행 · rebase/merge 미실행 · 외부 네트워크 미호출 · API 키 파일 미열람 · `LastPj` 읽기 전용

---

## 1. 커밋 해시와 바꾼 파일 목록

| 항목 | 커밋 해시 | 커밋 메시지 | 바꾼 파일 |
|---|---|---|---|
| 수정 ① (서울 제목 비교) | `f845539` | `fix(ingestion): 서울 문화행사 제목 연결 시 연도·회차 제거` | `backend/api/ingestion/seoul_culture/normalize.py`<br>`backend/api/ingestion/seoul_culture/store.py`<br>`backend/tests/ingestion/test_seoul_culture.py`<br>`backend/tests/ingestion/test_seoul_culture_db.py`<br>`backend/tests/ingestion/test_source_texts.py` |
| 수정 ② (원문 누락 재수집) | `9c233d8` | `feat(ingestion): 원문 비어 있는 축제 상세 재수집 옵션 추가` | `backend/api/ingestion/festivals/collect.py`<br>`backend/api/ingestion/festivals/store.py`<br>`backend/tests/ingestion/test_i11_changed_only.py` |
| 결과 보고서 | (이 커밋) | `docs(recommend): 맞춤 추천 5유형 후속 수정 2건 결과 보고서 작성` | `backend/Doc/five_types/RESULT_1130.md` |

---

## 2. 시험 결과

### 2-1. 백엔드 전체 오프라인 시험 (`pytest`)
- **명령**:
  ```bash
  cd /home/koh15/work/Final3team-w5/backend && uv run --offline --with-requirements api/requirements.txt --with-requirements requirements-dev.txt pytest tests -q --ignore=tests/agents
  ```
- **마지막 줄**:
  ```text
  773 passed, 104 skipped, 26 warnings, 2 subtests passed in 54.30s
  ```

### 2-2. 일회용 PG17 Docker DB 통합 시험 (`tests/ingestion`, `tests/recommend`)
- **명령 (서비스 계정 + 마이그레이션 계정)**:
  ```bash
  docker run -d --rm --name w5fix -e POSTGRES_PASSWORD=test -e POSTGRES_DB=noldaga -p 127.0.0.1:55440:5432 pgvector/pgvector:pg17
  uv run --offline --with-requirements api/requirements.txt --with-requirements requirements-dev.txt \
    python -c "from shared.db.migrate import apply_migrations; apply_migrations('postgresql://postgres:test@127.0.0.1:55440/noldaga')"
  docker exec w5fix psql -U postgres -d noldaga -c "ALTER ROLE noldaga_service PASSWORD 'svc';"
  TEST_DB_URL=postgresql+psycopg://noldaga_service:svc@127.0.0.1:55440/noldaga \
  TEST_DB_MIGRATION_URL=postgresql+psycopg://postgres:test@127.0.0.1:55440/noldaga \
  uv run --offline --with-requirements api/requirements.txt --with-requirements requirements-dev.txt \
    pytest tests/ingestion tests/recommend -q
  ```
- **마지막 줄**:
  ```text
  179 passed, 5 skipped, 18 warnings in 2.79s
  ```
- **앱 계정(`noldaga_app`, `TEST_DB_APP_URL`)까지 포함한 전체 DB 시험 마지막 줄**:
  ```text
  184 passed, 18 warnings in 3.35s
  ```
  - 시험 종료 후 `w5fix` 컨테이너 삭제 확인(`docker ps -a --filter name=w5fix` 비어 있음).
  - SQL 파일 변경이 없어 `Docs/Step 2/db/run_tests.sh`는 실행하지 않음.

---

## 3. 수정 ①: 기존 `normalized_title` 처리 방식과 동작이 바뀐 곳

### 기존 `normalized_title` 사용처 조사 (`grep`)
1. `backend/api/ingestion/seoul_culture/normalize.py:104` — `normalize_event()`에서 제목이 비어 있거나 기호만 있는지 검사하는 필수 필드 검증(`REQUIRED_FIELD`).
2. `backend/api/ingestion/seoul_culture/store.py:33` — `_date_and_title_match()`에서 TourAPI 제목과 서울 문화행사 제목 비교.
3. `backend/tests/ingestion/test_seoul_culture.py:53` — `normalized_title(" ２０２７ 서울 빛-축제 ") == "2027서울빛축제"` 고정 검사.

### 선택한 방식: 연결 전용 새 함수 `match_title_key()` 추가, 기존 `normalized_title()` 유지
- `normalized_title()`은 수정하지 않고 그대로 두어, 필수 필드 검증과 기존 단위 시험 계약을 전혀 건드리지 않았다.
- `normalize.py`에 연결 비교 전용 `match_title_key(value: str) -> str`를 추가했다.
  - NFKC·`casefold()` 후 4자리 연도(`1900~2099`, 선택적 `년`)와 `제N회`/`N회`(앞 한글/영숫자에 붙은 `제`는 제외해 `"OO축제 18회"`가 `"OO축"`으로 잘리지 않도록 보호)를 제거하고 영숫자만 남긴다.
  - 연도·회차를 뺀 결과가 빈 문자열이면(예: `"2026"`, `"제18회"`) 원래 `normalized_title(value)`로 폴백한다.

### 동작이 바뀐 곳
- **`backend/api/ingestion/seoul_culture/store.py`의 `_date_and_title_match()` 및 `_match()`만 바뀐다.**
  - 기존에 연도·회차 표기 차이로 매칭에 실패해 `reason="class_unverified"`로 격리되던 서울 문화행사(예: 서울 `"2026 서울 한국춤 페스티벌"` ↔ TourAPI `"서울한국춤페스티벌"`)가 이제 같은 비교 키로 묶인다.
  - 행사 기간 겹침 + 500m 이내 + 후보 딱 1건 조건은 그대로 유지되며, 딱 1건 일치 시 연결되고 `festival_source_texts`에 `USE_TRGT` 등이 저장된다.
  - 같은 키·기간 겹침 후보가 2건 이상이면 연결하지 않고 `api.ingestion.seoul_culture.store` 로거로 `WARNING`(`다중 후보로 연결 보류`)을 남기며, 기존대로 `reason="duplicate"`로 격리한다.

---

## 4. 수정 ②: `--refetch-missing-texts` 사용법 예시 (노트북 실행)

옵션을 켜면 DB의 `festival_source_texts`에 `source_id = 'tourapi'` 줄이 하나도 없는 축제만 `modifiedtime`과 상관없이 `detailCommon2`·`detailIntro2`를 다시 받는다. 이미 TourAPI 원문이 있는 축제는 기존 규칙(`modifiedtime`이 새로울 때만) 그대로 건너뛴다.

- `--db` 없이 쓰거나 `--no-detail`과 함께 쓰면 오류(종료 코드 2)로 차단된다.
- 기존 `--limit`과 `DETAIL_CALL_LIMIT = 900`(TourAPI 하루 기능별 1,000건 한도 보호)이 그대로 적용된다.

```bash
# 1) 소규모 점검 (5건만 먼저 시험)
cd backend
uv run --with-requirements api/requirements.txt \
  python -m api.ingestion.festivals.collect \
  --since 2026-01-01 \
  --db \
  --refetch-missing-texts \
  --limit 5 \
  --out /tmp/noldaga-refetch-check

# 2) 결과 요약 확인 (refetched_for_missing_texts, calls, errors)
cat /tmp/noldaga-refetch-check/report.json

# 3) 이상 없으면 전체 백필 (현재 공개 521건 기준, 1회 실행이 900건 한도 이내)
uv run --with-requirements api/requirements.txt \
  python -m api.ingestion.festivals.collect \
  --since 2026-01-01 \
  --db \
  --refetch-missing-texts \
  --out /tmp/noldaga-refetch-full
```

- 백필이 끝나면 평소 정기 수집은 `--refetch-missing-texts` 없이 기존 명령 그대로 실행한다.

---

## 5. 걱정되는 것

1. **TourAPI 원문 8개 필드가 실제로 모두 빈 축제**:
   - `detailCommon2`·`detailIntro2` 응답에서 저장 대상 8개 필드(`overview`, `program`, `subevent`, `playtime`, `agelimit`, `usetimefestival`, `bookingplace`, `eventplace`)가 전부 비어 있는 축제는 `festival_source_texts`에 0줄로 남는다.
   - 따라서 `--refetch-missing-texts`를 여러 번 반복 실행하면 그런 축제들만 매번 다시 조회할 수 있다(평소 옵션 없이 실행하는 정기 수집에는 영향 없음).
2. **이미 과거에 미연결로 격리된 서울 문화행사 행**:
   - `seoul_culture/store.py`는 한 번 `festival_sources`에 격리 행으로 등록된 서울 문화행사의 기존 격리 결정을 보존하므로, 수정 ① 적용 이전에 이미 격리된 행(예: 한국춤이 예전에 `class_unverified`로 격리돼 있던 경우)은 재수집만으로 자동 재연결되지 않는다.
   - 노트북 DB에서 서울 문화행사 수집을 다시 돌리기 전, 기존 `seoul_culture` 격리 행 유무를 한 번 확인하는 것이 안전하다.
3. **같은 날 여러 번 백필 실행 시 TourAPI 하루 한도(기능별 1,000건)**:
   - 단일 실행은 `DETAIL_CALL_LIMIT = 900`으로 막아 주지만, 같은 날 여러 번 실행한 누적 호출 수는 프로세스 간에 합산되지 않는다. 처음 `--limit`으로 소수 건만 확인한 뒤 전체 백필은 1회로 마치는 것이 안전하다.
4. **연도·회차가 사실상 구분자 역할을 하는 특수 제목**:
   - 제목이 연도·회차만으로 이뤄진 경우(`"2026"`, `"제18회"`)는 폴백으로 보호되지만, 만약 같은 기간·500m 이내에서 `"2026 축제"`와 `"2027 축제"` 같은 두 별개 행사가 동시에 열리면 키가 같아져 2건 보류(`duplicate`)로 빠질 수 있다. 기간 겹침·500m·딱 1건 규칙이 함께 작동하므로 오매칭 위험은 낮다.
