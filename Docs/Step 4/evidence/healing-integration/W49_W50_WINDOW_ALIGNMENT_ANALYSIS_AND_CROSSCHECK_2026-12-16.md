# W48 5분 재검증 창 정렬 오프셋 분석 및 STEP 1~4 Codex 독립 교차 검증 목록

- **작성일:** 2026-12-16
- **브랜치 / 기준 커밋:** `yubeen-healing` / `0123b745`
- **상태:** 정책 코드 무수정(승인 대기). 아래 분석 및 권장안 승인 후에만 정책·실행기 코드를 수정합니다.

---

## 1. 문제 원인 분석 (실제 300초 컨테이너 시험에서 발견)

- `RouteMetricInput`은 모든 10초 지표 창이 **10초 경계(`:00, :10, :20, ...`)** 에서 시작하도록 강제하며, `record_validation`은 `window_at >= action_enabled_at` 및 `window_at + 10s <= validated_at` 조건을 검증합니다.
- 실서비스에서 `action_enabled_at`이 10초 경계 중간(예: `03:59:25.796`)에 기록되면:
  1. 첫 유효 관측 창은 다음 10초 경계(`03:59:30`)부터 시작해 **최대 `9.999초`의 창 정렬 오프셋**이 발생합니다.
  2. 5분 연속 정상 복귀 기준(**연속 10초 창 30개 = 300초**)이 완료되는 시각은 `04:04:30`이며, 워커 폴링·수집 지연(`1~5초`)까지 포함하면 실제 판정 가능 시각은 **`enabled_at + 301~315초`** 가 됩니다.
- 현재 `action_expires_at = enabled_at + max_minutes(5분 = 300초)`에서는 `enabled_at`이 정확히 `:00.000`에 떨어지지 않는 거의 모든 실서비스 케이스에서 30번째 창이 닫히기 전에 `time_limit`가 먼저 도래해 `no_effect` → `unresolved`로 원복됩니다.

---

## 2. 해결 방안 비교 (5분 연속 정상 복귀 기준 `300초` 유지)

| 비교 항목 | 방안 A: `max_minutes` 5분 → 6분 변경 | 방안 B (권장): `max_minutes=5분` 유지 + 10초 창 정렬·수집 여유 반영 |
|---|---|---|
| **5분 연속 정상 복귀 기준** | 유지 (`RECOVERY_SUSTAIN_SECONDS = 300s`, 30개 창) | 유지 (`RECOVERY_SUSTAIN_SECONDS = 300s`, 30개 창) |
| **W48 정책·설계서 계약 영향** | `API_설계문서.md` §8-4 ⑤·⑥(`RECOVERY_DEFAULT_MAX_MIN = 5`, `POLICY_ACTIVE_TTL = 360s`) 및 기존 A18/A19 계약 테스트 기대값 수정 필요 | **`max_minutes = 5`, `POLICY_ACTIVE_TTL = 360s` 계약 100% 보존** |
| **안전 제한 영향 (`no_effect` 시 원복 지연)** | 미회복 조치 유지 시간 60초 증가 (최대 360초, 안전 TTL 420초) | 최대 **15~20초**만 증가 (`ceil_10s(enabled_at) + 300s + 10s` ≤ `enabled_at + 320s`), 기존 Redis 안전 TTL(`360s`) 내부에 완전히 포함 |
| **구현 범위** | `policy.py` 상수 및 관련 테스트 기대값 수정 | `r2_runtime.py`(`expires_at`) + `r2_execution.py`(`action_expires_at` / `eval_budget_s`)에 동일한 정렬 여유 계산 함수 공유 |
| **리스크** | 불필요한 1분 연장 및 문서·계약 불일치 | `r2_runtime.py`와 `r2_execution.py`의 만료 시각 계산이 반드시 동일 함수를 쓰도록 통일 필요 |

### 권장안: **방안 B**
- `W48RecoveryPolicy`의 `max_minutes = 5` 및 `POLICY_ACTIVE_TTL = max_minutes * 60 + 60`(360초) 안전 제한을 그대로 유지하면서, 조치 만료·재검증 예산 시각을 `ceil_to_10s(enabled_at) + timedelta(minutes=max_minutes) + timedelta(seconds=10)`(수집·폴링 여유 10초, 총 `enabled_at + 310~320초`, 안전 TTL `360초` 대비 최소 40초 마진)으로 정렬합니다.

