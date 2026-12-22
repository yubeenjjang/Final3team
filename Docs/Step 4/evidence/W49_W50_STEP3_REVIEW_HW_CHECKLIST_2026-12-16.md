# Auto-Healing STEP 3 독립 검토 · 회귀 검증 · HW-01~08 충족 점검 및 STEP 4 연속 시험 계획

- **작성일:** 2026-12-16
- **브랜치 / 기준 커밋:** `yubeen-healing` / `e733c2ac` (`feat(healing): implement STEP 3 dedicated Healing Worker and Compose wiring`)
- **회귀 검증 결과:** `backend/tests/healing` **30 passed, 0 failed, 0 skipped** (44.67s, STEP 1 17건 + STEP 2 9건 + STEP 3 4건, 일회용 PG `001~037` + 일회용 Redis 7)
- **보존 확인:** `push`, `main` 병합, 공용 DB 변경, 실제 외부 API/LLM 호출 미수행.

---

## 1. 독립 검토 결과 (5개 핵심 영역)

| 영역 | 점검 결과 | 확인된 강점 | STEP 4 보완 권고사항 |
|---|---|---|---|
| **선점 (Claiming)** | **적합** | `claim_incident_for_agent` → `_ClaimGuard` 갱신 → `persist_run` 원래 `409` 직접 감지(`exc.status == 409`) → 타 워커 선점 미해제(`release_incident_claim` 호출 금지) 구현 및 검증 완료 | 워커 레벨에서 `lease_expires_at == hold_until` 도달 시 갱신 중단 후 실제 만료 차단 동작을 직접 검증하는 단위/통합 테스트 추가 |
| **멱등성 (Idempotency)** | **적합** | `deterministic_idempotency_key(incident_id, recovery_agent_run_id)` + `WorkerCheckpointStore`로 재시도·재시작 시 동일 `agent_run_id`·`body`·`idempotency_key` 유지 검증 완료 | Redis 장애와 프로세스 재시작이 동시에 겹칠 경우 인메모리 체크포인트가 유실되므로, 필요 시 DB `agent_runs` 조회 기반 2차 복원 검토 |
| **재시작 (Restart)** | **적합 (보완 1건)** | `reconcile_startup()`으로 Redis 활성 토글과 DB 상태 정합성 복구 및 Redis 체크포인트 기반 모델 재호출 0회 확인 | Redis가 완전히 비워진 상태에서 DB에 `applied` 시도가 남아 있는 경우(Case C)까지 부팅 시 자동 복구하려면 `reconcile_startup()`에 DB 활성 시도 조회 보강 필요 |
| **정책 주입 (W48 Policy)** | **적합** | `W48HealingServiceFacade`가 `backend/api/services/healing.py` 무수정으로 A18/A19/예약 선점에 `W48RecoveryPolicy` 주입, 기존 `MockA2Policy` 시험 100% 보존 | `api` 컨테이너의 HTTP A18/A19 관리자 엔드포인트 정책 전환은 권오현 담당자와 협의 후 별도 반영 |
| **Compose 기동 안전성** | **적합** | `nol-healing-worker`에 `init: true`, `restart: unless-stopped`, `*db-app`(`POSTGRES_PASSWORD` 미주입), `REDIS_URL`, `depends_on: [api, redis]` 안전 연결 확인 | STEP 4에서 `docker/build.sh`로 `nol-agents` 이미지 빌드 후 실제 컨테이너 기동·SIGTERM 정상 종료(10초 이내) 확인 |

---

## 2. HW-01 ~ HW-08 검증 충족 여부 점검

기준 문서: `Docs/Step 4/evidence/Healing_Worker_연속시험_준비.md`

