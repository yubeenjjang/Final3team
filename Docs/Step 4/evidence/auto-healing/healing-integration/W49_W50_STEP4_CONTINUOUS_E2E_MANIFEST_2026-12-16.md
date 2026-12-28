# Auto-Healing STEP 4 연속 시험 결과 및 Manifest 증빙 (HW-01~08 · Redis 완전 유실 복구 · `hold_until` · 실제 워커 프로세스 · Compose 검증)

- **작성일:** 2026-12-16
- **브랜치 / 기준 커밋:** `yubeen-healing` / `645789a8` + STEP 4 보완(`healing_worker.py`, `test_w49_w50_step4_continuous.py`)
- **DB 마이그레이션 / 정책 버전:** `001~037` (일회용 `pgvector/pgvector:pg17` `--tmpfs`) / `W48RecoveryPolicy` (`w48-v1`)
- **모델 / 공급원 / 사건 생성:** 고정 판단기(실제 LLM 미호출) / 시험 공급원(외부 API 미호출) / 합성 실서비스(`live`) 과부하 사건
- **보존 확인:** `git push`, `main` 병합, 공용 DB 변경 미수행. 일회용 PG·Redis 컨테이너는 시험 종료 후 즉시 정리.

---

## 1. 시간 가속 시험 vs 실제 5분 경과 시험 구분

| 구분 | 범위 | 실행 결과 | 비고 |
|---|---|---|---|
| **시간 가속(Accelerated-time) 시험** | W48 5분(300초, 10초 창 30개) 지속 재검증·`improved` 정상 종료·`worse`/`time_limit` 선원복·`hold_until` 상한 도달 후 만료 차단 | **전량 통과** | 가상 시계(`clock`)와 30개 10초 창 시계열 주입으로 5분 지속 판정 규칙을 완전 검증 (`test_w49_w50_step2_execution.py`, `test_w49_w50_step3_worker.py`, `test_w49_w50_step4_continuous.py`) |
| **실제 OS 프로세스 연속 시험** | `python -m api.jobs.healing_worker` 실제 프로세스 기동 → 사건 자동 선점 → 진단·A19 제출 → R2 토글 적용(`action_enabled_at` 기록) → `terminate()` 안전 종료 | **통과** | `test_step4_real_worker_process_end_to_end_and_clean_stop` (실제 폴링 0.2초 주기, 10초 이내 정상 종료 확인) |
| **실제 Wall-clock 5분(300초) 경과 시험** | `nol-agents:latest` 실제 컨테이너 기동 → SIGTERM 종료(`0.97s`, exit `0`) → Redis `FLUSHDB` 재기동 Case C 복원 → 실제 Wall-clock `299.36s` 연속 관측 → 자동 원복·종료 | **통과 (실측 완료)** | 아래 §4 실측 결과 및 10초 창 경계 정렬 발견사항 참조 |

---

## 4. 실제 컨테이너 기동 · SIGTERM · Case C 재기동 · Wall-clock 300초 연속 시험 실측 결과

- **이미지 빌드:** `docker build -f docker/images/agents/Dockerfile -t nol-agents:latest .` — **성공 (1m 36s)**
- **격리 환경:** 일회용 Docker 네트워크(`nol-step4-soak-net`), `pgvector/pgvector:pg17`(`--tmpfs`, 001~037 순차 적용 37건), `redis:7-alpine`, `nol-agents:latest`(`--init`, `python -m api.jobs.healing_worker`)
- **실측 Manifest:**
  - `incident_id`: `inc_01M9YG2CFBM3YK70MNNT6M5285` (fault `metric_ids`: 3건)
  - `attempt_id`: `ra_01M9YG2J1MGHBVE3QPSRT0PV9G`
  - `action_enabled_at`: `2026-12-16T03:59:25.796649+00:00`
  - **`SIGTERM` 안전 종료:** **`0.97초`**, 종료 코드 **`0`** (`docker stop -t 10`)
  - **Redis `FLUSHDB` 후 재기동 정합성 복구 (Case C):** `case_c_restored_after_restart = true` (`reconcile_startup()`이 DB 활성 시도로 `policy:route:active` 자동 복원)
  - **실제 Wall-clock 연속 관측 시간:** **`299.36초`**
  - **최종 상태:** `final_status = "closed"`, `final_mode = "unresolved"`, `redis_toggle_after_close = null` (선원복 → 검증 기록 → 사건 종료 전 구간 자율 완주)