### 승인 후 필요한 테스트 (4건)
1. `enabled_at`이 창 중간(`:25.796`)일 때 30개 연속 정상 창 수집 후 `time_limit` 없이 `improved` / `normal_recovered` 정상 종료 검증.
2. `enabled_at`이 창 중간(`:25.796`)이고 30번째 창 미충족 상태로 정렬 여유 초과 시 `time_limit` 선원복(`unresolved`) 검증.
3. `r2_runtime.py`의 `expires_at`과 Redis 안전 TTL(`360초`) 간 안전 마진(`>= 40초`) 및 `r2_execution.py`와의 시각 일치 검증.
4. `nol-agents:latest` 실제 컨테이너 Wall-clock 300초(+정렬 여유) 재실행으로 `final_mode = "normal_recovered"` 실측 확인.

---

## 3. STEP 1~4 전체 커밋 및 변경 파일 목록 (Codex 독립 교차 검증용)

### 커밋 목록 (`yubeen-healing`, `origin/main` `edcda31a` + `origin/dayoung` `d9f5cc84` 반영 포함)
1. `035aa911` `feat(healing): preserve STEP 1-2 R2 policy, runtime, validation, and execution`
2. `87b1760e` `Merge remote-tracking branch 'origin/main' into yubeen-healing`
3. `d7544ba3` `Merge commit 'd9f5cc84' into yubeen-healing`
4. `81cfb78d` `test(healing): verify STEP 2 on migrations 001-037 and record evidence`
5. `e733c2ac` `feat(healing): implement STEP 3 dedicated Healing Worker and Compose wiring`
6. `645789a8` `docs(healing): add STEP 3 independent review, HW-01-08 checklist, and STEP 4 plan`
7. `4c518bd5` `feat(healing): complete STEP 4 Case C reconcile, HW-01-08, and process tests`
8. `0123b745` `docs(healing): add STEP 4 container soak, SIGTERM, and 300s measured evidence`

### 변경·추가 파일 목록 (17개, `origin/main` 대비)
| 상태 | 경로 | 역할 |
|---|---|---|
| M | `backend/api/healing/metrics.py` | W49 `upstream_status` 3단계 판정, `queue_depth_max`·R2 `rejections` 집계 |
| M | `backend/api/healing/policy.py` | `W48RecoveryPolicy` (`w48-v1`) |
| A | `backend/api/healing/r2_runtime.py` | Redis Lua + ZSET 슬롯 임대 `R2DistributedGate`, 토글·Case A/B/C 재조정 |
| M | `backend/api/healing/validation.py` | W48 5분(300초) 지속 재검증 판정기 (`evaluate_r2_validation`) |
| A | `backend/api/healing/r2_execution.py` | `R2RecoveryCoordinator` (예약 선점·적용·재검증·선원복·종료) |
| A | `backend/api/jobs/healing_worker.py` | 전용 `AutoHealingWorker`, `W48HealingServiceFacade`, `WorkerCheckpointStore`, `_ClaimGuard` |
| M | `backend/api/services/real_routes.py` | `RealRouteService` 귀갓길 구간 `R2DistributedGate` 연결 |
| M | `docker/compose/compose.yaml` | `healing-worker` (`nol-healing-worker`) 서비스 추가 |
| A | `backend/tests/healing/test_w49_w50_step1.py` | STEP 1 단위 + 다중 프로세스 Redis 통합 시험 (17건) |
| A | `backend/tests/healing/test_w49_w50_step2_execution.py` | STEP 2 PG(`001~037`)+Redis 실행·재검증·선원복·복구 시험 (9건) |
| A | `backend/tests/healing/test_w49_w50_step3_worker.py` | STEP 3 전용 Worker E2E·409·재시작 체크포인트·Compose 시험 (4건) |
| A | `backend/tests/healing/test_w49_w50_step4_continuous.py` | STEP 4 Case C·`hold_until`·HW-01~08·실제 프로세스 시험 (4건) |
| A | `Docs/Step 4/evidence/W49_W50_STEP1_R2_POLICY_RUNTIME_2026-12-15.md` | STEP 1 검증 기록 |
| A | `Docs/Step 4/evidence/W49_W50_STEP2_VALIDATION_EXECUTION_2026-12-16.md` | STEP 2 검증 기록 |
| A | `Docs/Step 4/evidence/W49_W50_STEP3_HEALING_WORKER_2026-12-16.md` | STEP 3 검증 기록 (Linux `test_healing_postgres` 95/95 포함) |
| A | `Docs/Step 4/evidence/W49_W50_STEP3_REVIEW_HW_CHECKLIST_2026-12-16.md` | STEP 3 독립 검토 및 HW-01~08 점검 |
| A | `Docs/Step 4/evidence/W49_W50_STEP4_CONTINUOUS_E2E_MANIFEST_2026-12-16.md` | STEP 4 연속 시험 및 실제 컨테이너 300초 실측 Manifest |
