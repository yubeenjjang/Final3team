# A-2 DB 관측값에서 Agent 제안과 A19 예약까지

## 기준과 범위

- 제품 코드: main `3f83785` 반영 dayoung `248059e` 스냅샷. 시험 파일은 dayoung `a159c58` 기준이며 해당 제품 코드와 동일하다.
- Python 3.14, WSL, 일회용 PostgreSQL 17 및 001~035 적용 환경.
- 실제 서비스 함수·DB 정책 관문·예약 저장 사용. 관측 자료는 합성 자료이고 Diagnosis·Recovery 판단은 고정 응답이다. 실제 모델·외부 공급원·공용 DB는 사용하지 않았다.
- 자동 제출자 계약을 검증한 시험이 아니다. 합성 운영자 계정으로 서버 함수를 명시적으로 호출했다.

## 실행과 결과

```sh
python -m pytest backend/tests/api/test_a2_agent_local.py backend/tests/api/test_healing_postgres.py::test_http_auth_and_reservation_rls -q --tb=short
```

`TEST_DB_URL`과 `TEST_DB_APP_URL`은 일회용 DB의 관리자·앱 계정으로 지정했다. 둘 다 `postgresql+psycopg` 드라이버를 사용했다. 실제 주소·인증값은 기록하지 않는다.

결과: **4 passed**, 라이브러리 사용 중단 예정 경고 1건. pytest-asyncio 기본 루프 범위 설정 경고도 출력됐다.

1. DB 사건 → build_diagnosis_input → Diagnosis·Recovery → A18 재확인 → A19 요청 본문 → submit_plan 연결 성공. 합성 관측 요청 60건·유효 완료 54건이 Agent에 유지됐다.
2. 동일 멱등 키·동일 본문 재제출 시 plan_id와 attempt_id 유지, 계획 1건·예약 1건. 적용 기록은 0건이다.
3. 다른 사건 근거·빈 근거·금지 R1 제출 차단, 계획·예약·적용 기록 0건. 같은 키의 다른 본문은 IDEMPOTENCY_CONFLICT로 차단됐다.
4. 장애 직전 30초 값·지속 시간·미확인 동시 처리 한도가 Diagnosis에 전달됐다. 불확실 판단 시 A19 본문을 만들지 않았다. HTTP 권한 및 예약 RLS 시험도 통과했다.

## 실행 이력과 한계

처음 넓은 범위 45건은 44건 통과·1건 실패였다. 실패는 시험 연결 URL을 asyncpg로 잘못 지정해 동기 권한 시험에서 모듈을 찾지 못한 실행 설정 문제였다. 드라이버를 바로잡은 반복 실행은 37건 통과·8건 실패였다. 같은 격리 DB에 남은 고정 시각 지표가 이미 다른 사건에 연결되어 있어 재사용 시험들이 충돌했다. 이 반복 실행을 전체 회귀 통과로 집계하지 않는다. 이후 실행별 합성 사건을 만드는 Agent 시험 3건과 HTTP 권한 시험 1건을 집중 실행해 위 4건 통과를 확인했다.

서버가 실제 요청에서 연속 수집한 관측값과 실제 모델을 함께 실행한 시험, 자동 제출자·agent_run_id 계약, 실제 조치 적용 1건, 응답 유실 후 실행기 재처리, 5분 지속 정상 복귀는 이번 결과에 포함하지 않는다. A19 예약은 조치 실행 완료가 아니다. 시험 후 일회용 DB 컨테이너는 정지했다. 제품 코드는 수정하지 않았다.