| ID | 시험 항목 | 현재 상태 | 근거 테스트 / 비고 |
|---|---|---|---|
| **HW-01** | 완전한 A-2 근거, 허용 R2, 정상 고정 판단 → A19 제출 | **충족** | `test_step3_e2e_worker_claim_submit_execute_validate_and_close`, `test_healing_agent_backend.py` |
| **HW-02** | 필수 근거 누락 또는 금지 R1 → 보류·거부, 계획/예약 0건 | **부분 충족** | 정책 거부는 `test_w49_w50_step1.py`(10건)·`test_healing_worker_adapter.py` 통과. 전용 Worker 경유 직접 시험은 STEP 4 포함 |
| **HW-03** | 실행 기록 또는 진단 저장 실패 → A19 호출 0회 | **부분 충족** | `test_healing_agent_backend.py` 통과. 전용 Worker 경유 `record_diagnosis` 예외 주입 시험은 STEP 4 포함 |
| **HW-04** | 두 워커 동시 선점 → 유효 선점자만 처리, 중복 호출 0건 | **충족** | `test_step3_e2e_worker_claim_submit_execute_validate_and_close`(2nd worker `idle`), `test_healing_agent_claim.py` |
| **HW-05** | 선점 만료 후 재선점, 이전 토큰 409 거부·타 워커 선점 보존 | **충족** | `test_step3_worker_detects_original_409_in_persist_run_and_preserves_other_claim`, `test_healing_agent_claim.py` (`d9f5cc84` 신규 3건 포함) |
| **HW-06** | A19 응답 유실 후 동일 결정·본문·키 재전송 → 단일 예약·적용 | **충족** | `test_step3_worker_restart_reuses_checkpoint_judgment_run_id_and_idempotency_key`, `test_w49_w50_step2_execution.py` |
| **HW-07** | 같은 키 다른 본문 / 같은 Recovery ID 다른 계획 거부 | **충족 (내부 호출)** | `test_healing_agent_backend.py`, `test_healing_postgres.py`(Linux 95/95 통과). HTTP 경유 검증은 STEP 4 별도 표기 |
| **HW-08** | 모델 타임아웃·형식 오류 → 실패 보존, 제출 0건 | **부분 충족** | `test_healing_worker_adapter.py`, `test_healing_b1_fallback.py` 통과. 전용 Worker 경유 직접 시험은 STEP 4 포함 |

---

## 3. STEP 4 실제 워커 연속 시험 계획 (HW-01~08 완주 + Compose 기동 검증)

1. **보완 사항 반영 (소규모 하드닝)**
   - `AutoHealingWorker.reconcile_startup()`에 DB 활성 `applied` 시도 조회를 추가해 Redis 완전 유실 후 재기동(Case C)까지 자동 복구.
   - `_ClaimGuard`의 `lease_expires_at == hold_until` 도달 후 갱신 중단 및 실제 만료 차단을 워커 레벨 테스트로 추가.
2. **HW-01 ~ HW-08 전용 Worker 연속 실행 스위트 작성 및 증빙 (Manifest 생성)**
   - 일회용 PostgreSQL 17(`001~037`) + 일회용 Redis 7 환경에서 **HW-01~08 전 항목을 전용 `AutoHealingWorker` 경로로 연속 실행**하고, `Healing_Worker_연속시험_준비.md` 양식에 맞춰 사건 ID → `metric_ids` → `agent_run_id` → 진단 → `plan_id` → `attempt_id` 추적 Manifest를 기록(토큰·UUID·비밀값 원문 제외).
   - HW-02(근거 누락/금지 R1), HW-03(진단 저장 실패), HW-08(모델 타임아웃/형식 오류)의 전용 Worker 경유 자동 제출 0건 확인.
3. **실제 Docker Compose (`nol-healing-worker`) 기동 · 종료 · 로그 검증**
   - 격리 Compose 환경에서 `nol-db` → `nol-migrate` → `nol-role-passwords` → `nol-redis` → `nol-api` → `nol-healing-worker` 순차 기동, `SIGTERM` 정상 종료 및 재기동 정합성 복구 확인.
4. **팀 병합 전 최종 체크**
   - 권오현 담당자와 `backend/api/services/healing.py`의 HTTP A18/A19 기본 정책 전환 시점 확정 후 Discord `#깃허브` 병합 요청 준비.
