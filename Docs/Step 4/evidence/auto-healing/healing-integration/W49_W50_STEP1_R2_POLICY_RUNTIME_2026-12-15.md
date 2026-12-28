# Auto-Healing STEP 1 구현 및 검증 기록 (W49 `upstream_status` · W48 정책 · Redis R2 런타임 토글)

- **작성일:** 2026-12-15
- **격리 Worktree:** `C:/Users/82109/.codex/worktrees/yubeen-auto-healing/final_project_3team`
- **브랜치 / 기준 커밋:** `yubeen-healing` / `origin/main` `c4ecd838`
- **담당 범위:** 신유빈 (W49 감지 보완, W50 `W48RecoveryPolicy` 및 Redis 기반 R2 런타임 토글·귀갓길 대기열/동시성 제어)
- **보존 확인:** 기존 귀갓길 worktree(`yubeen-crowd-runner`, 브랜치 `yubeen`, HEAD `32715c34`, 스테이징 0건·미커밋 작업 전체) 무변경 보존, 외부 API 실호출·공용 DB 접속·commit/push/merge 미수행

---

## 1. 구현 요약

1. **W49 `upstream_status` 3단계 판정 및 관측 보강 (`backend/api/healing/metrics.py`)**
   - `timed("upstream")` 컨텍스트가 지연(`ms`)뿐 아니라 호출 성공 여부(`ok: true/false`)를 함께 기록하도록 보완했습니다.
   - `Window` 집계 시 10초 창별 원시 공급원 지연 목록(`upstream_samples`), 공급원 오류 건수(`upstream_errors`), R2 게이트 관측 대기열 깊이(`queue_depth_max`, 미관측 시 기존과 동일하게 `None`), R2 보호 거절(`503 ROUTE_OVERLOADED`, `rejected=True` → `errors`가 아닌 `rejections` 집계)을 분리 기록합니다.
   - `detect()`가 30초(연속 10초 창 3개) 원시 공급원 표본을 합산해 `classify_upstream_status()`로 `normal` / `degraded` / `unknown`을 판정하고, `Collector.collect()`가 `degraded`일 때 `failure_domain="route_upstream"`, 그 외 과부하일 때 `"internal_route"`로 사건을 기록합니다.

2. **실제 W48 복구 정책 (`backend/api/healing/policy.py`)**
   - `W48RecoveryPolicy`를 구현하여 모의 시험(`injected_test=True`)뿐 아니라 W49 실서비스(`live`, `simulation=None`) 사건까지 동일 계약(`policy_version="w48-v1"`)으로 평가합니다.
   - R2(`bounded_queue_adjust`) 허용 전제조건(`failure_domain == "internal_route"`, 유효 완료 표본 `>= 30`, 지속 시간 `>= 30s`, `p95_ms > threshold_ms`, `upstream_status == "normal"`, 중복 키 시나리오 `duplicate_keys` 및 `duplicate_ratio >= 0.5` 제외)을 검증하며, 미충족 시 명확한 기각 사유(`not_allowed`)로 차단합니다.
   - 한다영 담당 `agents.healing_contract.normalize_a18_policy`, `agents.healing_contract.propose_from_a18`, `agents.a19_plan.build_a19_select_payload`와 100% 호환됨을 검증했습니다.
   - 권오현 담당 `backend/api/services/healing.py`·`backend/api/repositories/healing.py`는 수정하지 않아 기존 `MockA2Policy` 시험 및 진행 중인 `claim_incident_for_agent(worker_id)` 작업과의 충돌을 원천 차단했습니다.

3. **Redis 기반 다중 프로세스 R2 런타임 토글 및 `RealRouteService` 연결 (`backend/api/healing/r2_runtime.py`, `backend/api/services/real_routes.py`)**
   - 단일 프로세스 `asyncio.Semaphore`가 아닌 **Redis 원자적 Lua 스크립트 + 슬롯 임대(ZSET lease)** 구조(`R2DistributedGate`)를 구현해 다중 API 워커/프로세스 환경에서도 전역 `max_concurrency`와 `queue_max`가 정확히 강제되도록 했습니다.
   - 활성 조치 키 `policy:route:active`에 `expires_at` 시각과 안전 TTL(`max_minutes * 60 + 60`초, API 설계서 §8-4 ⑥ `POLICY_ACTIVE_TTL`)을 함께 부여해 실행기 장애 시에도 조치가 영구 잔류하지 않도록 보호했습니다.
   - 프로세스 비정상 종료 시 슬롯 영구 누수를 막기 위해 실행 슬롯에 `12,000ms`(`ROUTE_INFLIGHT_TTL_S = 12초` 기준) 임대 만료를 적용했습니다.
   - **비활성 및 장애 안전성(Fail-open):** R2 토글이 없거나 만료된 경우, 또는 `REDIS_URL` 미설정·Redis 일시 연결 오류 시 기존 `RealRouteService` 흐름을 그대로 통과시켜 귀갓길 기능 회귀가 발생하지 않습니다.
   - **재시작·불일치 복구:** `reconcile_r2_with_db_state()`를 통해 ① 토글 적용 직후 Worker 크래시(`adopted_existing_toggle`), ② DB 해제/종료 후 Redis 고아 토글 잔존(`disabled_orphan_toggle`), ③ Redis 재시작으로 인한 활성 토글 유실(`restored_missing_toggle`)의 3가지 불일치 시나리오를 멱등 복구할 수 있게 준비했습니다.
   - 기존 `HEALING_LAB`(`backend/api/healing/executor.py`, `/api/v1/admin/operations/runs`) 시연 코드는 수정 없이 그대로 보존했습니다.

