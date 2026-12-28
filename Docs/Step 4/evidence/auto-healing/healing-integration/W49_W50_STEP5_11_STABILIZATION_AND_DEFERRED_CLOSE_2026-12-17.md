# Auto-Healing STEP 5-11: R2 초기 안정화 구간 분리 및 보류 사건 자연 정상 복귀 종료

## 1. 배경 및 근본 원인 (태경님 B1 재시험 결과)

- **시험 조건**: 내부 경합 0.5초, 동시 4, 초당 8.8건, 장애 8분 + 장애 종료 후 7분 관찰 (`origin/yubeen 0a776e44`).
- **확인된 성과**: 중복 `open` 사건 0건, R2 의도적 차단과 실제 시간 초과 분리 성공, R2 적용 중 내부 p95 약 2.5초.
- **발견된 2가지 결함**:
  1. **초기 10~20초 대기열 정리 구간에 의한 `worse` 오판**: R2 적용 직후 첫 10초 창에서 R2 적용 전 유입된 적체 요청이 정리되며 유효 완료 건수가 `28~41/88`로 일시 하락함. 이로 인해 첫 30초 합산 완료율이 `0.638~0.687`로 잠정 하한(`0.70`)에 미달해 약 50초마다 `worse` 원복이 4회 반복됨(초기 창 제외 안정 구간 완료율은 `0.80~0.82`).
  2. **보류 사건 미종료**: 장애 종료 25초 후 뒤늦게 감지된 사건이 `b1_deferred:insufficient_diagnosis`로 선점 해제된 뒤, 7분 정상 구간이 지나도 `open` 상태로 영구 잔류함.

## 2. 수정 내용

1. **R2 적용 직후 20초 안정화 구간 분리 (`backend/api/healing/validation.py`)**
   - `PROVISIONAL_STABILIZATION_SECONDS = 20` 도입(`evaluate_r2_validation(..., stabilization_seconds=20)`).
   - `enabled_at`(DB 영속 시각) 기준 `window_at >= enabled_at`만 포함해 적용 전후 혼합 창을 배제하고, `stabilized_at = enabled_at + 20s` 이후 완전한 30초 창부터 완료율 하한(`0.70` / `0.30`)·비중첩 2코호트 원복 기준을 적용.
   - 안정화 구간 동안에도 `_detect_actual_safety_violation()`으로 실제 시간 초과·실제 오류·일반 429 거절 급증·완료 0건은 **즉시 원복** 유지.
   - 초기 차단·요청은 `total_summary`에 그대로 포함해 전체 서비스 성능 통계에서 누락하지 않음.
   - 워커 재시작·Redis 유실 시에도 DB의 `action_enabled_at` 기준으로 계산되므로 안정화 시간이 초기화되지 않으며, 최대 적용 시간 6분은 연장·우회하지 않음.
2. **보류 사건 5분 연속 자연 정상 복귀 종료 (`backend/api/healing/validation.py`, `backend/api/jobs/healing_worker.py`)**
   - `evaluate_deferred_incident_recovery()` 추가: `b1_deferred:*` 보류 사건에 대해 5분(300초 = 연속 10초 창 30개) 연속 정상(`p95 <= threshold`, 표본 `>= 30`, 창 누락·장애 재발 없음) 확인 시 `recovery_kind = "natural_recovery_without_action"`으로 판정.
   - `AutoHealingWorker.reconcile_deferred_incidents()` 추가(`run_once()` 연계): `FOR UPDATE` 행 잠금 하에 타 워커 선점(`agent_claim_token IS NULL`) 및 활성 조치·예약이 없음을 재확인한 뒤에만 `status='closed'`, `final_mode='normal_recovered'`, `metrics_after`에 자연 복귀 근거를 기록하고 종료(가짜 `recovery_attempts`를 생성하지 않아 조치 성공과 통계 분리).

## 3. 변경 파일 (STEP 5-11 선별 커밋 대상)

- [`backend/api/healing/validation.py`](../../../../../backend/api/healing/validation.py)
- [`backend/api/jobs/healing_worker.py`](../../../../../backend/api/jobs/healing_worker.py)
- [`backend/tests/healing/test_w49_w50_step5_11_stabilization_and_deferred_close.py`](../../../../../backend/tests/healing/test_w49_w50_step5_11_stabilization_and_deferred_close.py) (신규)
- [`Docs/Step 4/evidence/W49_W50_STEP5_11_STABILIZATION_AND_DEFERRED_CLOSE_2026-12-17.md`](W49_W50_STEP5_11_STABILIZATION_AND_DEFERRED_CLOSE_2026-12-17.md) (본 문서)
- *(STEP 5-10 미커밋 `w106_route_fault_probe.py` 병합 후보는 커밋에서 제외하고 워킹 트리에 보존)*

## 4. 검증 결과 및 미검증 항목

- **합성·회귀 시험**: `backend/tests/healing/` + `backend/tests/api/test_route_metrics.py` + `backend/tests/api/test_healing.py` → **93 passed, 0 failed, 24 skipped (9.52s)** (STEP 5-11 신규 5건 포함 전체 통과).
- **미검증 항목**: 로컬 Docker 데몬 응답 불가로 일회용 PostgreSQL/Redis 통합 시험 및 실제 B1 부하 재시험은 미검증(다영님·태경님 후속 검증).

## 5. 태경님 동일 조건 B1 재시험 성공 판정 기준

- 조건: 내부 경합 0.5초, 동시 4, 초당 8.8건, 장애 8분 + 장애 종료 후 7분 관찰.
- 성공 기준:
  1. R2 적용 직후 50초 반복 `worse` 원복 0회, R2가 최대 적용 시간(6분) 또는 장애 해소 시점까지 안정 유지.
  2. R2 적용 중 중복 `open` 사건 0건, 안정 구간 유효 완료율 ~80%·내부 p95 <= 3,000ms.
  3. 장애 종료 후 보류 사건 포함 모든 사건이 5분 연속 정상 확인 뒤 `closed` (`normal_recovered`)로 종료(조치 성공 vs `natural_recovery_without_action` 구분 기록).
