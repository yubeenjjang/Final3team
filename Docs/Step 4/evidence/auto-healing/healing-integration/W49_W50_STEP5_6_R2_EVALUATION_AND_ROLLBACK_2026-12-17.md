# Auto-Healing STEP 5-6: R2 복구 효과 평가 및 원복 기준 개선

## 1. 작업 기준 및 환경

- **작업 경로**: `C:\Users\82109\.codex\worktrees\yubeen-auto-healing\final_project_3team`
- **브랜치 및 기준 커밋**: `yubeen-healing` → `origin/yubeen` `bdd1082a` (`fix(healing): unify HTTP and worker W48 policy`, STEP 5-5 반영 확인 후 fast-forward 동기화)
- **로컬 환경**: Windows C 드라이브 여유 공간 `13.82 GB`, 기존 `C:\final_project_3team\.venv` 사용(추가 의존성 설치·이미지 재빌드 없음). Docker 데몬 명령(`docker info`)이 응답하지 않아 일회용 DB/Redis 통합 시험은 미검증으로 구분했다.
- **변경 상태**: 모든 수정 파일은 미커밋 상태로 유지했다.

## 2. 근본 원인 및 관련 코드 위치

태경님의 B1 시범 시험(커밋 `8fafcde3`, 내부 경합 0.5초, 동시 4, 초당 8.8건, 장애 8분)에서 R2 적용 후 내부 p95가 약 9초 → 2.6초로 개선되고 약 80%의 요청이 유효 완료되었음에도 약 50초마다 `worse` 원복 → 사건 `closed` → 과부하 재발이 4회 반복된 원인은 두 가지 실제 결함의 결합이었다.

1. **R2 의도적 대기 초과 차단과 실제 처리 시간 초과의 지표 혼재**
   - `backend/api/healing/r2_runtime.py`: `R2DistributedGate.guard_return_route`와 `_LocalFallbackLimiter.guard`가 2초 대기 초과 시 `R2QueueTimeoutError`를 발생시키지만 `result(status="rejected")` 관측 이벤트를 남기지 않았다.
   - `backend/api/services/real_routes.py`: `R2QueueTimeoutError`를 HTTP `504` (`ROUTE_QUEUE_TIMEOUT`)로 변환한다.
   - `backend/api/healing/metrics.py` (`aggregate`): `status >= 400` 분기에서 `status in {408, 504}`를 `response.get("rejected") is True`보다 먼저 판정해, R2의 의도적인 2초 대기 초과 차단이 실제 10초 처리 시간 초과(`timeouts`)에 합산되었다.
2. **복구 효과 평가의 의도적 차단 오판 및 단발 30초 즉시 원복**
   - `backend/api/healing/validation.py` (`_detect_worse_against_fault`):
     - 장애 직전 30초 구간에서 요청이 9초 지연(< 10초 예산)으로 완료되어 `timeout_rate=0.0`, `valid_completed_rate≈1.0`인 상태에서 R2가 적용되면, R2의 의도적 차단(~20%)으로 `timeout_rate`(또는 `rejection_rate`)가 `0.0 → 0.21~0.39`로 증가하고 `valid_route_rate`가 `1.0 → 0.80`으로 변동한다.
     - 기존 로직은 `rej_rate - base_rej > 0.05` 또는 `to_rate - base_to > 0.05` 또는 `base_valid - valid_rate > 0.05`를 **단일 30초 창**에서 즉시 `worse`로 판정해 R2를 원복시켰다.
   - `backend/api/healing/r2_execution.py` (`validate_and_finalize`): `worse` 판정 시 R2 토글 해제 → `record_rollback` → `record_validation(worse)` → `close_incident(final_mode="unresolved")`로 사건을 종료하므로, 장애가 지속 중인 상태에서 즉시 과부하 재발 및 신규 사건 생성이 반복되었다.

## 3. 실제 결함과 잠재적 위험 구분

