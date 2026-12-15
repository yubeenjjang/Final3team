# Agent 어댑터와 실제 실행 기록·진단·자동 제출 함수 연결

## 실행 코드 조합

- main 기준 `3f83785`, Agent `dayoung 92f35c5`.
- API 저장·제출 서비스와 저장소: `ohyun 0782ccd`의 `backend/api/services/healing.py`, `backend/api/repositories/healing.py`.
- 이번 커밋에 보존한 `backend/tests/api/test_healing_agent_backend.py` 및 기존 `test_a2_agent_local.py`.
- 별도 시험 경로에 위 코드만 조합했다. 현재 작업 브랜치의 API 파일을 수정하거나 팀원 브랜치를 통째로 병합하지 않았다. 순수 main 기준 결과가 아니다.

## 명령과 결과

WSL Python 3.14, 일회용 PostgreSQL 17·001~035. TEST_DB_URL·TEST_DB_APP_URL은 해당 일회용 DB로만 지정했다.

```sh
uv run --python 3.14 --with-requirements backend/api/requirements.txt \
  --with-requirements backend/requirements-dev.txt python -m pytest \
  backend/tests/api/test_healing_agent_backend.py \
  backend/tests/api/test_a2_agent_local.py -q --tb=short
```

**13 passed**: 신규 연결 8건·기존 회귀 5건이다. [실행 로그](Agent_backend_contract_2026-12-15.txt)에 라이브러리 경고 1건·pytest-asyncio 설정 안내를 함께 보존했다. 최초 12건 통과 뒤 미완료 실행 사례를 추가해 13건을 재실행했다. API 저장·제출 함수가 없는 main에서는 새 모듈을 건너뛰도록 했으며, 건너뜀을 연결 성공으로 집계하지 않는다.

병합 전 현재 작업 경로에서도 새 연결 모듈과 test_diagnosis_record.py를 함께 실행해 18건 통과·연결 모듈 1건 건너뜀을 확인했다. 이 결과는 위 13건의 실제 DB 연결 결과와 별도이며, 신규 API가 없는 환경의 수집 호환성 확인이다.

## 확인한 순서

1. prepare_healing_job에 persist_run=healing.record_agent_run을 연결했다. 실제 실행 기록 2개가 커밋되고 영수증을 받았다.
2. job의 diagnosis_record를 기존 record_diagnosis에 전달했다. 같은 인자로 재전송해도 진단은 1건이었다.
3. submission_candidate의 Recovery ID와 합성 서비스 신원 UUID를 submit_agent_plan에 전달했다. decided_by=recovery_agent, 실행 상태는 scheduled_by_policy_gate였다.
4. 같은 판단의 키·본문·실행 ID로 재전송했을 때 같은 영수증과 계획·예약 각 1건을 유지했다. 저장 콜백에 원래 시작·종료 시각과 같은 기록을 다시 보내도 두 실행 ID는 그대로였다.
5. DB 최종 건수는 실행 기록 2·진단 1·계획 1·예약 1·실제 적용 0건이었다. 제출 신원 UUID가 계획에 저장된 것도 직접 조회했다.

## 실패·거부 확인

| 조건 | 결과 |
|---|---|
| Recovery 실행 기록 저장 예외 주입 | 제출 후보 없음. Diagnosis 실행·진단 각 1건, 계획·예약·적용 0건 |
| 진단 저장 예외 주입 | 시험 호출자가 즉시 중단해 제출 함수 호출 0건. 실행 기록 2건만 있고 진단·계획·예약·적용 0건 |
| 자동 제출의 실행 ID 없음 | 422, 계획·예약·적용 0건 |
| 다른 사건의 Recovery ID | 422, 해당 사건의 계획·예약·적용 0건 |
| Diagnosis 역할의 ID | 422, 계획·예약·적용 0건 |
| 종료 시각 없는 Recovery ID | 422, 계획·예약·적용 0건 |
| 실패 상태의 Recovery ID | 422, 계획·예약·적용 0건 |
| 이미 제출한 Recovery ID로 새 멱등 키 제출 | 409 AGENT_RUN_ALREADY_SUBMITTED, 기존 계획·예약 각 1건 유지 |

