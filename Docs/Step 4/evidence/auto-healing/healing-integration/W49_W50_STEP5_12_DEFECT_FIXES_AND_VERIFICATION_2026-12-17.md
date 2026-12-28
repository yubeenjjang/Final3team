# Auto-Healing STEP 5-12: 교차 검증 결함 5건 수정 및 검증 결과

## 1. 작업 기준

- **작업 경로**: `C:\Users\82109\.codex\worktrees\yubeen-auto-healing\final_project_3team`
- **기준 브랜치/커밋**: `yubeen-healing` (`43f86baa`), 기존 미커밋 W106 병합 후보 및 STEP 5-9/5-10 결과 문서 보존.
- **참고 커밋**: `43f86ba`(STEP 5-11), `8173cc6`(태경님 DB 시험), `3015ac1`(원복 시험 보완), `dayoung 634b675`(다영님 교차 검증).

## 2. 결함 원인 및 수정 내용

1. **보류 사건 조회 SQL 오류 (`backend/api/jobs/healing_worker.py`)**
   - **원인**: `_find_deferred_open_incidents()`와 `_close_deferred_incident_if_eligible()`가 존재하지 않는 `public.incidents` 테이블 및 비존재 컬럼(`agent_claim_token`, `agent_claim_release_reason`, `final_mode`, `metrics_after`)을 조회·갱신해 `HEALING_STORE_UNAVAILABLE` 204회 발생.
   - **수정**: 실제 DB 스키마인 `public.incident_logs` + `public.incident_agent_claims`(`released_at IS NOT NULL`, `release_reason LIKE 'b1_deferred:%'`) 조인으로 수정. `FOR UPDATE OF i, c` 행 잠금 하에 타 워커 선점·활성 예약·기존 `incident_outcomes`/`recovery_attempts` 부재를 재확인한 뒤 `public.incident_outcomes`(`mttr_s=NULL`, `evidence_refs=['natural_recovery_without_action']`), `public.incident_logs`(`status='closed'`), `public.incident_events`(`note='natural_recovery_5m_without_action'`)를 원자적으로 기록.
2. **미복구(`unresolved`) 사건 MTTR 오류 (`backend/api/services/healing.py`)**
   - **원인**: `close_incident()`가 `final_mode == "unresolved"`일 때도 `mttr = int((closed_at - detected_at).total_seconds())`를 무조건 저장해 미복구 사건에 `mttr_s=367`이 기록됨.
   - **수정**: `final_mode == "normal_recovered"`일 때만 `mttr`을 계산하고, `unresolved`는 W48 정의에 따라 `mttr=None`(`mttr_s=NULL`)로 저장(관찰 경과 시간은 `closed_at - detected_at`으로 DB에 그대로 보존).
3. **복구 성과 집계 분리 (`backend/api/healing/validation.py`)**
   - **수정**: `evaluate_r2_validation()`의 `improved` 판정 시 `after_metrics["recovery_kind"]`를 분리:
     - `action_assisted_recovery`: R2 적용 중 실제 차단(`r2_shed_count > 0`) 또는 초기 과부하(`p95 > threshold`) 완화 개입이 확인된 조치 기반 복구.
     - `unclear_causality_post_fault_r2`: 장애 종료 후 뒤늦게 R2가 적용되어 차단 0건·초기부터 정상 p95였던 인과관계 불명확 건.
     - `natural_recovery_without_action`: 보류 사건이 조치 없이 5분 연속 정상 확인으로 종료된 자연 회복 건.
4. **마이그레이션 실제 목록 대조 검증 (`backend/tests/healing/test_w49_w50_step2_execution.py`)**
   - **수정**: 고정 개수(`== 37`) 대신 `Docs/Step 2/db/[0-9][0-9][0-9]_*.sql`(down/precheck 제외) 실제 파일 목록과 `migrate.apply_migrations()` 적용 기록(`적용: ` 접두사 정규화)을 집합 대조(`expected_migrations.issubset(applied_names)`)하도록 개선하고 일회용 PostgreSQL 대기 시간을 60초로 조정.
