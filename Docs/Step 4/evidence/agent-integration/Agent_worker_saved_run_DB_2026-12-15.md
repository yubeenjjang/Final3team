# 워커용 Agent 진입점의 실행 기록 DB 저장과 A19 예약

## 실행 기준

main `3f83785` 반영 제품 코드 `248059e`에 `8fe0ded`의 워커 진입점을 사용했다. 이번 커밋에 보존한 `backend/tests/api/test_a2_agent_local.py` 보완본을 WSL Python 3.14·일회용 PostgreSQL 17(001~035)에서 실행했다. 공용 DB·외부 공급원·실제 모델은 사용하지 않았다.

```sh
python -m pytest backend/tests/api/test_a2_agent_local.py -q --tb=short
```

일회용 DB의 관리자·앱 계정을 TEST_DB_URL·TEST_DB_APP_URL로 주입했다. 결과는 **5 passed**, 라이브러리 사용 중단 예정 경고 1건과 pytest-asyncio 기본 루프 범위 안내였다. 기존 3건과 신규 DB 연결 2건이며 다른 집중 시험 수와 합산하지 않는다.

## 확인 결과

- 고정 판단으로 준비한 Diagnosis·Recovery 결과를 시험용 저장 콜백이 agent_runs에 각각 커밋했다. 두 행의 status=ok와 ended_at 존재를 DB에서 확인했다.
- 반환된 실제 Recovery 실행 ID를 A19 내부 함수에 전달했다. 서버가 같은 사건의 정상 종료 Recovery 실행으로 인정해 decided_by=recovery_agent를 반환했고 계획에도 해당 ID가 저장됐다.
- 같은 본문·키 재제출의 영수증이 같았으며 계획 1건·예약 1건·적용 0건을 확인했다.
- 두 번째 저장 콜백이 예외를 내도록 주입했을 때 진입점은 agent_run_save_failed와 본문/제출 후보 없음으로 종료했다. Diagnosis 기록 1건만 남고 계획·예약·적용은 각각 0건이었다. 실제 DB 연결 장애를 재현한 시험은 아니다.

## 범위 제한

저장 콜백은 시험 파일 안에서 기존 테이블에 직접 INSERT한다. 오현님 제품 저장 인터페이스가 구현·연결됐다는 뜻이 아니다. 제출자는 합성 운영자 계정이며 내부 서비스 신원·인증·권한 계약을 대신하지 않는다. 사건 생성 후 자동 워커 기동·선점·기록 저장 재시도 멱등성·실제 적용·5분 복귀도 검증 범위 밖이다. 시험 종료 후 일회용 DB 컨테이너를 정지했다.