두 저장 실패는 콜백/함수 예외를 주입한 것이며 실제 DB 단절 시험이 아니다. 미완료 행은 종료 기록 API로 만들 수 없어 시험 DB에 직접 넣었다. 실제 모델 판단 재실행은 새 시작 시각·실행 ID로 구분해야 하며, 이번 재전송은 기존 기록·결정 재사용 시험이다.

## 태경님 교차 검증

태경님이 `dayoung 2bd7bc6` + `ohyun 0782ccd`의 Healing 서비스·저장소를 조합해 일회용 DB(001~035)에서 위 13건을 재현했다고 공유했다. [tk 4ae77a5의 가드레일 설계서 SEC-05·B-5](https://github.com/yubeenjjang/Final3team/blob/4ae77a5/Docs/Step%205/놀다가_AI_보안_가드레일_설계서.md)에서 내부 함수·DB 연결 13건의 재현과 워커·HTTP 검증 대기 표기를 확인했다.

추가로 같은 조합에서 오현님 Healing DB 시험 66건 통과와, main에서 새 연결 시험이 건너뛰어지는 것을 확인했다고 전달받았다. 66건은 이번 직접 실행 결과가 아니라 담당자 공유 결과이며, 해당 원본 로그·전체 명령·시험 목록은 별도 확인 전이다. 13건과 66건은 시험 구성이 다르므로 79개 고유 시험 통과로 합산하지 않는다. 재현 13건도 최초 실행 13건과 합쳐 고유 시험 26건으로 세지 않는다.

이 교차 검증은 함수·DB 연결의 재현 근거를 보강한다. main 병합·전용 워커·HTTP 권한 경계·실제 적용·5분 정상 복귀의 검증을 대신하지 않는다.

## main 병합 후 재시험

저장·제출 API가 main `aa88150`에 병합된 뒤, dayoung에 반영한 커밋 `f462a23` 전체를 git archive로 별도 시험 경로에 풀어 위와 같은 두 시험 파일을 실행했다. 이전처럼 API 파일을 별도 브랜치에서 덮어씌우지 않았다. 일회용 PostgreSQL 17·001~035에서 **13 passed**, 라이브러리 경고 1건·pytest-asyncio 안내를 확인했다. [재시험 로그](Agent_backend_main_retest_2026-12-15.txt).

이는 최신 main API와 개인 브랜치 Agent·시험을 합친 결과다. Agent 변경이 전부 main에 병합됐거나 순수 main 전체 회귀가 통과했다는 뜻은 아니다. 기존 13건의 재실행이므로 통과 수를 합산하지 않는다. 시험 후 일회용 DB는 정지했다. 전용 워커 코드는 yubeen `9d6138a`에서 아직 확인되지 않았다.

## 아직 확인하지 않은 범위

고정 Diagnosis·Recovery와 합성 A-2 사건·모의 정책을 사용했다. 내부 서비스 신원 UUID 인자와 DB 기록은 확인했지만 서비스 계정 발급·인증·네트워크 권한 경계를 확인한 것은 아니다. HTTP 자동 제출 엔드포인트·운영자 화면을 호출하지 않았다.

사건 자동 전달·전용 워커 선점·프로세스 재시작·실제 조치 적용·응답 유실 후 실제 적용 정확히 1건·5분 정상 복귀·원복·관리자 화면은 별도 통합 범위다. 진단 저장 실패 시 중단은 시험 호출 순서로 확인했으며 실제 워커 구현을 검증한 것은 아니다. 공용 DB·외부 API·실제 LLM은 사용하지 않았고 시험 후 일회용 DB를 정지했다.
