# 서울 문화행사 연결 전용(`link_only`) 옵션·수동 CLI 구현 결과 보고 (2026-11-30)

- **작업 브랜치**: `ohyun-seoul-linkonly` (작업 폴더: `/home/koh15/work/Final3team-w5b`, 시작 HEAD `cbfafc4`)
- **목적**: 기존 TourAPI 축제에 연결되는 서울 문화행사만 반영(`_fill_gaps` + `festival_source_texts` + `festival_sources`)하고, 연결되지 않는 행사(`class_unverified`·`duplicate`)는 격리·신규 등록하지 않는 1회용 옵션과 수동 CLI 추가
- **제약 준수**: `git push` 미실행 · rebase/merge 미실행 · 외부 네트워크 미호출 · API 키 파일 미열람 · 기본 동작(`link_only=False`)·정기 실행기(`collect_seoul_culture`) 변경 없음

---

## 1. 커밋 해시와 바꾼 파일 목록

| 항목 | 커밋 해시 | 커밋 메시지 | 바꾼 파일 |
|---|---|---|---|
| 기능 구현 | `5c039e3` | `feat(ingestion): 서울 문화행사 연결 전용(link_only) 옵션과 수동 CLI 추가` | `backend/api/ingestion/seoul_culture/client.py`<br>`backend/api/ingestion/seoul_culture/store.py`<br>`backend/api/ingestion/seoul_culture/collect.py` |
| 시험 추가 | `1a8ad68` | `test(ingestion): 서울 문화행사 link_only·dry-run·CLI 시험 추가` | `backend/tests/ingestion/test_seoul_culture_link_only.py` |
| 결과 보고서 | (이 커밋) | `docs(ingestion): 서울 문화행사 연결 전용 옵션 결과 보고서 작성` | `backend/Doc/five_types/RESULT_1130_seoul_link_only.md` |

### 구현 요약
- **`client.py`**: `fetch_events(..., stats: dict[str, int] | None = None)`에 선택적 호출 페이지 수 집계(`stats["pages"]`) 추가(기본 호출 반환값·동작 동일).
- **`store.py`**:
  - `LinkedFestival`, `SeoulCultureJobResult(JobResult)` 추가.
  - `_save_event(..., link_only=False)` 및 `SeoulCultureStore.finish_job(..., link_only=False)` 추가.
  - `link_only=True`일 때 미연결 행사(`class_unverified`·`duplicate`)는 `_quarantine`·`festival_sources`·`festival_source_texts`·`festival_change_history`를 전혀 쓰지 않고 `skipped_unlinked`로만 집계한다.
  - 이미 `festival_sources`에 등록된 서울 행(기존 연결·기존 격리)은 기존 규칙 그대로 처리하며, 기존 격리 행은 건드리지 않는다.
  - `ingestion_jobs` 감사 행을 남기고 `error` JSONB에 `{"errors": [...], "link_only": true, "linked": ..., "already_linked": ..., "skipped_unlinked": ...}` 기록 및 `INFO` 로그 출력(스키마·마이그레이션 변경 없음).
  - `SeoulCultureStore.simulate_link_only(...)`: `--dry-run`에서 실제와 동일한 DB 처리를 수행한 뒤 마지막에 트랜잭션을 롤백해 DB 변화 0을 보장.
- **`collect.py`**:
  - `collect_to_db(..., link_only: bool = False, dry_run: bool = False)` 추가(`link_only=False` 기본 경로는 기존과 완전히 동일).
  - 수동 CLI `python -m api.ingestion.seoul_culture.collect --link-only [--dry-run]` 추가:
    - `--link-only` 누락 시 종료 코드 2로 차단.
    - `service_db_session()` + `api.jobs.locks.FESTIVALS` 잠금 획득(미획득 시 종료 코드 3).
    - `SEOUL_CULTURE_ENABLED` 설정과 무관하게 수동 실행 가능, `SEOUL_OPEN_API_KEY` 필수.
    - `--dry-run`은 연결 예정 축제 목록(`festival_id`·제목·서울 `source_item_id`)과 건수를 출력하고 트랜잭션을 롤백.
    - 끝에 1줄 요약 JSON(`link_only`, `dry_run`, `job_id`, `status`, `scanned`, `linked`, `already_linked`, `skipped_unlinked`, `rejected`, `api_pages`) 출력.
