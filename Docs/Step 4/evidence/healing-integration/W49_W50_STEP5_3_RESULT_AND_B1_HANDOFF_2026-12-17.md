# Auto-Healing STEP 5-3 결과와 B1 격리 실행 설정

## 변경과 판정

1. 시작 정합성 복구에서 DB가 `claimed`인 예약을 Redis 조정기로 전달한다. 일시적인 DB 조회 오류는 고아 토글의 증거로 취급하지 않는다. 만료된 `claimed` 토글은 원래 적용 시각을 DB에 기록할 때까지 보존하고, 이후 실행기가 해제한다. 원본 Redis 기록이 안전 TTL 뒤 사라진 경우에는 적용 시각을 새로 만들어 재적용하지 않고 `apply_uncertain`으로 보류한다.
2. Worker는 매 재검증 주기마다 DB의 `validation_result=pending`인 적용 시도를 다시 찾는다. Redis 토글이 만료·유실되어도 원복, 재검증, 사건 종료를 이어간다.
3. `HEALING_JUDGE_MODE`가 비어 있거나 설정되지 않으면 로컬은 `mock`, 운영은 `llm`을 선택한다. Compose도 빈 값으로 넘겨 이 기본값을 유지한다. 운영 `mock` 차단과 LLM 키 누락 차단은 유지한다.
4. W48 표본 30개 미만이면 p95로 정상·장애 판정을 하지 않는다. 같은 30초 창에 거절이나 시간 초과가 있으면 별도의 안전 신호 사건을 한 번 기록한다. 이 사건은 `sample_status=insufficient_sample`, `p95_ms=null`이므로 R2 정책은 허용하지 않는다.
5. W106 내부 지연 주입을 R2 보호 구간 밖의 `_control_snapshot`에서 보호 구간 안의 `_resolve_query`로 옮겼다. 이는 시험 도구만 바꾼다. 기존 서비스의 통제 정보 조회와 보호 범위는 변경하지 않았다.
6. B1 계획은 `decided_by=rule_policy`, `agent_run_id=NULL`, `responder_type=rule`로 기록한다. A1 계획은 `recovery_agent`로 남는다. A1 모델 실패 시 B1 전환은 한 번만 시도하고, 같은 A18 시도 예산과 선점 시작부터 300초 이내의 시간 예산을 쓴다.

## 검증

- W48 안전 신호, W106 지연 주입, B1 단위 및 격리 시험: 19건 통과. 추가 B1/A1 폴백 시험은 단위 시험 22건 통과, 일회용 DB 준비 시간 초과 1건을 단독 재실행해 통과.
- Docker 일회용 PostgreSQL·Redis B1 저장 시험: 통과. 별도 실행에서 PostgreSQL 준비 시간 초과가 한 번 있었으나 단독 재실행 통과.
- STEP 5-3 재시작·만료 회귀: `claimed` 토글 원래 시각 유지, DB pending 시도 재검증·원복·종료, 빈 Judge 모드 기본값 확인.
- 첫 Auto-Healing 전체 격리 묶음: 44건 통과, 2건 실패. 실패 원인은 Compose 들여쓰기와 새 `diagnosis_timeout` 반환값을 기대하지 않은 기존 시험이었다. 두 지점 수정 후 실패 2건과 STEP 5-3 회귀 3건을 묶어 5건 통과.
- 최종 전체 묶음은 44건 통과, 4건 설정 오류로 종료됐다. 오류 4건은 동일 모듈의 일회용 PostgreSQL 준비 제한 시간 초과였으며, 해당 STEP 2 모듈을 단독 재실행해 9건 모두 통과했다. 따라서 전체 묶음의 단일 실행 녹색 결과는 아직 없다. 기존 skip 21건은 Docker 연결 후 개별·전체 실행에서 실제로 실행되었다.
- Compose YAML 파싱과 변경 Python 파일 구문 확인. 실제 LLM·외부 공급원·공용 DB/API 호출 없음.

## 태경님 B1 실행 설정

일회용 DB·Redis를 쓰는 격리 시험에서 전용 Worker를 `HEALING_DECISION_MODE=b1`로 실행한다. 이 모드에서는 모델 판단기를 로드하지 않는다. `APP_ENV=local`, `ROUTE_PROVIDER=mock`, `ASSISTANT_PROVIDER=mock`을 사용하고, `HEALING_JUDGE_MODE`는 비워 둔다. R2 초기 한도는 `HEALING_R2_MAX_CONCURRENCY=4`, `ROUTE_QUEUE_MAX=50`이다. 세 비교군에 동일한 부하·자원·초기 상태를 적용하고, B1의 실제 수행 주체는 계획 및 사건 결과의 `rule` 기록으로 확인한다.

```powershell
$env:PYTHONPATH='backend'
$env:PYTHONDONTWRITEBYTECODE='1'
uv run --no-project --with-requirements backend/api/requirements.txt --with-requirements backend/requirements-dev.txt python -m pytest backend/tests/healing/test_w49_w50_step5_b1.py backend/tests/healing/test_w49_w50_step5_3_reconcile.py -q
```

이 시험 fixture가 일회용 컨테이너를 만들고 종료 시 제거한다. 공용 DB 연결값을 시험 환경변수에 넣지 않는다. A1 비교군은 `HEALING_DECISION_MODE=agent`를 사용하고, 모의 판단 결과 또는 명시적으로 허용한 격리 모델 설정을 쓴다. `comparison_arm`과 실제 `decided_by`를 별도 열로 보고하여 A1→B1 폴백을 Agent의 순수 조치 성과로 합산하지 않는다.