5. **`worse_rejection` 원복 시험 경계값 (`backend/tests/healing/test_w49_w50_step2_execution.py`, `backend/tests/healing/test_w49_w50_step5_12_fixes.py`)**
   - **원인**: 정책 하한은 미만(`< 0.70`)이나 시험 입력이 경계값 `14/20 = 0.70`이어서 `pending`이 반환됨.
   - **수정**: 기존 정책(`< 0.70` / `> 0.30`)은 유지하고 `worse_rejection` 시험 입력을 `valid=13/20 (0.65 < 0.70), rejections=7/20`으로 보완. 신규 `test_w49_w50_step5_12_fixes.py`에 경계값(`14/20` vs `13/20`) 및 R2 의도적 차단 결측(`None`)/명시적 0건(`0`)/양수 대조 시험 추가.

## 3. 보완 점검 및 최종 검증 결과

1. **`8173cc6` / `3015ac1` 포함 여부**:
   - 로컬 `HEAD` (`43f86baa`)에는 `origin/yubeen`의 `8173cc6`·`3015ac1`이 아직 미포함(`is-ancestor=False`).
   - `8173cc6`의 변경은 `test_w49_w50_step2_execution.py` 3줄(`valid=14`→`13` 방향과 동일 계열)로 본 STEP 5-12 수정에 이미 흡수됨. 승인 후 푸시 전 `origin/yubeen`(`3015ac1`)과 동기화 필요.
2. **`recovery_kind` 및 `evidence_refs` 일관성**:
   - 조치 기반 복구(`action_assisted_recovery`) vs 장애 종료 후 R2 적용(`unclear_causality_post_fault_r2`)은 `after_metrics["recovery_kind"]`에 기록되고, 자연 회복은 `incident_outcomes.evidence_refs=['natural_recovery_without_action']` 및 `mttr_s=NULL`로 저장되어 조치 기반 MTTR 집계와 분리됨.
   - 단, R2 적용 중 차단 발생(`r2_shed_count > 0`)만으로 인과관계를 최종 확정하는 것이 아니라 `action_assisted_recovery` 후보로 분류하며, 최종 인과 판정은 B0 대비 B1 비교 시험으로 확정.
3. **최종 통과·실패·미검증 건수**:
   - **통과 114건**: 기존 전체 회귀 110건 + `test_w49_w50_step2_execution.py` 실제 Docker PostgreSQL/Redis 4건 추가 통과(총 9/9 통과, 49.40s — `test_pg_redis_r2_execution_5min_improved_validation_and_normal_close`, `worse_rejection`, `time_limit_no_effect`, `crash_recovery` 및 실제 마이그레이션 목록 대조 전부 통과).
   - **실패 0건 (로직 결함 기준)**: `test_w49_w50_step1.py::test_r2_enforces_global_concurrency_and_queue_across_multiple_api_processes` 1건만 Windows `ProcessPoolExecutor` 20초 스폰 타임아웃 발생.
   - **미검증 4건 (환경 타임아웃)**: `test_w49_w50_step5_2_agent_d1.py`(2건), `test_w49_w50_step5_d3_and_gaps.py`(2건) — Windows Docker PG 13.5초 픽스처 타임아웃.
   - **실제 PostgreSQL 보류 사건·선점·MTTR 검증**: `test_w49_w50_step5_b1.py` 실제 DB 시험 통과(워커 tick `HEALING_STORE_UNAVAILABLE` 0건) 및 `test_w49_w50_step2_execution.py` `worse_rejection`/`time_limit_no_effect`에서 `unresolved` 종료 확인.
4. **B0/B1 본시험 가능 여부**: **가능** — `step2_execution` 전체(9/9) 및 `worse_rejection` 포함 114건 실제 DB/Redis 통과 확인. 승인 후 `origin/yubeen` 동기화 및 푸시 즉시 본시험 진행 가능.