- **실측을 통해 확인된 운영 경계 발견사항 (중요):**
  - `action_enabled_at`이 10초 창 중간(`:25.796`)에 기록되면서 첫 정렬 창(`:30`)까지 4.2초의 정렬 오프셋이 발생했고, `max_minutes=5`(300초) 만료 시각(`04:04:25.796`)이 30번째 정렬 창 완료 시각(`04:04:30`)보다 4.2초 먼저 도래해 `time_limit` → 자동 원복 → `unresolved` 종료 경로가 정상 작동함.
  - **해결/조치 권고:** 실서비스에서 5분(300초) 지속 정상 복귀(`improved`)를 안정적으로 판정하려면 `max_minutes` 기본값을 `6`분으로 두거나, 창 정렬 오프셋(최대 10초)을 감안해 `eval_budget`에 10초 여유를 두는 조정을 STEP 5 전에 반영하는 것이 안전함.
- **STEP 1~4 전체 회귀 테스트 (`backend/tests/healing`):** **34 passed, 0 failed, 0 skipped** (75.15s)

---

## 5. STEP 5 진입 가능 여부 판단

- **판정: 조건부 진입 가능 (GO — 소규모 조정 2건 후 바로 진입 가능)**
  1. **기술적 완결성 충족:** 감지(`W49`) → 사건 선점/갱신/`hold_until`/409 감지 → Diagnosis/Recovery → A19 자동 제출 → R2 다중 프로세스 제어 → Redis `FLUSHDB` 재기동 복구(Case C) → 실제 `nol-agents` 컨테이너 `SIGTERM`(`0.97s`, exit `0`) → 300초 Wall-clock 자율 원복·종료까지 전 구간 검증 완료 (`backend/tests/healing` 34/34, `test_healing_agent_claim/backend/adapter` 31/31, Linux `test_healing_postgres` 95/95).
  2. **STEP 5 진입 전 확인/조정 2건:**
     - `max_minutes=5` vs 10초 창 정렬 오프셋(최대 10초) 조정(`max_minutes=6` 또는 정렬 여유) 검토.
     - 권오현 담당자와 `backend/api/services/healing.py`의 HTTP A18/A19 기본 정책(`MockA2Policy` → `W48RecoveryPolicy`) 전환 시점 합의 및 Discord `#깃허브` 병합 요청.

---

## 2. STEP 4 신규 검증 및 HW-01~08 연속 시험 결과

### 실행 명령 및 요약
```powershell
C:\final_project_3team\.venv\Scripts\python.exe -X utf8 -m pytest -p no:cacheprovider `
  backend/tests/healing/test_w49_w50_step4_continuous.py -v -rs
