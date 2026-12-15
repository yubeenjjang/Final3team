# Diagnosis·Recovery 워커 진입점 구현 기록

## 변경 범위

`backend/agents/healing_worker_adapter.py`의 `prepare_healing_job`을 추가했다. 기존 `prepare_a2_with_internal_service`를 사용하며 기존 호출자 동작은 바꾸지 않는다. 사건 선점·자동 기동·DB 저장·인증·실제 A19 제출·실행은 이 모듈에서 하지 않는다.

```python
result = prepare_healing_job(
    incident_id, service=healing,
    diagnosis_judge=diagnosis_judge,
    recovery_judge=recovery_judge,
    persist_run=save_execution_record,
)
```

`persist_run`은 워커가 주입하는 동기 콜백이다. 실행된 모델 판단마다 `incident_id`, `agent_name`, `started_at`, `ended_at`, `status`, `outcome`을 받는다. outcome에는 검증된 decision·cause·action·policy_version·evidence_refs 중 존재하는 필드만 담는다. 입력 전체·모델 원출력·예외 원문은 넘기지 않는다. status는 기존 DB 열거값 ok·timeout·schema_error·failed를 사용한다. 구조가 유효한 보류도 정상 실행이므로 ok일 수 있으며 조치 승인과 같은 뜻이 아니다.

콜백은 저장 커밋 후 `incident_id`, `agent_name`, `agent_run_id`, `status` 영수증을 반환해야 한다. 이것은 Agent 쪽 연결 제안이며 오현님 저장 인터페이스의 확정 계약이 아니다. ID는 백엔드가 발급하고 확인한다. 이번 구현은 영수증의 사건·역할·상태·ID 형식과 두 Agent의 서로 다른 ID를 확인하지만, 실제 DB 저장 여부를 직접 검증하지 않는다.

## 처리 순서와 책임

1. 관측 조회·입력 검증 → Diagnosis → A18 기반 Recovery → 최신 A18 재확인·제안 본문 생성은 기존 로직을 사용한다.
2. **제안 준비 후** 실제 호출된 Diagnosis·Recovery의 종료 기록을 순서대로 저장 콜백에 넘긴다. Diagnosis 저장 직후 Recovery를 시작하는 방식은 아니다. 저장 실패 시 이미 수행된 모델 호출을 취소할 수 없지만, 제출 후보는 제거한다.
3. 두 실행 모두 ok로 저장 확인되고 유효한 본문이 있을 때만 `submission_candidate={incident_id, agent_run_id, body}`를 반환한다. agent_run_id는 Recovery의 ID이다. 반환은 제출·권한 허가·실행 예약이 아니다.
4. 보류·실패·저장 오류·영수증 불일치 시 submission_candidate는 null이다. 저장 오류 시 a19_body도 제거한다. 실제 모델 호출이 없었던 단계를 실행 이력으로 만들지 않는다.
5. 워커는 재시도 시 기존 결과·실행 기록을 재사용할지 결정하고 같은 복구 결정의 멱등 키를 유지해야 한다. 이 모듈은 모델 재시도·ID 발급·멱등 키 생성을 하지 않는다. 저장 인터페이스의 재시도 멱등성은 별도 계약이 필요하다.
6. 실제 제출 시 서버가 Recovery 실행의 동일 사건·정상 종료·제출 신원·A18 최신 정책을 다시 검사해야 한다. 콜백의 영수증만으로 권한을 대신할 수 없다.

## 검증

Python 3.14, 외부 API·모델·DB 호출 없는 집중 시험:

```sh
python -m pytest backend/tests/agents/test_healing_worker_adapter.py backend/tests/agents/test_healing_service_adapter.py backend/tests/agents/test_healing_flow.py backend/tests/agents/test_healing_input.py -q --tb=short
```

**44 passed, 5 subtests passed**, 라이브러리 사용 중단 예정 경고 1건 및 pytest-asyncio 기본 루프 범위 안내가 출력됐다. 새 시험은 저장 실패(각 단계)·사건/역할/상태/ID 불일치·중복 실행 ID·불확실 진단·모델 실패·Recovery 시간 초과·금지 조치·정책 철회·관측 오류를 포함한다.

실제 워커 기동·저장 API·자동 제출 계정·A19 자동 제출·실제 조치 실행까지 연결한 시험은 아니다. 최초 41건 통과 뒤 경계 사례 3건을 추가해 44건을 재실행했다.