---

## 2. 변경 및 추가 파일 목록

| 구분 | 경로 | 변경 내용 요약 |
|---|---|---|
| 수정 | `backend/api/healing/metrics.py` | `timed("upstream")` 성공/실패 기록, `queue_depth_max`·R2 `rejections` 집계, `classify_upstream_status()` 3단계 판정 및 `detect()`/`collect()` 연결 |
| 수정 | `backend/api/healing/policy.py` | `W48RecoveryPolicy` 및 `parse_detection_threshold_ms()` 구현 (`w48-v1`, R2 허용·차단·예산 규칙) |
| 신규 | `backend/api/healing/r2_runtime.py` | Redis Lua 기반 `enable_r2_toggle`, `disable_r2_toggle`, `get_active_r2_toggle`, `reconcile_r2_with_db_state`, `R2DistributedGate` 구현 |
| 수정 | `backend/api/services/real_routes.py` | `RealRouteService`에 `r2_gate` 주입 지점 및 `direction == "return"` 구간의 `guard_return_route()`·`ROUTE_OVERLOADED`(503)·`ROUTE_QUEUE_TIMEOUT`(504) 매핑 연결 |
| 신규 | `backend/tests/healing/test_w49_w50_step1.py` | W49 3단계 판정, `W48RecoveryPolicy` + Agent 계약 호환, R2 토글 중복/충돌/만료/재조정, 다중 프로세스 동시성 실증, `HEALING_LAB` 보존 시험(총 17건) |
| 신규 | `Docs/Step 4/evidence/W49_W50_STEP1_R2_POLICY_RUNTIME_2026-12-15.md` | STEP 1 구현·정책 근거·검증 기록 문서 |

> **경계 준수 확인:** `backend/agents/*`(한다영 담당), `backend/api/services/healing.py` 및 `backend/api/repositories/healing.py`(권오현 담당), `backend/api/healing/executor.py`(`HEALING_LAB`)는 **0줄 수정**으로 보존했습니다.

---

## 3. 정책 및 임계값 설정 근거 (`upstream_status` & R2)

### 3-1. `upstream_status` 3단계 판정 기준 및 근거

기존 저장소 문서·실측·부하 도구 수치를 대조하여 임의 추정을 배제하고 보수적 3단계 구간을 설정했습니다.

- **관측 및 정책 근거:**
  - `Docs/Step 2/API_설계문서.md` §8-4 ①: TMAP 실측 평균 응답 **273ms**(처리 **314ms**, 4건), 어댑터 단건 타임아웃 TMAP **5,000ms**·카카오 **3,000ms**, 동기 응답 대기 `ROUTE_SYNC_WAIT_S = 3,000ms`.
  - `Docs/Step 4/evidence/auto-healing/diagnosis-recovery/W96_귀가_API_계측_2026-11-25.md`: 로컬 기준 시험용 공급원 기본 지연 **50ms**.
  - `Docs/Step 2/API_설계문서.md` §5-4 및 `backend/tests/api/test_healing_postgres.py`: 내부 과부하(A-2) 정상 공급원 기준 `upstream_p95_ms = 400ms`(전체 `p95_ms = 4,200~4,375ms`).
  - `backend/tests/load/w106_route_fault_probe.py`: 공급원 지연 장애(`upstream_delay`) 기본 주입값 **2,000ms**(`fault_delay_s = 2.0`).
  - `Docs/Step 4/evidence/auto-healing/healing-history/W48_복구정책_v1.md` §1: 귀가 완료 지연 과부하 감지 임계값 **3,000ms**(`30초 지속`, `표본 30개 이상`).

