# 맞춤 추천 5유형 실제 LLM 실험 준비 ⓪

기준 `2a54ce8` · 작업 브랜치 `ohyun-5type-llmrun`

## 변경과 커밋

| 커밋 | 변경 파일과 내용 |
|---|---|
| `2bb26c4` | `cli.py`, `sample_ids.py`, `test_experiment_cli.py`에 표본 파일과 LLM 호출 상한 추가 |
| `3a9e158` | `cli.py`, `llm.py`, `verify.py`, `run_records.py`, `test_experiment_cli.py`에 회차 기록, 인용 집계용 건수 및 토큰 사용량 추가 |
| `3587f5c` | `export_bundles.py`, `test_experiment_export.py`에 중복 제거된 원문과 판정표 내보내기 추가 |
| `6622c89` | `aggregate.py`, `score.py`, `test_experiment_aggregate.py`, `human_judgment_template.csv`에 검증 지표와 기준선 비교 추가 |
| `2bd3533` | `llm.py`, `run_records.py`, `test_experiment_cli.py`에서 응답 형식이 잘못된 호출의 토큰 사용량도 보존 |

소스는 `backend/api/recommend/five_types/`, 시험은 `backend/tests/recommend/`, 판정자 CSV 예시는 이 문서와 같은 폴더에 있다.

## 시험

외부 API 대신 FakeLLM·MockTransport·fixture를 사용했다. 다음 명령은 `backend/`에서 실행했다.

```bash
uv run --offline --with-requirements api/requirements.txt --with-requirements requirements-dev.txt \
  pytest tests -q --ignore=tests/agents
```

마지막 줄은 `1 failed, 873 passed, 111 skipped, 26 warnings, 2 subtests passed in 56.98s`였다. 실패한 `test_sec02_no_secret_shaped_values_in_any_commit`은 기준 `2a54ce8`에 포함된 `c3bff47`의 `backend/tests/api/test_my_account.py`를 보고했다.

```bash
docker run --pull=never -d --rm --name w5cfix -e POSTGRES_PASSWORD=test \
  -e POSTGRES_DB=noldaga -p 127.0.0.1:55480:5432 pgvector/pgvector:pg17
docker exec w5cfix pg_isready -U postgres -d noldaga
uv run --offline --with-requirements api/requirements.txt --with-requirements requirements-dev.txt \
  python -c "from shared.db.migrate import apply_migrations; apply_migrations('postgresql://postgres:test@127.0.0.1:55480/noldaga')"
docker exec w5cfix psql -v ON_ERROR_STOP=1 -U postgres -d noldaga \
  -c "ALTER ROLE noldaga_service PASSWORD 'svc'; ALTER ROLE noldaga_app PASSWORD 'app';"
TEST_DB_URL=postgresql+psycopg://noldaga_service:svc@127.0.0.1:55480/noldaga \
TEST_DB_APP_URL=postgresql+psycopg://noldaga_app:app@127.0.0.1:55480/noldaga \
TEST_DB_MIGRATION_URL=postgresql+psycopg://postgres:test@127.0.0.1:55480/noldaga \
  uv run --offline --with-requirements api/requirements.txt --with-requirements requirements-dev.txt \
  pytest tests/recommend tests/ingestion -q
docker stop w5cfix
```

DB 시험의 마지막 줄은 `230 passed, 18 warnings in 4.11s`였다. 같은 컨테이너에서 두 축제 fixture를 `pg_dump -Fc`로 덤프한 뒤 `pg_restore --exit-on-error --no-owner --no-privileges`로 별도 DB에 복원했다. 복원한 원문을 서비스 계정으로 읽어 내보낸 뒤 FakeLLM을 2회 호출해 checksum 일치와 보고서 생성을 확인했다. 시험 컨테이너는 `--rm`으로 삭제했다.

## 이후 실제 실험의 실행 예시

아래는 외부 LLM 호출이 허용된 후 실행할 명령이다. 노트북에서 받은 PG17 커스텀 형식 전체 덤프와 확정한 ID 파일을 사용한다. `tuning.ids`는 조정용 서울 24개와 반려견 언급 6개, `questions.ids`는 그중 질문별 판정 대상 10개를 담는다. 재확인용 10개 목록은 따로 둔다.

### 1. 노트북 스냅숏 복원

덤프가 가진 스키마를 빈 DB에 복원한다. 예시 DB는 루프백 포트 `55481`에만 연결하며, 분류·내보내기에 쓰는 계정에는 필요한 세 테이블의 읽기 권한을 부여한다.

```bash
cd /home/koh15/work/Final3team-w5c/backend
LAB_DUMP=/절대경로/noldaga_laptop.dump
LAB_SAMPLE=/절대경로/확정_표본
LAB_OUT=$(mktemp -d)
LAB_MODEL=gpt-6.2-sol

docker run --pull=never -d --rm --name w5c-llmrun -e POSTGRES_PASSWORD=test \
  -e POSTGRES_DB=noldaga -p 127.0.0.1:55481:5432 pgvector/pgvector:pg17
docker exec w5c-llmrun pg_isready -U postgres -d noldaga
docker exec w5c-llmrun psql -v ON_ERROR_STOP=1 -U postgres -d noldaga \
  -c "CREATE ROLE noldaga_app LOGIN PASSWORD 'app'; CREATE ROLE noldaga_service LOGIN BYPASSRLS PASSWORD 'svc';"
docker exec -i w5c-llmrun pg_restore -U postgres -d noldaga \
  --exit-on-error --no-owner --no-privileges < "$LAB_DUMP"
docker exec w5c-llmrun psql -v ON_ERROR_STOP=1 -U postgres -d noldaga \
  -c 'GRANT SELECT ON public.festivals, public.festival_sources, public.festival_source_texts TO noldaga_service;'

export DB_HOST=127.0.0.1 DB_PORT=55481 DB_NAME=noldaga
export DB_USER_USERNAME=noldaga_app DB_USER_PASSWORD=app
export DB_SERVICE_USERNAME=noldaga_service DB_SERVICE_PASSWORD=svc
```

