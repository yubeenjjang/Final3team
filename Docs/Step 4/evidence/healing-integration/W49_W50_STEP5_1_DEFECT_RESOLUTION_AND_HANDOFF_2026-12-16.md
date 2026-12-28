# Auto-Healing STEP 5-1 결함 분석 · D3/R1 보완 구현 및 팀원별 협의 정리

- **작성일:** 2026-12-16
- **기준 문서:** `Docs/Step 4/evidence/W49_W50_CODEX_INDEPENDENT_CROSSCHECK_2026-12-16.md`
- **브랜치 / 기준 커밋:** `yubeen-healing` / `0123b745` + STEP 5-1 D3/R1 보완
- **원격 `origin/main` 최신성 확인 (`R4`):** `git fetch origin main` 실행 결과 `HEAD..origin/main` **0건** (`edcda31a`와 완전 동기화 상태).
- **보존 확인:** 정책 코드(`policy.py`, `r2_runtime.py`, `r2_execution.py`, `validation.py`) 무수정, `push`·`main` 병합·공용 DB 변경·외부 API/실제 LLM 호출 미수행.

---

## 1. [D1] 정상 복귀 300초와 조치 최대 활성 시간 360초 분리 분석 (정책 코드 무수정)

### 정합성 분석 (정책 · TTL · DB · Redis)
- **핵심 분리 원칙:**
  - **정상 복귀 지속 기준 (`RECOVERY_SUSTAIN_SECONDS`):** **300초(연속 10초 창 30개)** 그대로 유지.
  - **조치 최대 활성 시간 (`stop_condition.max_minutes`):** **6분(360초)** 으로 분리하면, `action_enabled_at`이 10초 창 어느 시점에 기록되더라도 정렬 오프셋(최대 10초) + 수집·폴링 지연(1~5초)을 흡수하고 30개 완전 창을 안정적으로 관측할 수 있음.
- **레이어별 정합성 영향:**
  1. **정책 (`W48RecoveryPolicy`):** `DEFAULT_MAX_MINUTES = 6`으로 상향 시 `enable_r2_toggle`의 기존 `expires_at <= enabled_at + max_minutes` 불변식을 깨지 않고 그대로 유지 가능(Codex가 지적한 방안 B의 불변식 충돌 해소).
  2. **Redis 안전 TTL (`POLICY_ACTIVE_TTL`):** `max_minutes * 60 + 60` = **420초**(기존 360초 대비 +60초). 실행기 장애 시에도 7분 내 자동 만료 보장.
  3. **DB (`recovery_plans.stop_condition` / `recovery_attempts`):** 스키마 변경 0건 (`max_minutes`는 JSONB `stop_condition` 필드). `record_validation`의 `validated_at >= enabled_at` 계약과 100% 호환.
  4. **안전 제한 영향:** 미회복(`no_effect`) 시 조치 유지 상한이 5분 → 6분으로 1분 늘어나나, 악화(`worse`) 시에는 기존과 동일하게 최소 30초 관측 후 즉시 선원복되므로 악화 대응 지연은 없음.
- **결정 필요:** `API_설계문서.md` §8-4 ⑤·⑥(`RECOVERY_DEFAULT_MAX_MIN = 5`) 갱신 및 `max_minutes = 6` 채택 여부를 팀 합의 후 반영.

---

## 2. [D2] 실제 Diagnosis/Recovery 판단기 연결 경로 및 운영/시험 모드 분리 설계

### 현재 코드 경로 확인
- `backend/agents/healing_model.py`에 실제 구조화 모델 판단기(`_DIAGNOSIS_SCHEMA`, `_RECOVERY_SCHEMA`, `_DIAGNOSIS_INSTRUCTIONS`, `_RECOVERY_INSTRUCTIONS`)가 이미 구현되어 있음.
- 현재 `backend/api/jobs/healing_worker.py`의 `run_worker_forever()`는 환경변수 분기 없이 `_default_offline_judges()`를 고정 사용 중.