| 구분 | 항목 | 설명 및 조치 |
|---|---|---|
| **실제 결함 (이번 수정)** | R2 대기 초과 차단 → `timeouts` 혼재 | `r2_runtime.py`에서 `r2_queue_timeout` / `r2_queue_full` 거절 관측을 기록하고 `metrics.py` `aggregate()`가 `rejected`를 `408/504`보다 먼저 분류하도록 수정. |
| **실제 결함 (이번 수정)** | 의도적 R2 차단에 의한 `worse` 오판 | `validation.py`에서 R2 의도적 차단율(`rejection_rate`) 증가만으로 `worse`를 판정하지 않고, p95 개선·유효 완료율 최소 하한(`>= 0.50`)·실제 시간 초과율/오류율 무악화 시 `protection_effective`로 유지. |
| **실제 결함 (이번 수정)** | 단일 30초 변동으로 인한 반복 원복 | 비안전성 성능 악화(p95 악화 등)는 연속 2개 30초 코호트(`40초`) 확인 후 원복. 안전성 위반(실제 시간 초과/오류 급증, 유효 완료 0건, 과도 차단)은 즉시 원복 유지. |
| **잠재적 위험 (범위 외 / 후속)** | R2 적용 중 `detect()`의 신규 사건 생성 | `metrics.py` `detect()`가 `rejections + timeouts > 0`으로 `a04_rejections_or_timeouts_safety`를 발화해 R2 적용 중에도 신규 `open` 사건을 생성함 → **STEP 5-7 범위**로 분석만 기록. |
| **잠재적 위험 (범위 외 / 후속)** | `worse` 원복 후 `auto_close`로 `unresolved` 종료 | 기존 계약(`r2_execution.py`)상 원복 시 `final_mode="unresolved"`로 종료됨. 정상 복구 성공(`normal_recovered`)으로 오인되지는 않으나, 동일 장애 진행 중 재감지 연결은 STEP 5-7에서 통합 관리 필요. |

## 4. 변경 파일 및 구현 내용

- [`backend/api/healing/r2_runtime.py`](../../../../../backend/api/healing/r2_runtime.py)
  - `R2DistributedGate.guard_return_route` 및 `_LocalFallbackLimiter.guard`에서 `R2QueueTimeoutError` 발생 직전 `observation.emit("result", status="rejected", reason="r2_queue_timeout", valid=False, ms=...)` 기록.
  - 대기열 포화(`OVERLOADED`) 차단에도 `reason="r2_queue_full"` 명시.
- [`backend/api/healing/metrics.py`](../../../../../backend/api/healing/metrics.py)
  - `RequestObservation`에 `r2_shed_reason` 추적 추가 및 `response` 이벤트에 전달.
  - `aggregate()`에서 `status >= 400` 처리 시 `status == 429 or response.get("rejected") is True or shed_reason is not None`을 `status in {408, 504}`보다 먼저 판정하여 R2 대기 초과 차단(HTTP 504)을 `rejections`로 분리하고 `timeouts`에는 실제 처리 시간 초과만 남김.
  - `Window`에 `r2_shed_count`, `r2_queue_timeouts`, `r2_overloaded` 진단 카운터 추가(기존 `RouteMetricInput`·DB 스키마 무변경).
- [`backend/api/healing/validation.py`](../../../../../backend/api/healing/validation.py)
  - `AssessmentState`(`protection_effective`, `service_degraded`, `insufficient_evidence`, `normal_recovered`) 도입 및 `ValidationOutcome.assessment_state`·`after_metrics["assessment_state"]` 기록.
  - `_summarize_windows()`에 `valid_completed_per_s`, `actual_error_rate`, `actual_failure_rate`, `r2_shed_rate` 추가(기존 키 100% 보존).
  - `_classify_worse_against_fault()` 도입:
    - 실제 처리 시간 초과율 급증(`+5%p`), 실제 오류율 급증(`+5%p`), 유효 완료 0건, 과도 차단(`valid_route_rate < 0.50`)은 **즉시 원복(`is_severe=True`)**.
    - p95 악화(`> max(threshold_ms, fault_p95 * 1.15)`) 및 보호 효과 없는 유효 완료율 하락은 **연속 2개 30초 코호트** 확인 후 원복.
    - R2 의도적 차단율 증가와 함께 p95가 개선되고 유효 완료율이 `>= 0.50`이며 실제 시간 초과/오류율이 악화되지 않은 경우 `protection_effective` (`decision="pending"`) 유지.
- [`backend/tests/healing/test_w49_w50_step5_6_r2_evaluation.py`](../../../../../backend/tests/healing/test_w49_w50_step5_6_r2_evaluation.py): STEP 5-6 격리 검증 시험 9건 신규 작성.
- [`backend/tests/healing/test_w49_w50_step2_execution.py`](../../../../../backend/tests/healing/test_w49_w50_step2_execution.py): 기존 STEP 2의 25% 거절 즉시 원복 단언을 STEP 5-6 정책(25% 의도적 차단 + p95 개선 → `protection_effective`, 60% 과도 차단 → 즉시 `worse` 원복)으로 정합화.