- **`scheduler.py`**: 변경 없음(`collect_seoul_culture`는 기존 그대로 `link_only=False`).

---

## 2. 시험 결과

### 2-1. 백엔드 전체 오프라인 시험 (`pytest`)
- **명령**:
  ```bash
  cd /home/koh15/work/Final3team-w5b/backend && uv run --offline --with-requirements api/requirements.txt --with-requirements requirements-dev.txt pytest tests -q --ignore=tests/agents
  ```
- **마지막 줄**:
  ```text
  808 passed, 111 skipped, 26 warnings, 2 subtests passed in 55.23s
  ```

### 2-2. 일회용 PG17 Docker DB 통합 시험 (`tests/ingestion`, `tests/recommend`)
- **명령 (서비스 계정 + 마이그레이션 계정)**:
  ```bash
  docker run -d --rm --name w5bfix -e POSTGRES_PASSWORD=test -e POSTGRES_DB=noldaga -p 127.0.0.1:55470:5432 pgvector/pgvector:pg17
  cd /home/koh15/work/Final3team-w5b/backend
  uv run --offline --with-requirements api/requirements.txt --with-requirements requirements-dev.txt \
    python -c "from shared.db.migrate import apply_migrations; apply_migrations('postgresql://postgres:test@127.0.0.1:55470/noldaga')"
  docker exec w5bfix psql -U postgres -d noldaga -c "ALTER ROLE noldaga_service PASSWORD 'svc';"
  TEST_DB_URL=postgresql+psycopg://noldaga_service:svc@127.0.0.1:55470/noldaga \
  TEST_DB_MIGRATION_URL=postgresql+psycopg://postgres:test@127.0.0.1:55470/noldaga \
  uv run --offline --with-requirements api/requirements.txt --with-requirements requirements-dev.txt \
    pytest tests/ingestion tests/recommend -q
  ```
- **마지막 줄**:
  ```text
  193 passed, 5 skipped, 18 warnings in 3.38s
  ```
- **앱 계정(`noldaga_app`, `TEST_DB_APP_URL`) 포함 전체 DB 시험 마지막 줄**:
  ```text
  198 passed, 18 warnings in 4.08s
  ```
- **신규 `link_only`·기존 `seoul_culture_db`·`jobs_postgres` 집중 확인 마지막 줄**:
  ```text
  27 passed, 1 warning in 1.76s
  ```
- 시험 종료 후 `w5bfix` 컨테이너 삭제 확인(`docker ps -a --filter name=w5bfix` 비어 있음).

---

## 3. 노트북 실행 명령 예시 (`docker run ... python:3.14-slim` + `~/.config/noldaga/api.env`)

노트북에서 API 컨테이너가 돌리는 것과 같은 저장소 코드(`backend/`)와 환경변수 파일(`~/.config/noldaga/api.env`)로 1회 실행하는 예시다.
DB가 호스트(`127.0.0.1:5432`)에 열려 있으면 `--network host`를 쓰고, Docker 브리지 네트워크(예: `noldaga_default`의 `DB_HOST=db`)에 있으면 `--network noldaga_default`를 맞춘다.

