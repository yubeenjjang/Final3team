# Diagnosis 저장 데이터 준비 및 기존 DB 함수 대조

## 구현 범위

`backend/agents/diagnosis_record.py`의 `prepare_diagnosis_record`가 검증된 Diagnosis 결과와 저장된 실행 영수증으로 `record_diagnosis` 호출 인자를 만든다. 기존 워커 진입점은 Diagnosis 실행 기록 저장이 확인되면 결과의 `diagnosis_record`에 이 인자를 반환한다. 기존 persist_run 콜백 인자는 변경하지 않는다.

```python
result = prepare_healing_job(...)
if result["diagnosis_record"] is not None:
    # 워커가 호출한다. 실패하면 자동 제출로 넘어가면 안 된다.
    diagnostic_id = healing.record_diagnosis(**result["diagnosis_record"])
# submission_candidate는 저장·권한·최신 정책을 재확인해야 하는 후보다.
```

이 예시는 부분 호출 설명이며 워커 구현이 아니다. 실제 워커는 사건 선점, 진단 저장 성공 여부, 기존 결과·ID 재사용, A19 멱등 키·서비스 신원·제출 권한도 관리해야 한다. record_diagnosis의 동일 실행 재시도 중복 방지는 백엔드 계약이 확정되기 전이므로 구현 완료로 표시하지 않는다.

## 반환 필드

| 필드 | 처리 |
|---|---|
| incident_id·agent_run_id | 같은 사건의 diagnosis/ok 실행 영수증과 연결. 실제 DB 존재·정상 종료는 서버가 재검사 |
| verified_facts | 수치·표본·공급원 상태·관측 범위·직전 30초의 허용 필드와 재계산한 영향 요약 |
| hypotheses | capacity·duplicate_work·route_upstream 원인을 가설로 표시. 사실로 확정하지 않음 |
| unknowns | 불확실 원인·미확인 큐/처리 한도·직전 구간의 정상 여부 등을 고정 코드로 표시 |
| evidence_refs | 검증된 rqm_ 지표 ID 목록. 누락·중복·다른 형식 거부 |
| affected_features | 이번 변환에서는 빈 목록. 모델이 영향 기능을 임의로 확정하지 않음 |

모델 reason·원출력·질문·목적지·예외 원문은 전달하지 않는다. 임의의 추가 필드는 복사하지 않고, 수치 필드의 문자열·불리언·음수·NaN/Infinity·잘못된 비율은 거부한다. 직전 구간은 정상으로 확정하지 않으며 health_status를 unverified_pre_detection_window로 유지한다. 모델이 실패했거나 유효한 진단이 없으면 진단 저장 자료를 만들지 않는다. uncertain은 정상적인 불확실 판단이므로 가설 없이 미확인 항목으로 남길 수 있다.

## 검증

main `3f83785` 반영 코드와 `dayoung c4fa897` 이후의 본 변경 작업본을 WSL Python 3.14에서 시험했다. 새 모듈·시험은 본 증빙과 같은 커밋에 보존한다.

```sh
python -m pytest backend/tests/agents/test_diagnosis_record.py \
  backend/tests/agents/test_healing_worker_adapter.py \
  backend/tests/agents/test_healing_service_adapter.py \
  backend/tests/agents/test_healing_flow.py \
  backend/tests/agents/test_healing_input.py -q --tb=short

# 별도 일회용 PostgreSQL 001~035의 TEST_DB_URL·TEST_DB_APP_URL 지정
python -m pytest backend/tests/api/test_a2_agent_local.py -q --tb=short
```

- 첫 묶음: **62 passed, 5 subtests passed**. 근거·실행 ID·수치 검증, 모델 원문 제외, 중첩 직전 구간 필드 제한과 기존 흐름을 확인했다.
- DB 묶음: **5 passed**. 기존 기록 저장 콜백 시험을 확장해 incident_diagnostics의 Diagnosis 실행 ID·가설·근거를 직접 조회하고, 이후 Recovery ID의 A19 예약을 확인했다. 제출자는 합성 운영자이고 판단은 고정값이다.
- 두 묶음 모두 라이브러리 경고 1건과 pytest-asyncio 설정 안내가 있었다. 기존 44건·5건 결과에 합산하지 않는다.
- 실제 모델·외부 공급원·공용 DB·자동 워커를 사용하지 않았고, 시험 후 일회용 DB를 정지했다.

현재 워커용 진입점은 모델 판단·제안 준비 뒤 실행 기록을 저장한다. 진단 자료 반환도 그 순서 안에서 이뤄진다. Diagnosis 진단 저장 뒤에만 Recovery 모델을 시작하는 실행 순서로 변경한 것은 아니다. 제안 후보가 있어도 워커의 진단 저장 실패가 발생하면 제출하지 않아야 한다.