## 5. 기존·개선 복구 평가 기준 및 지표 정의 비교

| 항목 | 기존 (STEP 2~5-5) | 개선 (STEP 5-6) |
|---|---|---|
| R2 대기 2초 초과 차단(HTTP 504) | `timeouts`에 합산 | `rejections` 및 `r2_queue_timeouts`로 분리 (`timeouts`는 실제 처리 시간 초과만 집계) |
| 10초 이내 유효 완료율 | `valid_completed_count / offered_requests` | 동일 (분모 `offered_requests`에 의도적 차단 요청 포함) |
| 단위 시간당 유효 완료 건수 | 미산출 | `valid_completed_per_s = valid_completed_count / (window_count * 10)` |
| 실제 오류율 | `error_rate = (rej + to + err) / offered`만 사용 | `actual_error_rate = errors / offered`, `actual_failure_rate = (timeouts + errors) / offered` 병행 |
| 의도적 차단율 증가 시 판정 | `rej_rate` 또는 `to_rate` `+5%p` 시 즉시 `worse` | p95 개선 + `valid_route_rate >= 0.50` + 실제 시간 초과/오류 무악화 시 `protection_effective` 유지 |
| 과도 차단(예: 60% 차단, p95만 낮음) | `worse` | `valid_route_rate < 0.50` 위반으로 즉시 `worse` 원복 (복구 성공 판정 차단) |
| 일시적 p95 변동 | 단일 30초 창에서 즉시 `worse` | 연속 2개 30초 코호트(40초) 악화 시 `worse` 원복 |
| 정상 복귀(`improved`) | 5분 연속 정상(`p95 <= 3000ms`, 차단·오류·완료율 기준 충족) | 동일 보존 (R2 차단 중에는 절대 `improved` 불가, 해제 후 정상 유지 계약 보존) |

### 임계값 및 판단 기준 근거

- `MIN_COHORT_VALID_SAMPLES = 30`, `RECOVERY_SUSTAIN_SECONDS = 300`, `worse_rate_margin = 0.05`: 기존 W48 명세(`POLICY-v1.md`) 유지.
- `MIN_EFFECTIVE_VALID_RATE = 0.50`: 과반 이상 요청을 차단해 p95만 낮추는 과도 차단을 보호 효과로 인정하지 않기 위한 안전 하한(운영 부하 특성에 따라 태경님 B1 재시험 결과로 조정 가능).
- `DEFAULT_WORSE_CONSECUTIVE_COHORTS = 2`: 단일 10초~30초 변동으로 인한 적용·원복 진동을 방지하기 위한 최소 연속 관측 횟수(안전성 위반은 예외 없이 1회 즉시 원복).

## 6. 격리 검증 결과 및 재현 명령

### 재현 명령

```bash
PYTHONPATH=backend uv run --no-project \
  --with-requirements backend/api/requirements.txt \
  --with-requirements backend/requirements-dev.txt \
  python -m pytest \
  backend/tests/healing/test_w49_w50_step5_6_r2_evaluation.py \
  backend/tests/healing/test_w49_w50_step5_5_policy_parity.py \
  backend/tests/healing/test_w49_w50_step5_b1.py \
  backend/tests/healing/test_w49_w50_step2_execution.py \
  backend/tests/api/test_route_metrics.py -q
```

### 시험 결과 요약 (합성 격리 시험)

- 실행 결과: **51 passed, 0 failed, 24 skipped** (`backend/tests/healing/` 전체 + `backend/tests/api/test_route_metrics.py`, STEP 5-6 신규 9건 포함. 일회용 Docker DB/Redis가 필요한 시험 24건은 환경 제약으로 `skipped` 처리 — 아래 미검증 항목 참조).
- 검증 완료 항목:
  1. R2 대기 초과 차단(HTTP 504 + `rejected=True`) vs 실제 504 처리 시간 초과 분리 집계.
  2. B1 시나리오(p95 9s → 2.6s, 유효 완료율 80%, 의도적 차단 20%)에서 불필요한 `worse` 원복 방지 및 `protection_effective` 유지.
  3. 실제 처리 시간 초과율·실제 오류율 급증 시 즉시 `worse` 원복.
  4. 과도 차단(60% 차단, 유효 완료율 40%, p95 1.1s) 시 성공 판정 차단 및 즉시 `worse` 원복.
  5. 표본 부족·관측 창 간격·미완료 요청(`offer`만 존재) 시 안전한 `insufficient_evidence` 보류 및 왜곡 방지.
  6. 일시적 1회 30초 p95 변동 시 원복 보류, 연속 2개 30초 코호트 악화 시 원복.
  7. R2 차단 중 5분 경과 시 `protection_effective` 유지(`improved` 미확정) 및 과부하 해소 후 5분 연속 정상 시 `normal_recovered` 확정.
  8. STEP 5-5 HTTP·워커 W48 정책 일관성 및 B1/STEP 1~5-4 회귀 통과.