```bash
# 1) 먼저 dry-run으로 연결될 축제 목록·건수만 확인 (DB 변화 0)
docker run --rm --network host \
  --env-file "$HOME/.config/noldaga/api.env" \
  -v "$PWD/backend:/app/backend:ro" \
  -w /app/backend \
  -e PYTHONPATH=/app/backend \
  python:3.14-slim \
  sh -lc 'pip install --no-cache-dir -q -r api/requirements.txt && python -m api.ingestion.seoul_culture.collect --link-only --dry-run'

# 2) 연결 대상 목록과 건수가 기대와 맞으면 실제 1회 반영
docker run --rm --network host \
  --env-file "$HOME/.config/noldaga/api.env" \
  -v "$PWD/backend:/app/backend:ro" \
  -w /app/backend \
  -e PYTHONPATH=/app/backend \
  python:3.14-slim \
  sh -lc 'pip install --no-cache-dir -q -r api/requirements.txt && python -m api.ingestion.seoul_culture.collect --link-only'
```

- 노트북에 이미 빌드된 백엔드 이미지(예: `noldaga-backend:local`, `api/requirements.txt`가 설치된 이미지)가 있다면 `pip install` 없이 바로 실행할 수 있다:
  ```bash
  docker run --rm --network host \
    --env-file "$HOME/.config/noldaga/api.env" \
    -v "$PWD/backend:/app/backend:ro" \
    -w /app/backend \
    -e PYTHONPATH=/app/backend \
    noldaga-backend:local \
    python -m api.ingestion.seoul_culture.collect --link-only --dry-run
  ```
- `~/.config/noldaga/api.env`에 `SEOUL_CULTURE_ENABLED=false`로 되어 있어도 수동 CLI는 그대로 실행된다(`SEOUL_OPEN_API_KEY`와 `DB_SERVICE_PASSWORD` 등 서비스 DB 설정만 필요).

---

## 4. 걱정되는 것

1. **`python:3.14-slim` 컨테이너에서 `pip install` 시 오프라인·네트워크 환경 주의**:
   - `python:3.14-slim` 기본 이미지에는 `api/requirements.txt` 패키지가 없으므로 매번 설치가 필요하다(학원 와이파이 등 외부망이 느리거나 제한된 환경에서는 미리 빌드된 백엔드 이미지나 로컬 venv 사용이 안전).
2. **`--dry-run`과 실제 실행 사이의 시차**:
   - `--dry-run`이 끝난 뒤 실제 실행을 돌릴 때 서울 오픈API 응답이나 DB의 TourAPI 축제가 바뀌었으면 연결 건수가 달라질 수 있다. 특히 TourAPI 원문 백필(`--refetch-missing-texts`)이나 정기 수집 직후 실행하면 결과가 가장 일관적이다.
3. **기존에 이미 격리된 서울 문화행사 행이 DB에 남아 있는 경우**:
   - `seoul_culture` 기존 규칙상 이미 `festival_sources`에 격리 행으로 등록된 `source_item_id`는 `link_only=True`에서도 기존 격리 상태를 유지한다(자동 재연결하지 않음).
   - 노트북 DB에 이전에 `link_only` 없이 돌려 쌓인 격리 행이 있다면, 이 명령 실행 전에 `festival_sources WHERE source_id = 'seoul_culture'` 건수를 먼저 확인하는 것이 안전하다.
4. **서울 오픈API 페이지 수와 5초 타임아웃**:
   - `client.py`는 1,000건 단위로 페이지를 순회하며 각 요청 타임아웃이 5초다. 서울 API 응답이 일시적으로 느리면 `HTTP_ERROR`로 실패할 수 있으며(트랜잭션 미반영 또는 `ingestion_jobs` `failed` 기록), 그 경우 잠시 후 다시 실행하면 된다.
5. **같은 `festival_id`에 서울 행 2개가 모두 매칭되는 드문 경우**:
   - 기존 `_match` 규칙을 그대로 유지했기 때문에, 서울 API에 서로 다른 `cultcode` 2건이 같은 기간·500m·같은 `match_title_key`로 들어오면 둘 다 같은 TourAPI 축제에 연결되어 `festival_sources`에 2행이 생기고 마지막 행의 `source_texts`가 반영된다. `--dry-run` 출력 목록에서 같은 `festival_id`가 중복 표시되는지 한눈에 확인할 수 있다.