- **확정 판정 규칙 (`classify_upstream_status`, 기본 `threshold = 3000ms` 기준):**
  1. **`unknown` (근거 부족 시 강제 유지):**
     - 창 메타데이터에 `upstream_samples` 필드가 없는 경우(기존 레거시 창 포함)
     - 30초 구간 내 실제 외부 공급원 호출 표본 합계가 **`MIN_UPSTREAM_SAMPLES = 3`개 미만**인 경우(캐시·singleflight 공유 응답만 존재해 공급원 상태를 실측하지 못한 경우 포함)
     - 공급원 30초 원시 p95가 **정상 상한 초과 ~ 저하 하한 이하(`1,000ms < p95 <= 1,500ms`)** 또는 오류율이 **`0.2 <= error_rate < 0.5`** 인 모호 구간일 때 `normal`로 단정하지 않고 `unknown` 유지
  2. **`normal` (내부 조치 R2 허용 근거):**
     - 30초 원시 공급원 표본 `>= 3`개 **AND** 원시 `upstream_p95 <= min(1000ms, threshold / 3)`(환경변수 `ROUTE_UPSTREAM_NORMAL_P95_MS`로 재정의 가능) **AND** 공급원 오류율 `< 0.2`
  3. **`degraded` (외부 공급원 장애 분리):**
     - 30초 원시 공급원 표본 `>= 3`개 **AND** (원시 `upstream_p95 > min(1500ms, threshold / 2)` [환경변수 `ROUTE_UPSTREAM_DEGRADED_P95_MS`] **OR** 공급원 오류율 `>= 0.5`)

### 3-2. R2 (`bounded_queue_adjust`) 한도 근거

- `Docs/Step 2/API_설계문서.md` §8-4 ⑤·⑥ 기준표를 그대로 따릅니다.
  - `policy_version`: `"w48-v1"`
  - `max_minutes`: 기본 `5`분 (`RECOVERY_DEFAULT_MAX_MIN`), Redis 키 `policy:route:active` 안전 TTL = `max_minutes * 60 + 60`초(`360초`)
  - `queue_max`: 기본 `50` (`ROUTE_QUEUE_MAX`, 허용 조정 범위 `20~100`)
  - `max_concurrency`: 기본 `4` (`HEALING_R2_MAX_CONCURRENCY`, 허용 범위 `1~20`, `ROUTE_WORKER_CONCURRENCY=20` 상한 이내)
  - 대기열 초과 시 즉시 `503 ROUTE_OVERLOADED`(`retryable=True`, `Retry-After: 1`), 대기 시간 초과 시 `504 ROUTE_QUEUE_TIMEOUT`(`route_status="timed_out"`, `retryable=True`)

---

## 4. 테스트 실행 결과

### 4-1. STEP 1 신규 단위 및 다중 프로세스 통합 검증 (17 passed)

- **실행 명령:**
  ```powershell
  C:\final_project_3team\.venv\Scripts\python.exe -X utf8 -m pytest -p no:cacheprovider backend\tests\healing\test_w49_w50_step1.py -v
  ```
- **결과:** **17 passed** (실패 0)
- **주요 검증 항목:**
  - `test_w49_upstream_status_three_states_and_insufficient_evidence_unknown`: 레거시 창·표본 부족(`unknown`), 정상(`normal`), 고지연·고오류율(`degraded`), 모호 구간(`unknown`) 6가지 케이스 검증
  - `test_w49_aggregate_tracks_upstream_samples_errors_queue_depth_and_r2_rejections`: `queue_depth_max`, `upstream_errors`, R2 `503 ROUTE_OVERLOADED`의 `rejections` 분류 검증
  - `test_w48_recovery_policy_*` (10건): `live` 및 `unique_keys` 모의 사건 R2 허용, `unknown`/`degraded`/`route_upstream`/표본 미달/지속 미달/임계값 이하/`duplicate_keys`/고중복률 차단, 활성 조치·시도 소진 시 잔여 예산 `0`, `normalize_a18_policy` & `build_a19_select_payload` 호환 검증
  - `test_r2_toggle_idempotency_conflict_expiry_and_reconciliation`: 동일 `attempt_id` 중복 적용 방지, 상이 `attempt_id` 충돌 차단, 만료 즉시 무효화 및 안전 TTL 확인, Case A/B/C Redis↔DB 재조정 검증
  - `test_r2_inactive_and_redis_failure_preserve_baseline_return_route_behavior`: Redis 장애 시 Fail-open으로 기존 귀갓길 200 `ready` 정상 응답 유지 검증
  - `test_r2_queue_timeout_maps_to_timed_out_route_queue_timeout`: 대기열 타임아웃 시 `504 ROUTE_QUEUE_TIMEOUT` 매핑 검증
  - `test_r2_enforces_global_concurrency_and_queue_across_multiple_api_processes`: 루프백 일회용 Redis(`redis:7-alpine`, 종료 후 즉시 제거)에 연결된 **별도 OS 프로세스 2개(`ProcessPoolExecutor`)** 에서 독립 `RealRouteService`가 동시에 총 8건 고유 요청을 처리할 때 **프로세스 합산 최대 동시 공급원 실행 수 `peak_active <= 2` 강제**, 초과분 `503 ROUTE_OVERLOADED` 거절, 토글 해제 직후 동시성 제한 해제(`peak > 2`, 6/6 전량 `ready`) 실증
  - `test_healing_lab_operations_demo_remains_intact`: `/api/v1/admin/operations/runs` A2 시연 흐름 정상 완료 확인

