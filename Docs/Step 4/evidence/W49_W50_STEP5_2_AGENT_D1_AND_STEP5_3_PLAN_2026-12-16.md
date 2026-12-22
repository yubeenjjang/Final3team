# Auto-Healing STEP 5-2 구현·검증 결과, R2 패치 후보 및 STEP 5-3 실측 계획

- **작성일:** 2026-12-16
- **브랜치 / 기준 커밋:** `yubeen-healing` / `fa5e0a5f` + STEP 5-2 구현
- **원격 브랜치 확인:** `git fetch origin main ohyun dayoung` 결과 `origin/main`·`origin/ohyun` 신규 커밋 0건, `origin/dayoung`은 JBB/Loghub 문서·시험 4건(`bf4ea110`..`12f12c19`)으로 `healing_model.py`/`healing_worker_adapter.py` 변경 없음.
- **보존 확인:** `backend/api/services/healing.py`(권오현 담당) 무수정, `push`·`main` 병합·공용 DB 변경·실제 외부 API/LLM 호출 미수행.

---

## 1. STEP 5-2 구현 결과

### [D1] 정상 복귀 300초 유지 · 최대 활성 360초 · 안전 TTL 420초
- `backend/api/healing/policy.py`: `DEFAULT_MAX_MINUTES = 6`(360초) 반영.
- 정상 복귀 지속 기준 `RECOVERY_SUSTAIN_SECONDS = 300`(연속 10초 창 30개) 유지.
- `r2_runtime.py`의 `POLICY_ACTIVE_TTL = max_minutes * 60 + 60`이 자동으로 **420초**로 일치, A18 `limits.max_minutes = 6` · A19 `stop_condition.max_minutes = 6` · Redis `expires_at = enabled_at + 360s` 계약 완전 통일.
- 기존 5분 기준 문서 영향 범위: `Docs/Step 2/API_설계문서.md` §8-4 ⑤·⑥ (`RECOVERY_DEFAULT_MAX_MIN = 5`, `POLICY_ACTIVE_TTL = 360s`)는 병합 시 6분(360초) / 420초로 함께 갱신 필요.

### [D2] 실제 Agent 판단기(`healing_model.py`) 연결 및 운영 `mock` 차단
- `backend/api/jobs/healing_worker.py`:
  - `build_llm_judges()`: `agents.healing_model.generate_diagnosis()` / `generate_recovery()`를 기존 `prepare_healing_job()`에 직접 연결. HTTP 호출당 최대 8초, 재시도 1회, 대기 1초, 단계별 17초 기준(엄격 강제 취소 상한이 아닌 `healing_model.py` 내부 마감 기준)을 그대로 유지하며 워커 추가 재시도·B1 자동 폴백 미수행.
  - `resolve_worker_judges()`: `APP_ENV`와 `HEALING_JUDGE_MODE`(`mock` | `llm`)를 분리하고, **`APP_ENV=prod`에서 `mock` 기동 시 `RuntimeError`로 즉시 차단(Fail-closed)**, `llm` 모드에서 `OPENAI_API_KEY` 누락 시 즉시 차단.
- `docker/compose/compose.yaml`: `healing-worker` 환경변수에 `APP_ENV`, `HEALING_JUDGE_MODE`, `OPENAI_API_KEY`, `OPENAI_MODEL` 추가 (`POSTGRES_PASSWORD` 미주입 유지).

### [R2] HTTP와 Worker 정책 통일 — 권오현 담당 파일 별도 패치 후보 (미적용)
- `backend/api/services/healing.py`(권오현 담당)는 최종 확인 전 직접 수정하지 않았습니다.
- **최소 패치 후보 (`backend/api/services/healing.py:695`):**
  ```python
  def _build_default_policy() -> RecoveryPolicy:
      mode = os.getenv("HEALING_POLICY_MODE", "w48" if os.getenv("APP_ENV") == "prod" else "mock").strip().lower()
      if mode == "w48":
          from api.healing.policy import W48RecoveryPolicy
          return W48RecoveryPolicy()
      return MockA2Policy()

  healing_service = HealingService(_build_default_policy())
  ```
- **격리 보장:** `MockA2Policy`와 `test_a2_end_to_end`는 기본 로컬/시험 모드에서 100% 보존되며, 예진님 격리 실험용 `backend/api/healing/executor.py`(`HEALING_LAB` R1/재시도/차단기)는 운영 정책(`W48RecoveryPolicy`)과 완전히 분리 유지.

---

## 2. 검증 결과 (총 84 passed, 0 failed, 0 skipped)

| 스위트 | 결과 | 주요 검증 내용 |
|---|---|---|
| `backend/tests/healing` (STEP 1~5-2 전체, **39건**) | **39 passed** | D1 360초/420초 TTL + 창 중간(`:25.796`) 시작 300초 정상 복귀(`normal_recovered`), D2 모의 HTTP `generate_diagnosis`/`generate_recovery` 연결, `APP_ENV=prod` mock 차단, `uncertain` 제출 0건, DB 조회 실패 503 Fail-closed, D3 결합 장애, HW-01~08, HEALING_LAB 보존 |
| `backend/tests/api/test_healing.py` + `backend/tests/agents/test_healing_worker_adapter.py` (**45건**) | **45 passed** | 기존 A2 격리 실험·어댑터 회귀 0건 |
| `docker compose -f docker/compose/compose.yaml config --services` | **통과** | `healing-worker` 정상 해석 |

---

## 3. STEP 5-3 실제 LLM 실측 계획 및 예상 호출/토큰/비용 상한

- **모델:** `gpt-5-mini` (`agents.reflection_model.DEFAULT_MODEL`, `max_output_tokens=350`)
- **사건 1건당 호출 상한:** Diagnosis 최대 2회(초회 1 + 재시도 1) + Recovery 최대 2회 = **최대 4회** (정상 시 **2회**).
- **사건 1건당 예상 토큰:** 입력 약 `1,500~2,500` tokens × 2회 = `3,000~5,000` input tokens, 출력 최대 `350` × 2회 = `700` output tokens.
- **STEP 5-3 실측 범위(총 2건 사건: 정상 A-2 1건 + 근거 부족 `uncertain` 1건):**
  - 총 호출: **4~8회**, 총 토큰: **~10,000 input + ~1,400 output tokens**, 예상 비용 상한: **$0.02 이하** (1회성 격리 실행, 일일 상한 및 명시적 opt-in 환경변수 설정 시에만 실행).
- **STEP 5-3 실행 절차:**
  1. 권오현님 확인 후 `R2` 패치 적용 및 `API_설계문서.md` §8-4 ⑤·⑥(6분/420초) 동기화.
  2. 격리 Docker Compose(`nol-agents:latest` 재빌드) + `HEALING_JUDGE_MODE=llm`로 실제 LLM 2건 + Wall-clock 300초 이상 `normal_recovered` 실측 완주.
  3. 실측 로그·Manifest 저장 후 `main` 병합 요청.