### 운영/시험 모드 분리 및 안전 보류 설계안
- 환경변수 `HEALING_JUDGE_MODE` 도입 (`mock` | `llm`, 기본값: 로컬/시험 `mock`, 운영 명시 설정 시 `llm`):
  - `mock` (시험/로컬 기본값): 유료 API 호출 없이 `_default_offline_judges()` 사용.
  - `llm` (운영 모드): `agents/healing_model.py`의 실제 Diagnosis/Recovery 판단기를 연결하고, `OPENAI_API_KEY` 미설정·타임아웃·형식 오류·`uncertain`/`defer` 반환 시 **자동 제출 0건(안전 보류)** 으로 Fail-closed 처리.
  - `docker/compose/compose.yaml`의 `healing-worker`에 `HEALING_JUDGE_MODE: ${HEALING_JUDGE_MODE:-mock}`, `OPENAI_API_KEY`, `OPENAI_MODEL` 전달(비밀값은 `.env`에서만 주입).

---

## 3. [D3] DB 기반 재시도 복원 구현 및 [R1~R4] 검증 공백 보완 결과

### 구현 내역 (스키마 · 공용 API 변경 0건)
- `backend/api/jobs/healing_worker.py`:
  - `_find_db_existing_plan(incident_id)` 추가: Redis 체크포인트가 유실(`FLUSHDB`/재기동)된 경우 `public.recovery_plans` + `public.recovery_reservations`를 조회해 이미 커밋된 계획·예약이 있으면 모델 재호출·중복 제출 없이 `status="already_submitted_in_db"`로 즉시 채택.
  - 서버의 `claim_incident_for_agent`가 이미 계획이 커밋된 사건을 재선점 후보에서 제외하는 1차 방어선 + 워커의 `_find_db_existing_plan` 2차 방어선 이중 보호 완성.

### 격리 PG(`001~037`) + Redis 검증 결과 (`backend/tests/healing/test_w49_w50_step5_d3_and_gaps.py`)
- **2 passed, 0 failed, 0 skipped** (20.11s)
  - `test_step5_d3_response_lost_redis_flush_and_worker_restart_prevents_duplicate_submit`: A19 서버 커밋 후 응답 유실 + Redis `FLUSHDB` + 워커 재시작 결합 장애 시 **모델 재호출 0회, 계획·예약 중복 0건**, 커밋된 예약은 R2 실행 루프가 정상 인계·적용 확인.
  - `test_step5_r1_multi_worker_case_c_reconcile_after_repeated_redis_flush`: Redis 반복 `FLUSHDB` 후 다중 워커 동시 `reconcile_startup()` 실행 시 단일 활성 토글로 멱등 복원 확인.

---

## 4. 팀원별 협의 사항 (승인 전 보류 항목)

| 담당자 | 협의 항목 | 내용 |
|---|---|---|
| **권오현** | **D1 (`max_minutes=6`) & R2 (HTTP 기본 정책)** | ① `API_설계문서.md` §8-4 ⑤·⑥ `RECOVERY_DEFAULT_MAX_MIN` 5→6분 조정 여부, ② `backend/api/services/healing.py:695`의 `healing_service` 기본 정책(`MockA2Policy` → `W48RecoveryPolicy` 또는 환경변수 분기) 전환 시점 합의 |
| **한다영** | **D2 (실제 판단기 인터페이스)** | `run_worker_forever()`의 `HEALING_JUDGE_MODE=llm` 경로에서 호출할 `agents/healing_model.py` 공개 함수 시그니처, 타임아웃/재시도 상한, B1 폴백 연결 여부 확정 |
| **한태경** | **R3·R4 (최종 통합 검증)** | D1/D2 합의 반영 후 전체 Compose 스택 기동·실제 300초 이상 `normal_recovered` 재실측 및 기존 전체 API 회귀·보안 체크리스트 합동 검증 |