### 미검증 항목 및 잔여 위험

- **미검증**: 로컬 Docker 데몬 응답 불가로 인해 일회용 PostgreSQL/Redis 통합 시험(`test_w49_w50_step5_5_policy_parity.py` DB 시험, `test_w49_w50_step5_b1.py` DB 시험, 실제 300초 경과 재선점·프로세스 재시작 복원 통합 시험) 및 실제 부하(B1 8분) 시험은 본 환경에서 실행하지 못했다.
- **잔여 위험**: `MIN_EFFECTIVE_VALID_RATE = 0.50`과 `DEFAULT_WORSE_CONSECUTIVE_COHORTS = 2`는 합성 시험으로 검증되었으며, 실부하 변동성에서의 최종 적정성은 태경님 B1 재시험으로 확인이 필요하다.

## 7. 다영님 독립 교차 검증 및 태경님 B1 재시험 가이드

### 다영님 독립 교차 검증 방법

1. 위 재현 명령으로 STEP 5-6 및 기존 회귀 시험을 실행한다.
2. Docker가 활성화된 환경에서 `test_w49_w50_step5_5_policy_parity.py` 및 `test_w49_w50_step5_b1.py`의 일회용 DB 시험을 함께 실행해 기존 STEP 5-4/5-5 계약(보류 시 선점 해제·300초 대기·HTTP/워커 W48 정책 통일)에 회귀가 없음을 확인한다.

### 태경님 동일 조건 B1 재시험 방법 및 성공 판정 기준

- **조건**: 기존 B1 시범 시험과 동일(내부 경합 0.5초, 동시 4, 초당 8.8건, 장애 지속 8분).
- **성공 판정 기준**:
  1. R2 적용 후 `route_metrics`에서 R2 대기 2초 초과 차단이 `timeouts`가 아닌 `rejections`로 집계되고, 실제 `timeouts`는 0(또는 장애 전 수준)을 유지한다.
  2. 장애 지속 8분 동안 50초마다 `worse` 원복 → `closed` → 재적용이 반복되지 않고, R2가 최대 적용 시간(`max_minutes=6분`) 또는 장애 해소 시점까지 `protection_effective`로 안정 유지된다.
  3. R2 적용 중 유효 완료율이 약 75~80% 수준(미조치 0건 대비 압도적 개선)과 내부 p95 <= 3,000ms를 유지한다.
  4. 장애 주입 종료 후 R2 차단율 0%·정상 p95가 5분 연속 유지되면 `improved` (`normal_recovered`)로 R2 해제 및 정상 종료된다.

## 8. STEP 5-7 신규 사건 관리 문제 영향 범위

- 태경님 B1 시범 시험에서 R2 적용 중 발생한 `open` 사건 5건의 직접 원인은 `backend/api/healing/metrics.py`의 `detect()` 함수(384행)가 `safety_count = sum(window.get("rejections", 0) + window.get("timeouts", 0) ...)`로 R2의 의도적 `rejections`까지 안전 신호(`a04_rejections_or_timeouts_safety`)로 간주해 신규 사건을 생성하기 때문이다.
- STEP 5-6에서는 R2 대기 초과 차단이 `timeouts`에서 `rejections`로 이동하므로, `detect()`가 여전히 `rejections > 0`을 신규 사건으로 발화하는 구조 자체는 그대로 남아 있다(범위 제한에 따라 이번 단계에서 수정하지 않음).
- **STEP 5-7 권장 범위**: R2 활성 중 발생한 동일 도메인(`internal_route`)의 의도적 `r2_shed` 거절은 신규 사건 생성에서 제외하거나 기존 활성 사건에 연결(deduplication)하도록 `metrics.py` `detect()` 및 사건 연결 계약을 보완한다.