### 2. 조정용 원문 내보내기

```bash
uv run --offline --with-requirements api/requirements.txt \
  python -m api.recommend.five_types.export_bundles \
  --ids-file "$LAB_SAMPLE/tuning.ids" --question-ids-file "$LAB_SAMPLE/questions.ids" \
  --out "$LAB_OUT/judges"
```

`judges/index.md`에서 축제 30개와 건너뛴 항목을 확인한다. 판정자에게는 `judges/`의 원문 묶음과 빈 판정표를 전달하고, 두 사람의 판단을 각각 CSV에 옮긴다. CSV의 `type`에는 예시 파일의 유형 코드, `verdict`에는 `추천`·`아님`·`모르겠음` 중 하나를 쓴다.

### 3. 두 축제 사전 시험

TourAPI 항목 ID `4178037`·`1095732`에 연결된 스냅숏의 `festival_id`를 사용한다. 실행 환경에는 `OPENAI_API_KEY`가 설정되어 있어야 한다. `--dry-run`은 DB 쓰기를 끄며 LLM은 호출한다.

```bash
docker exec w5c-llmrun psql -v ON_ERROR_STOP=1 -U postgres -d noldaga -At -c "
  SELECT festival_id FROM public.festival_sources
  WHERE source_id = 'tourapi' AND source_item_id IN ('4178037', '1095732')
  ORDER BY source_item_id DESC
" > "$LAB_OUT/preflight.ids"

test "$(wc -l < "$LAB_OUT/preflight.ids")" -eq 2 &&
  uv run --offline --with-requirements api/requirements.txt \
  python -m api.recommend.five_types.cli --ids-file "$LAB_OUT/preflight.ids" \
  --repeat 1 --max-calls 2 --dry-run --model "$LAB_MODEL" \
  --run-dir "$LAB_OUT/preflight" --out "$LAB_OUT/preflight.json"
```

`preflight/manifest.json`의 `calls=2`, `failures=0`을 확인한다. 두 `run1.json`에서 27개 질문 응답, 인용 검증, 토큰 사용량을 점검한다. 응답 누락·형식 오류·HTTP 오류가 있으면 30개 실행 전에 원인을 확인한다.

### 4. 조정용 30개를 3회 반복하고 집계

```bash
uv run --offline --with-requirements api/requirements.txt \
  python -m api.recommend.five_types.cli --ids-file "$LAB_SAMPLE/tuning.ids" \
  --repeat 3 --max-calls 90 --dry-run --model "$LAB_MODEL" \
  --run-dir "$LAB_OUT/tuning" --out "$LAB_OUT/tuning.json"

uv run --offline --with-requirements api/requirements.txt \
  python -m api.recommend.five_types.aggregate --run-dir "$LAB_OUT/tuning" \
  --thresholds 50,60,70 --out "$LAB_OUT/model_report.md"

uv run --offline --with-requirements api/requirements.txt \
  python -m api.recommend.five_types.aggregate --run-dir "$LAB_OUT/tuning" \
  --human-a "$LAB_SAMPLE/human_a.csv" --human-b "$LAB_SAMPLE/human_b.csv" \
  --thresholds 50,60,70 --out "$LAB_OUT/report.md"

docker stop w5c-llmrun
```

`tuning/manifest.json`에서 호출 90건과 실패·건너뜀 여부를 확인한다. 각 축제의 `source_checksum`을 `judges/index.md`와 비교한다. 예비와 조정용 기록은 별도 디렉터리에 둔다. 재확인 10개를 집계할 때는 `--run-dir`에 그 실행 디렉터리, `--baseline-run-dir`에 조정용 디렉터리를 준다. 이때 두 판정자 CSV에는 양쪽 표본의 판정이 모두 들어 있어야 한다.

## 집계 결정과 남은 확인

- `--ids-file`은 등장 순서를 보존하고 중복 ID는 한 번만 읽는다. 호출 상한은 이 목록의 축제 수와 반복 수를 곱해 검사한다. DB에 없거나 원문이 없어 건너뛸 ID도 사전 계산에는 포함된다.
- 인용 일치율은 제출한 인용 건수 기준이다. 공백을 정리한 글자 일치만 확인하므로 실제 질문의 근거가 되는지는 사람 판정에서 점검한다.
- 3회 일관성은 묶음·규칙·프롬프트·모델이 같은 1~3회가 모두 성공한 축제만 비교한다. 모델과 사람 판정 비교 및 유형별 추천 수에는 축제별 마지막 성공 회차를 한 번씩 쓴다. 잘못 추천의 분모는 사람 합의가 `아님`인 비교 대상이다. 사람 불일치는 미결이며, 양쪽이 `모르겠음`이면 합의다.
- `--run-dir`을 지정하면 호출 실패도 회차 파일에 남기고 다음 호출로 진행한다. 사용량을 받은 실패 응답도 토큰 합계에 포함한다. 파일에 없는 사용량은 미집계다. HTTP 오류는 상태 코드를 기록한다. 새 실행에는 새 디렉터리나 빈 디렉터리를 사용한다.
- 실제 모델의 `temperature=0`, JSON 스키마, 사용량 필드 지원 여부는 두 축제 사전 시험에서 확인해야 한다. 이 작업에서는 실제 API 응답과 노트북 스냅숏을 검증하지 않았다.