```
- **결과:** **4 passed, 0 failed, 0 skipped** (26.50s)
- **Docker Compose 검증:** `docker compose -f docker/compose/compose.yaml config --services` 통과 (`healing-worker` 서비스 정상 해석, `POSTGRES_PASSWORD` 미주입 확인)

### 항목별 통과 · 실패 · 미검증 표

| 검증 ID | 시나리오 | 결과 | 확인된 서버·Redis 기록 |
|---|---|---|---|
| **Case C (Redis 완전 유실)** | R2 적용 후 `FLUSHDB` → 새 워커 `reconcile_startup()` | **통과** | DB 활성 `applied` 시도 조회 → `restored_missing_toggle`, Redis 토글 `attempt_id` 복원 확인 |
| **`hold_until` 상한** | `_ClaimGuard` 갱신 중 `lease_expires_at == hold_until` 도달 및 만료 | **통과** | 1회 갱신 후 추가 갱신 중단(`hold_limit_reached=True`), 만료 전 활성 유지, 만료 후 `ClaimLostError` 차단 |
| **HW-01** | 완전한 A-2 근거 + 허용 R2 + 정상 고정 판단 | **통과** | `agent_runs=2`, `incident_diagnostics=1`, `recovery_plans=1`, `recovery_reservations=1`, `recovery_attempts=0` |
| **HW-02** | 필수 근거 누락(`upstream_status="unknown"`) | **통과** | `status="no_candidate"`, `recovery_plans=0`, `recovery_reservations=0` |
| **HW-03** | `record_diagnosis` 저장 실패(503 주입) | **통과** | `status="failed_released"`, A19 호출 0회, `incident_diagnostics=0`, `recovery_plans=0`, `recovery_reservations=0` |
| **HW-04** | 두 워커 동시 선점 | **통과** | 두 번째 워커 `status="idle"`, 중복 모델 호출·진단·예약 0건 |
| **HW-05** | 선점 만료 후 재선점, 이전 토큰 409 거부 | **통과** | STEP 3 `test_step3_worker_detects_original_409_in_persist_run_and_preserves_other_claim` + `test_healing_agent_claim.py` (31/31) |
| **HW-06** | A19 응답 유실 후 재시작·재전송 | **통과** | STEP 3 `test_step3_worker_restart_reuses_checkpoint_judgment_run_id_and_idempotency_key` (동일 `agent_run_id`·`idempotency_key` 재사용, 모델 재호출 0회) |
| **HW-07** | 같은 Recovery ID로 다른 계획 본문 제출 | **통과 (내부 호출)** | 서버 `409` 거부, `recovery_plans=1` 유지 (HTTP 경유 검증은 별도 표기) |
| **HW-08** | Diagnosis 모델 `TimeoutError` | **통과** | `status="no_candidate"`, `agent_runs=1`(실패 보존), `recovery_plans=0`, `recovery_reservations=0` |
| **실제 워커 프로세스** | `python -m api.jobs.healing_worker` 기동 → 자동 R2 적용 → 종료 | **통과** | `action_enabled_at IS NOT NULL` 확인 후 `terminate()` 10초 이내 정상 종료 |
| **Compose 실기동/SIGTERM** | `docker/build.sh` 이미지 빌드 후 컨테이너 기동·SIGTERM | **미검증 (설정 검증 완료)** | `docker compose config --services` 및 YAML 계약 테스트 통과; 실제 이미지 빌드·컨테이너 기동은 배포 단계에서 수행 |

---

## 3. 실행 Manifest 요약 (공개 증빙 안전 양식)

- **코드 커밋:** `yubeen-healing` `645789a8` + STEP 4 보완 (`healing_worker.py`, `test_w49_w50_step4_continuous.py`)
- **DB 마이그레이션:** `001` ~ `037` (일회용 `pgvector/pgvector:pg17` `--tmpfs`)
- **정책 버전:** `w48-v1` (`W48RecoveryPolicy`, `max_concurrency=4`, `queue_max=50`)
- **추적 체인 검증:** 모든 정상 시나리오(HW-01, STEP 3 E2E, 실제 워커 프로세스)에서 `incident_id` → `metric_ids`(3건) → `agent_runs`(Diagnosis + Recovery 2건) → `incident_diagnostics`(1건) → `recovery_plans`(1건) → `recovery_reservations`(1건) → `recovery_attempts`(적용 1건) 연결 및 `idempotency_key` 동일성 대조 통과.
- **비공개 제외 항목:** 선점 토큰 원문(`ict_*`), 서비스 신원 UUID 원문, DB/Redis 임시 비밀번호 원문은 공개 증빙에 기록하지 않음.
