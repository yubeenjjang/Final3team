# Auto-Healing STEP 5-5: HTTP·워커 W48 정책 통일

## 기준과 변경

- 기준: `origin/yubeen 8fafcde3`. 기존 STEP 5-4와 팀원 변경은 보존했다.
- HTTP의 전역 `HealingService`를 `MockA2Policy`에서 `W48RecoveryPolicy`로 전환했다. A18 조회, A19 제출, 예약 선점은 `HealingService`의 동일한 `_evaluate`를 사용한다.
- 전용 워커는 기동 시 W48 정책을 한 번 구성해 판단 파사드와 R2 실행기의 동시성·대기열 한도에 동일하게 전달한다.
- Docker Compose의 API와 전용 워커에 `HEALING_R2_MAX_CONCURRENCY`, `ROUTE_QUEUE_MAX`를 같은 값으로 전달한다. 별도 프로세스로 실행할 때에도 두 값을 일치시켜야 한다.
- `MockA2Policy` 클래스는 이를 명시적으로 생성하는 개발·시험 코드용으로 유지한다. 운영 HTTP 경로의 기본 정책으로 사용하지 않는다.
- 인증 역할, Idempotency-Key, 사건 선점 토큰, A19 증빙 검사, 예약 재판정 및 R2 안전 한도는 변경하지 않았다.

## 확인 범위

- 모의 저장소의 동일 사건·관측값에 대해 HTTP A18과 워커 A18을 허용 1건, 차단 3건(상류 지연·표본 부족·중복 요청)으로 비교했다. 정책 설정 시험을 포함해 **5건 통과**했다.
- HTTP 인증 및 A19 기존 회귀는 **30건 통과, DB 조건 5건 건너뜀**이었다.
- B1 규칙 판단과 Agent 실행 기록 분리의 Docker 없는 집중 시험 **2건 통과**.
- 원격 반영 전 최종 모의 격리 회귀: HTTP A18 비교·HTTP 인증/A19 기본 계약·B1 집중 시험 **37건 통과, 일회용 DB 시험 1건 제외**.
- 일회용 PostgreSQL에서 HTTP A18→A19 제출·멱등 재전송→워커 예약 선점→중복 제출 차단을 시험하도록 추가했다. 이 컴퓨터에서는 Docker 명령이 응답하지 않아 실행을 중단했으므로 DB 통합 결과는 **미검증**이다.
- 실제 모델, 외부 경로 API, 공용 DB/API 및 실부하 성능 비교는 이 시험에 포함되지 않는다.

## 다영님 교차 검증 명령

저장소 루트에서 실행한다. 모든 시험은 `backend/tests/conftest.py`의 외부 소켓 차단·모의 제공자 설정을 적용한다.

```bash
PYTHONPATH=backend uv run --no-project \
  --with-requirements backend/api/requirements.txt \
  --with-requirements backend/requirements-dev.txt \
  python -m pytest backend/tests/healing/test_w49_w50_step5_5_policy_parity.py \
  backend/tests/api/test_healing.py -q
```

Docker가 준비되지 않은 곳에서는 `-k 'not disposable'`을 붙여 DB 통합 시험을 제외하고 A18 비교부터 재현할 수 있다. DB 통합 시험은 아래처럼 단독 실행한다.

```bash
PYTHONPATH=backend uv run --no-project \
  --with-requirements backend/api/requirements.txt \
  --with-requirements backend/requirements-dev.txt \
  python -m pytest \
  backend/tests/healing/test_w49_w50_step5_5_policy_parity.py::test_http_a18_a19_and_worker_claim_share_policy_on_disposable_db -q
```

일회용 DB 시험은 로컬 Docker의 `pgvector/pgvector:pg17` 이미지와 루프백 포트를 사용한다. 기존 DB·볼륨은 사용하지 않는다. 정책 한도를 바꾼 환경에서는 HTTP와 워커에 동일한 `HEALING_R2_MAX_CONCURRENCY`·`ROUTE_QUEUE_MAX` 값을 전달한다.
