# 전용 Healing Worker 공유 코드 재현

## 기준과 실행

제품 코드는 `yubeen dd6a666cdf3167846109fb1424571cc96de88f25`다. 해당 고정 커밋의 backend·Docs·docker와 환경변수 예시를 임시 경로에 추출했다. `dayoung`에 워커 코드를 병합하거나 공용 DB를 변경하지 않았다. 실제 `.env`는 복사하지 않았다. WSL Python 3.14에서 기존 conftest의 환경 격리와 모의 판단·모의 HTTP 응답을 사용했다.

```sh
uv run --no-project --with-requirements backend/api/requirements.txt \
  --with-requirements backend/agents/requirements.txt \
  --with-requirements backend/requirements-dev.txt python -m pytest \
  backend/tests/healing backend/tests/api/test_healing.py \
  backend/tests/agents/test_healing_worker_adapter.py -q --tb=short
```

**84건 통과·실패 0건·건너뜀 0건**, 25.50초. 사용 중단 예정 경고 1건과 pytest-asyncio 안내가 있었다. [원출력](Healing_Worker_dd6a666_재현_출력.txt)을 보존했다. 기존 31건 등의 부분 시험이나 유빈님 최초 84건과 합산하지 않는다.

시험 코드가 루프백에 연결한 새 일회용 PostgreSQL 17 pgvector·Redis를 사용한다. 마이그레이션 실행기로 001~037 적용과 내부 서비스 DB 역할 연결을 준비하고 시험 종료 후 해당 임시 컨테이너를 정리한다. 실제 모델·외부 공급원 API 호출은 없었다.

## 확인 범위

| 단계 | 확인 내용 | 범위 제한 |
|---|---|---|
| 사건 선점·Agent 호출 | AutoHealingWorker가 사건을 선점하고 prepare_healing_job 호출, 저장 콜백에 claim_token 전달 | 합성 과부하 사건. 이번 묶음은 실제 사용자 부하로 감지된 자연 장애 시험이 아님 |
| 기록·진단·제출 | Diagnosis/Recovery 실행 기록, 진단 저장 후 같은 사건의 정상 Recovery ID로 submit_agent_plan 호출 | 저장 실패·선점 상실이면 제출 차단. 내부 함수 경로이며 HTTP A19 인증 시험은 아님 |
| 재전송·재기동 | 같은 결정의 멱등 키·실행 ID 재사용, Redis 체크포인트 유실 시 DB 계획 재조회 | 실제 모델을 다시 호출해 같은 결과인지 시험한 것은 아님 |
| 실제 시험용 R2 적용 | 예약 후 Redis 기반 R2 토글 적용, DB 적용 기록, 기존 설정 복원·종료 | 실제 공급원 API 부하에 대한 성능 개선을 뜻하지 않음 |
| 실제 워커 프로세스 | python -m api.jobs.healing_worker 기동·자동 처리·안전 종료 | 이번 재현은 OS 프로세스 시험 포함. 실제 nol-agents 이미지 빌드·컨테이너 실기동을 재현한 것은 아님 |
| 모델 함수 연결 | generate_diagnosis/generate_recovery와 기존 어댑터 연결, 모의 HTTP 응답으로 실행 | 실제 LLM 시험 아님. 모델 실패 시 안전 보류, 워커 추가 재시도·B1 자동 전환 없음 |
| 운영 모드 | prod에서 mock 판단 기동 거부, 실제 모델 모드의 키 누락 거부 | 실제 운영 배포 완료를 뜻하지 않음 |
| 300/360/420초 | 정상 조건 300초·조치 한도 360초·안전 TTL 420초, 창 정렬과 만료·원복 분기 | 가상 시각과 지표 시계열을 사용한 판정 시험. 실제 300초 정상 복귀 실측이 아님 |

워커는 W48HealingServiceFacade를 통해 W48 정책을 적용한다. HTTP A18/A19 기본 서비스는 아직 MockA2Policy이므로 정책 통일은 별도 담당자 작업이다. 서비스 신원 UUID 전달과 DB 역할 연결은 확인했지만 이를 HTTP 권한 검증 완료와 혼용하지 않는다.

## 결과서 반영과 후속

기존 “전용 워커 공유 전” 상태를 “yubeen 공유 코드에서 자동 흐름 재현, main 병합 전”으로 갱신한다. 고정 판단과 모의 HTTP의 차이, 실제 워커 프로세스와 Docker 컨테이너의 차이, 시간 가속과 실제 경과 시간의 차이를 유지한다.

남은 항목은 HTTP·Worker 정책 통일, 실제 LLM의 원인·조치 판단, 실제 시간 300초 지속 정상 복귀, 같은 부하의 B0/B1/M1 비교와 최종 통합 검증이다. 추가 유료 호출은 이번 재현에 포함하지 않았다. 최초 1차 제출본 e2aae95의 고정 내용은 변경하지 않고 후속 결과로 추가한다.
