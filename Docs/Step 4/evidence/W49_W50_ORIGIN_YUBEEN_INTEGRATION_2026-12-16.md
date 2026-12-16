# Auto-Healing STEP 1~5-2 `origin/yubeen` 안전 통합 및 검증 기록 (방안 A-1)

- **작성일:** 2026-12-16
- **통합 방식:** 방안 A-1 (`origin/yubeen` `b492d09b` 기준 격리 임시 detached worktree → `origin/main` `edcda31a` 선병합 → `yubeen-healing` `04c060b8` 병합 → 일반 fast-forward push)
- **보존 확인:** 기존 `yubeen-crowd-runner` worktree(귀갓길 혼잡 적음 미커밋 48개 파일) 및 로컬 `yubeen` 브랜치(`32715c34`) 100% 무변경 보존. 신규 영구 브랜치 생성·`force push`·`main` 병합·공용 DB 변경·실제 외부 API/LLM 호출 미수행.

---

## 1. 충돌 분석 및 해결 근거

1. **`origin/yubeen` ← `origin/main` (`edcda31a`) 병합:**
   - 사전 `git diff --stat origin/main..origin/yubeen` 확인 결과:
     - `backend/api/healing/metrics.py`, `backend/api/services/real_routes.py`: **`origin/main`과 0줄 차이(동일)**.
     - 팀원/공통 파일 7건(`route.py`, `supervisor.py`, `supervisor_runner.py`, `repositories/healing.py`, `services/healing.py`, `test_supervisor_runner.py`, `test_healing_postgres.py`): `origin/yubeen`에 `2652db5c`/`b470f252`로 먼저 복사된 구버전 스냅샷으로, `origin/main`(`edcda31a`)이 +1,066줄 최신 정본(사건 선점 `036`, `037`, `list_pending_reservations` 등)을 포함.
     - 따라서 7건만 `origin/main` 정본으로 해결하고 `origin/yubeen` 고유 문서 커밋(`b492d09b`, `5d071f9c`, `561153bc` 등)은 전부 보존.
2. **`yubeen-healing` (`04c060b8`) 병합:**
   - **충돌 0건**으로 STEP 1~5-2 전체(26개 파일: `metrics.py`, `policy.py`, `r2_runtime.py`, `r2_execution.py`, `validation.py`, `healing_worker.py`, `real_routes.py`, `compose.yaml`, 테스트 7개, 증빙 문서 11개) 깔끔하게 통합.

---

## 2. 통합 검증 결과

- **Auto-Healing 전체 84건 (`backend/tests/healing` 39건 + `test_healing.py` + `test_healing_worker_adapter.py` 45건):** **84 passed, 0 failed, 0 skipped**
- **기존 귀갓길 · 지표 회귀 (`backend/tests/api/test_route_metrics.py`, `backend/tests/routes`):** **309 passed, 9 skipped** (9건은 `TEST_DB_URL` 미설정 조건부 스킵; `test_bus_crowding.py::test_timeout_preserves_route_and_next_read_can_recover` 1건은 Windows 20ms 스레드 타이밍 변동성, `bus_crowding.py` 무수정)
- **Docker Compose 검증:** `docker compose -f docker/compose/compose.yaml config --services` 통과 (`healing-worker` 포함, `POSTGRES_PASSWORD` 미주입 확인)
- **보안/정책 상태 확인:** `APP_ENV=prod` `mock` 기동 차단 유지, `backend/api/services/healing.py` 무수정(`MockA2Policy` 보존), 민감정보·임시 파일 미포함 확인.

---

## 3. 미완료 후속 작업 (명시)

1. **[R2] HTTP A18/A19 기본 정책 통일:** 권오현 담당자 확인 후 `backend/api/services/healing.py:695`에 `HEALING_POLICY_MODE` 패치 적용.
2. **[STEP 5-3] 실제 LLM 실측 및 300초 정상 복귀 실측:** 승인 후 opt-in으로 `gpt-5-mini` 2건($0.02 이하) 및 `max_minutes=6`(360초) 기준 실제 Wall-clock 300초 `normal_recovered` 완주 실측.
