# Auto-Healing STEP 5-6-1 보완 및 STEP 5-7 신규 사건 관리 결과

## 1. 작업 기준 및 범위

- **작업 경로**: `C:\Users\82109\.codex\worktrees\yubeen-auto-healing\final_project_3team`
- **기준 커밋**: `yubeen-healing` (`bdd1082a`) + STEP 5-6 미커밋 변경사항 보존.
- **변경 상태**: 모든 변경사항은 미커밋 상태로 유지.

## 2. STEP 5-6-1 필수 결함 보완 내용

1. **DB 저장·조회 이후 R2 의도적 차단 지표 보존**
   - `backend/api/healing/metrics.py`: `Collector.collect()`가 Redis `w49:a04:v1:saved:<start>`에 `r2_shed_count`를 함께 저장.
   - `backend/api/healing/r2_execution.py`: `validate_and_finalize()`가 DB에서 조회한 10초 창(`stored_series`)에 대해 `_load_r2_shed_counts()`로 Redis `r2_shed_count`를 보강해 `evaluate_r2_validation(..., r2_shed_by_window=...)`에 전달(DB 스키마 무변경).
2. **일반 HTTP 429/시스템 거절과 R2 의도적 차단 분리**
   - `backend/api/healing/validation.py`: `_summarize_windows()`에서 `r2_shed_count`와 `non_r2_rejections = max(0, rejections - r2_shed_count)`를 분리 산출.
   - `_classify_worse_against_fault()`에서 `non_r2_rejection_rate` 증가(`> margin`)는 R2 예외를 적용하지 않고 **즉시 `worse` 원복**하도록 보완.
3. **완료율 100%→51%, p95 9초→2초 반례 차단 및 잠정 하한 검토**
   - 기존 50% 하한은 운영 확정값이 아니므로 `PROVISIONAL_MIN_EFFECTIVE_VALID_RATE = 0.70`(태경님 B1 실측 유효 완료율 ~80% 기준 10%p 여유) 및 `PROVISIONAL_MAX_R2_SHED_VALID_DROP = 0.30`으로 상향·이중화.
   - 완료율 100%→51%, p95 9초→2초 반례에서 `valid_route_rate < 0.70` 및 `base_valid - valid_rate = 0.49 > 0.30`으로 보호 효과 오판을 차단하고 즉시 `worse` 원복.
4. **연속 악화 관측 표본 중복 제거 및 재시작 복원**
   - 기존 슬라이딩 겹침(`deduped[-4:-1]`, `deduped[-3:]`)을 **비중첩 연속 2개 30초 코호트**(`deduped[-6:-3]`, `deduped[-3:]`, 총 60초, 표본 중복 0건)로 수정.
   - 모든 판정은 DB에 저장된 `route_metrics` 시계열을 재계산하는 순수 함수로 동작하므로 워커 재시작 후 상태 유실이 없음.
5. **최대 적용 시간 6분 만료 시 장애 지속 처리**
   - 6분 만료(`action_expired=True`) 시 R2 차단이 지속 중이면 정상 복귀(`improved`)로 오판하지 않고 `decision="no_effect", stop_reason="time_limit", rollback_required=True`로 안전 원복함을 검증.

## 3. STEP 5-7 신규 사건 관리 구현 내용

1. **R2 의도적 차단에 의한 반복 `open` 사건 생성 차단**
   - `backend/api/healing/metrics.py` (`detect`): `safety_count` 산출 시 `max(0, rejections - r2_shed_count) + timeouts`를 사용해 R2 의도적 차단만으로 `a04_rejections_or_timeouts_safety` 신규 사건이 생성되지 않도록 수정.
2. **동일 장애 영역(`internal_route`) 활성 R2 사건 연결 및 중복 방지**
   - `backend/api/healing/metrics.py` (`Collector.collect`): `domain == "internal_route"` 감지 시 활성 R2 토글(`get_active_r2_toggle`)이 존재하고 실제 시간 초과/일반 거절 안전 신호가 아니면 중복 신규 사건 생성을 억제하고 `saved["linked_incident_id"] = active_r2.incident_id`로 활성 사건에 연결.
   - R2가 원복·만료·정상 종료로 해제되면 `get_active_r2_toggle()`이 `None`을 반환하므로, 장애가 지속되는 경우 즉시 신규 감지가 정상 재개됨.
