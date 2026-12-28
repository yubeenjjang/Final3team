# Healing Worker 어댑터 계약 점검·인계

## 확인 기준

`main edcda31`을 개인 브랜치에 반영하고 신규 경계 시험 3건을 추가했다. 서버 선점 계약은 `ohyun 5de3e83`의 `max_hold`·`hold_until`을 포함한다. Agent·서버 호출 형식과 제품 코드는 변경하지 않았다. 새 일회용 PostgreSQL 17 pgvector에서 실행기로 001~037을 적용했다. 공용 DB와 실제 모델은 사용하지 않았다.

## 입력·출력

`prepare_healing_job(incident_id, service=healing, diagnosis_judge=..., recovery_judge=..., persist_run=...)`의 기존 형식을 유지한다. `claim_token`·서비스 신원·멱등 키는 워커만 보유하며 Agent 입력·반환값·모델에 넣지 않는다.

```python
from functools import partial

job = prepare_healing_job(
    incident_id, service=healing,
    diagnosis_judge=diagnosis_judge, recovery_judge=recovery_judge,
    persist_run=partial(healing.record_agent_run, claim_token=claim_token),
)
if job["diagnosis_record"] is not None:
    # 예외면 다음 제출 단계로 넘어가지 않는다.
    healing.record_diagnosis(**job["diagnosis_record"], claim_token=claim_token)
if candidate := job["submission_candidate"]:
    healing.submit_agent_plan(
        candidate["incident_id"], candidate["body"],
        agent_run_id=candidate["agent_run_id"],
        submitted_by=service_identity, idempotency_key=decision_key,
        request_id=request_id, claim_token=claim_token,
    )
```

위 코드는 유효 선점 중인 워커의 순서 예시이며 갱신·중단·재기동 구현을 대신하지 않는다. 진단이 필요한 후보인데 `diagnosis_record`가 없으면 워커는 제출하지 않는다. 후보의 실행 ID는 같은 사건의 정상 종료된 Recovery여야 하며 서버가 다시 검사한다. `agent_runs`는 저장 영수증만 담고, `diagnosis_record`는 아직 저장하지 않은 인자다. 후보 반환은 예약 성공이 아니다.

## 실패·재시도 경계

| 상황 | 확인된 동작 / 워커 요구사항 |
|---|---|
| 실행 기록 저장 예외·영수증 불일치 | 어댑터가 제출 후보와 a19_body를 제거. 정상 후보로 재해석하지 않음 |
| 저장 콜백에서 선점 상실 | 어댑터는 일반 저장 실패 사유 `agent_run_save_failed` 반환. 워커 콜백 또는 갱신 루프가 원래 409를 감지해 작업 중단. 이 문자열만으로 저장 장애와 만료를 구분할 수 없음 |
| 후보 반환 후 진단 저장 전 만료 | 서버의 진단 저장 409. A19 호출로 넘어가지 않음 |
| 진단 저장 후 A19 직전 만료 | 서버가 A19를 409로 거부. 저장된 진단은 유지되지만 계획·예약은 추가되지 않음 |
| 같은 선점의 일시 저장 오류 | 기존 결과·시작 시각·실행 ID를 재사용. 이미 반환된 diagnosis_record를 재전송. 모델을 다시 호출하면 새 판단이 되므로 자동으로 같은 재시도로 보지 않음 |
| 동일 결정 제출의 응답 유실 | 같은 Recovery ID·본문·멱등 키로 재전송. 프로세스 재시작 뒤에도 키를 유지하는 방식은 워커가 구현 |
| 만료·재선점·해제 후 연장 실패 | 서버 409를 받은 작업의 저장·제출 중단. 다른 선점자의 작업은 해제하지 않음 |
| 연장 시 상한 도달 | lease_expires_at == hold_until이면 추가 갱신 종료. 상한 도달 예고와 실제 만료를 구분하고 실제 만료 이후 저장·제출 중단 |

관측 조회와 모델 판단은 제안 준비 단계이며, 실행 기록 저장은 그 뒤에 수행된다. 어댑터 자체는 모델 호출 중 선점을 감시하지 않는다. 워커의 갱신 루프·취소 신호와 서버의 쓰기 경계 검사를 함께 연결해야 한다. 이미 후보가 메모리에 남아 있어도 서버가 만료된 토큰을 거부한다.

## 실행 결과

후속 대조 정정: 아래 31건은 기존 실행 기록이다. 연결된 출력 파일에 정상 pytest 결과 대신 WSL 실행 오류와 깨진 문자가 저장된 것을 확인했다. 이 출력은 유효 증빙으로 사용하지 않는다. 새 격리 DB에서 재실행하고 정상 원출력을 확보해야 하며, 정정 시점에 DB 재실행을 완료한 것은 아니다.

재확인 완료: `dayoung bd2d1c5` 코드에서 새 임시 PostgreSQL 컨테이너에 001~037을 적용하고 같은 세 시험 파일을 실행해 **31건 통과·실패 0건·경고 1건(2.38초)**을 확인했다. pytest-asyncio 안내도 있었다. [보존 실행기](Healing_Worker_격리DB_재실행.sh) 자체로 확인한 신규 실행이며 이전 결과와 합산하지 않는다. 출력 파일은 이번 정상 UTF-8 로그로 교체했다. 공용 DB·실제 모델·실제 공급원 호출은 없었고 실행기 종료 시 임시 컨테이너를 정지했다.

저장소 루트의 WSL/Linux에서 `bash "Docs/Step 4/evidence/auto-healing/healing-worker/Healing_Worker_격리DB_재실행.sh"`로 실행한다. Docker·python3·uv가 필요하며 실행기는 `/home/dy/.local/bin/uv`를 사용하므로 다른 환경에서는 해당 경로를 맞춘다. DB 이미지는 `HEALING_TEST_DB_IMAGE`로 지정할 수 있고 기본값은 `pgvector/pgvector:pg17`이다. 이번 실행은 기존 로컬 pgvector 이미지를 이 변수로 지정했다. 임시 DB는 포트를 공개하지 않으며 생성한 컨테이너 안에서만 시험한다.

```bash
python -m pytest backend/tests/api/test_healing_agent_claim.py \
  backend/tests/api/test_healing_agent_backend.py \
  backend/tests/agents/test_healing_worker_adapter.py -q --tb=short
```

**31건 통과·실패 0건**, 사용 중단 예정 경고 1건과 pytest-asyncio 안내가 있었다. [원출력](Healing_Worker_어댑터_최종인계_출력.txt)을 보존했다. 신규 3건은 후보 생성 후 진단 저장 전 만료, 진단 저장 후 제출 전 만료, hold_until 상한 도달·만료 후 차단이다. 기존 시험과 합쳐 재실행했으므로 과거 통과 수에 더하지 않는다.

첫 준비 시 기존 컨테이너의 새 DB는 전역 역할 중복으로 001 적용에 실패했다. 새 컨테이너 실행 스크립트의 참조 오류를 수정한 뒤 완전히 새 컨테이너에서 37개 적용과 위 시험이 통과했다. 시험 뒤 컨테이너를 정지했고 tmpfs DB는 보존하지 않았다.

실제 전용 워커·갱신 루프·재기동·내부 서비스 인증·조치 적용·5분 정상 복귀는 미실행이다. 1차 제출본의 고정 결과는 바꾸지 않고 이 기록을 후속 증빙으로 전달한다.