### 4-2. 기존 귀갓길·Auto-Healing·Agent 단위 회귀 테스트 (446 passed)

- **실행 명령:**
  ```powershell
  C:\final_project_3team\.venv\Scripts\python.exe -X utf8 -m pytest -p no:cacheprovider `
    backend\tests\api\test_route_metrics.py `
    backend\tests\api\test_healing.py `
    backend\tests\api\test_step2_routes.py `
    backend\tests\routes `
    backend\tests\agents\test_a19_plan.py `
    backend\tests\agents\test_diagnosis_a1_a2_evidence.py `
    backend\tests\agents\test_diagnosis_impact_scope.py `
    backend\tests\agents\test_diagnosis_record.py `
    backend\tests\agents\test_healing_contract.py `
    backend\tests\agents\test_healing_flow.py `
    backend\tests\agents\test_healing_handoff.py `
    backend\tests\agents\test_healing_input.py `
    backend\tests\agents\test_healing_model.py `
    backend\tests\agents\test_healing_service_adapter.py `
    backend\tests\agents\test_healing_worker_adapter.py `
    backend\tests\load\test_w106_route_fault_probe.py `
    backend\tests\test_w96_internal_probe.py -q
  ```
- **결과:** **446 passed, 9 skipped** (`TEST_DB_URL` 조건부 DB 전용 시험 9건 skip, 실패 0)

---

## 5. 미해결 사항 및 선행 의존성

1. **사건 원자적 선점 함수 (`claim_incident_for_agent(worker_id)`) — 권오현 담당 선행 의존성**
   - 다중 워커 환경에서 사건 중복 선점 방지, 선점 만료 후 재선점, 만료된 선점자의 후속 제출 차단을 담당하는 서버 함수가 병합되어야 전용 Worker가 안전하게 사건을 가져올 수 있습니다.
2. **`healing_service` 기본 정책 전환 시점 조율**
   - 현재 `backend/api/services/healing.py`의 전역 `healing_service`는 권오현 담당 파일과의 무충돌 및 기존 모의 A-2 DB 시험 호환을 위해 `MockA2Policy()` 상태를 그대로 유지했습니다. STEP 2 통합 시점에 권오현님과 협의하여 `W48RecoveryPolicy()`로 주입 전환합니다.
3. **재검증 판정기(`backend/api/healing/validation.py`) 및 전용 Worker(`healing_worker.py`) 미구현**
   - 이번 승인 범위(STEP 1) 원칙에 따라 R6(`safe_degrade`) 런타임 전환과 전용 Worker 최종 루프 통합은 제외했습니다.
4. **033~035 마이그레이션 체크섬 사전 점검**
   - 공용/통합 DB 검증 전 `033` 기존 적용본과의 파일 해시(`migration_meta.schema_migrations`) 일치 여부 확인이 계속 유효한 사전 점검 항목으로 남아 있습니다.

---

## 6. 다음 STEP (STEP 2~3) 진행 계획

- **STEP 2 (재검증 판정기 및 전용 Auto-Healing Worker R2 루프 연결):**
  1. `backend/api/healing/validation.py`에 조치 후(`after_action` / `live`) 동등 부하 재측정 비교(`improved` / `no_effect` / `worse` 및 `time_limit`) 순수 판정 함수 구현.
  2. 권오현님의 `claim_incident_for_agent(worker_id)` 병합 후 전용 Worker에서 `사건 선점 → prepare_healing_job(Agent 실행 기록) → record_diagnosis(진단 저장 성공 필수 게이트) → submit_agent_plan(선점권 유효 시에만 A19 제출) → claim_reservation → enable_r2_toggle → record_application → 재검증 → record_validation / disable_r2_toggle(record_rollback) → close_incident` 전체 파이프라인 연결.
  3. Worker 부팅·주기 루프에 `reconcile_r2_with_db_state()`를 연결해 크래시 후 재시작 복구 자동화.
- **STEP 3 (격리 PostgreSQL + Redis 통합 E2E 검증):**
  - 일회용 격리 PostgreSQL(001~035 적용) + 로컬 Redis 환경에서 외부 API/실제 LLM 호출 없이 **R2 과부하 감지 → 진단·계획 자동 제출 → Redis R2 토글 활성화 및 동시성 제한 → 지표 회복 재검증 → 원복/종료** 전 구간 완주 시험 수행.