3. **실제 시간 초과·일반 거절·별개 장애(`route_upstream`) 독립 감지 유지**
   - `timeouts > 0`, `non_r2_rejections > 0`, `upstream_status == "degraded"`(`route_upstream`)는 억제 대상에서 제외해 기존 독립 감지·처리 계약을 100% 유지.

## 4. 변경 파일

- [`backend/api/healing/metrics.py`](../../../../../backend/api/healing/metrics.py)
- [`backend/api/healing/r2_runtime.py`](../../../../../backend/api/healing/r2_runtime.py)
- [`backend/api/healing/r2_execution.py`](../../../../../backend/api/healing/r2_execution.py)
- [`backend/api/healing/validation.py`](../../../../../backend/api/healing/validation.py)
- [`backend/tests/healing/test_w49_w50_step2_execution.py`](../../../../../backend/tests/healing/test_w49_w50_step2_execution.py)
- [`backend/tests/healing/test_w49_w50_step5_6_r2_evaluation.py`](../../../../../backend/tests/healing/test_w49_w50_step5_6_r2_evaluation.py)
- [`backend/tests/healing/test_w49_w50_step5_7_incident_dedup.py`](../../../../../backend/tests/healing/test_w49_w50_step5_7_incident_dedup.py) (신규)

## 5. 검증 결과 및 미검증 항목

- **합성·회귀 시험**: `backend/tests/healing/` + `backend/tests/api/test_route_metrics.py` + `backend/tests/api/test_healing.py` 실행 결과 **88 passed, 0 failed, 24 skipped (14.88s)** (STEP 5-6/5-6-1 12건, STEP 5-7 4건, STEP 1~5-5·B1·HTTP 정책 회귀 전체 통과).
- **미검증 항목**: 로컬 Docker 데몬 응답 불가로 일회용 PostgreSQL/Redis 통합 시험 및 실제 8분 B1 실부하 시험은 미검증.
- **잔여 위험**:
  - Redis가 `w49:a04:v1:saved:<start>` 보존 시간(`RETENTION=3600s`) 이전에 완전 유실된 경우 `r2_shed_by_window`가 `None`으로 폴백되어 일반 429와 R2 차단의 정밀 분리가 일시 약화될 수 있음(추후 DB 컬럼 확장 시 영구 해소 가능).
  - `PROVISIONAL_MIN_EFFECTIVE_VALID_RATE = 0.70` 및 `PROVISIONAL_MAX_R2_SHED_VALID_DROP = 0.30`은 잠정 기준이며 태경님 B1 재시험 실측으로 최종 확정 필요.

## 6. 다영님 교차 검증 명령 및 태경님 B1 재시험 방법

```bash
PYTHONPATH=backend uv run --no-project \
  --with-requirements backend/api/requirements.txt \
  --with-requirements backend/requirements-dev.txt \
  python -m pytest \
  backend/tests/healing/test_w49_w50_step5_6_r2_evaluation.py \
  backend/tests/healing/test_w49_w50_step5_7_incident_dedup.py \
  backend/tests/healing/test_w49_w50_step5_5_policy_parity.py \
  backend/tests/healing/test_w49_w50_step5_b1.py \
  backend/tests/api/test_route_metrics.py \
  backend/tests/api/test_healing.py -q
```

- **태경님 B1 재시험**: 동일 조건(내부 경합 0.5초, 동시 4, 초당 8.8건, 장애 8분)에서 (1) R2 적용 중 `worse` 반복 원복 0회, (2) R2 적용 중 `open` 중복 사건 0건, (3) 유효 완료율 ~80% 및 내부 p95 <= 3,000ms 유지, (4) 장애 종료 후 5분 연속 정상 확인 및 R2 해제·정상 종료를 확인한다.
