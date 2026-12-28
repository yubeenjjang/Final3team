# Auto-Healing STEP 5-8: 최종 통합 점검 및 `origin/yubeen` 반영 결과

## 1. 최종 점검 요약

- **작업 경로**: `C:\Users\82109\.codex\worktrees\yubeen-auto-healing\final_project_3team`
- **기준 브랜치**: `yubeen-healing` (기반 커밋 `origin/yubeen` `bdd1082a`, 기존 고유 커밋·stash·팀원 변경사항 전부 보존)
- **목적 구분**: 본 `origin/yubeen` 반영은 **다영님 독립 교차 검증 및 태경님 B1 재시험용**이며, Docker 일회용 DB/Redis 통합 시험 및 실부하 시험 완료 전까지 `main` 병합은 보류한다.

### 필수 점검 항목 확인

| 점검 항목 | 확인 결과 |
|---|---|
| Redis `saved` 키 유실·조회 실패 시 폴백 | `r2_execution.py` `_load_r2_shed_counts()`가 `RedisError` 시 `None`을 반환하고, `validation.py`는 `r2_shed_known=False`로 폴백해 R2 차단을 일반 429나 실제 시간 초과로 오판하지 않으며 반복 원복을 방지함. 실제 `timeouts`/`errors`/과도 차단 하한은 그대로 유지. |
| `linked_incident_id` 저장·조회·종료 처리 | DB 스키마 변경 없이 Redis `w49:a04:v1:saved:<start>`에 `linked_incident_id`를 기록하고 중복 `open` 사건 생성을 억제하는 구조(DB 외래키 병합이 아닌 중복 억제 + 텔레메트리 연결로 명확히 구분). R2 해제 시 `get_active_r2_toggle()`이 `None`이 되어 지속 장애는 즉시 재감지됨. |
| 동일 도메인 별개 원인 누락 방지 | `internal_route` 억제는 `active_r2 is not None` 및 `not is_safety_rule`(`timeouts==0`, `non_r2_rejections==0`)인 경우에만 적용. 실제 시간 초과·일반 429·상류 장애(`route_upstream`)는 독립 감지 유지. |
| 6분 만료·8분 지속·해제 후 정상 확인 | 6분 만료 시 장애 지속 중이면 `no_effect / time_limit`으로 원복(`improved` 오판 차단). 장애 해소 후 5분 연속 정상(`p95 <= 3000ms`, 차단 0%) 시 `normal_recovered`로 해제·종료. |
| 잠정 기준 `0.70 / 0.30` 취급 | `PROVISIONAL_MIN_EFFECTIVE_VALID_RATE = 0.70`, `PROVISIONAL_MAX_R2_SHED_VALID_DROP = 0.30`은 운영 확정값이 아닌 잠정 기준이며, 태경님 B1 재시험 실측으로 최종 확정 필요. |
| STEP 5-4/5-5 기존 계약 유지 | HTTP·워커 공통 `W48RecoveryPolicy`, 인증·선점·멱등성·재시작 복원·R2 안전 한도 무변경. |

## 2. 변경 파일 (STEP 5-6 ~ 5-8)

- [`backend/api/healing/r2_runtime.py`](../../../../../backend/api/healing/r2_runtime.py)
- [`backend/api/healing/metrics.py`](../../../../../backend/api/healing/metrics.py)
- [`backend/api/healing/r2_execution.py`](../../../../../backend/api/healing/r2_execution.py)
- [`backend/api/healing/validation.py`](../../../../../backend/api/healing/validation.py)
- [`backend/tests/healing/test_w49_w50_step2_execution.py`](../../../../../backend/tests/healing/test_w49_w50_step2_execution.py)
- [`backend/tests/healing/test_w49_w50_step5_6_r2_evaluation.py`](../../../../../backend/tests/healing/test_w49_w50_step5_6_r2_evaluation.py)
- [`backend/tests/healing/test_w49_w50_step5_7_incident_dedup.py`](../../../../../backend/tests/healing/test_w49_w50_step5_7_incident_dedup.py)
- [`Docs/Step 4/evidence/W49_W50_STEP5_6_R2_EVALUATION_AND_ROLLBACK_2026-12-17.md`](W49_W50_STEP5_6_R2_EVALUATION_AND_ROLLBACK_2026-12-17.md)
- [`Docs/Step 4/evidence/W49_W50_STEP5_6_1_AND_STEP5_7_RESULT_2026-12-17.md`](W49_W50_STEP5_6_1_AND_STEP5_7_RESULT_2026-12-17.md)
- [`Docs/Step 4/evidence/W49_W50_STEP5_8_FINAL_INTEGRATION_AND_PUSH_2026-12-17.md`](W49_W50_STEP5_8_FINAL_INTEGRATION_AND_PUSH_2026-12-17.md)

## 3. 최종 회귀 시험 결과 및 미검증 항목

- **합성·회귀 시험**: `backend/tests/healing/` + `backend/tests/api/test_route_metrics.py` + `backend/tests/api/test_healing.py` → **88 passed, 0 failed, 24 skipped** (STEP 5-4/5-5/5-6/5-6-1/5-7 및 전체 Healing·지표·HTTP 정책 회귀 통과).
- **미검증 항목**: 로컬 Docker 데몬 응답 불가로 일회용 PostgreSQL/Redis 통합 시험 24건 및 실제 8분 B1 부하 시험은 미검증.
- **잔여 위험**:
  - Redis `saved` 키 유실 시 일반 429와 R2 차단의 정밀 분리가 일시 약화됨(반복 원복은 방지됨).
  - 잠정 기준(`0.70 / 0.30`) 및 비중첩 2코호트(60초)의 실부하 최종 적정성은 태경님 B1 재시험으로 확인 필요.

## 4. 다영님 교차 검증 및 태경님 B1 재시험

```bash
PYTHONPATH=backend uv run --no-project \
  --with-requirements backend/api/requirements.txt \
  --with-requirements backend/requirements-dev.txt \
  python -m pytest \
  backend/tests/healing/ \
  backend/tests/api/test_route_metrics.py \
  backend/tests/api/test_healing.py -q
```

- **태경님 B1 재시험 기준** (내부 경합 0.5초, 동시 4, 초당 8.8건, 장애 8분):
  1. R2 적용 중 `worse` 반복 원복 0회.
  2. R2 적용 중 중복 `open` 사건 생성 0건.
  3. 유효 완료율 ~80% 및 내부 p95 <= 3,000ms 유지.
  4. 장애 종료 후 5분 연속 정상 확인 및 R2 해제·정상 종료.
- **`main` 병합 가능 여부**: **보류** (다영님 Docker DB/Redis 교차 검증 + 태경님 B1 재시험 통과 후 병합 권장).
