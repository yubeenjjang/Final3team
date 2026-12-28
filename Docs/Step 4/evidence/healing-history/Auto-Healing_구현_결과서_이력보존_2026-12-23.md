# Auto-Healing 결과서의 이전 실행 이력 보존

2026-12-23 본문 정리 시 dayoung a3b49ec4의 아래 두 구간을 옮겼다. 실행 당시 코드·수치·한계를 그대로 보존한 이력이며 최신 main 재실행 결과가 아니다. 기존 332건 등 다른 묶음의 시험 수와 합산하지 않는다.

병합 직전 main 3c135e17의 전체 장문 본문은 [당시 원본](https://github.com/yubeenjjang/Final3team/blob/3c135e177814ca3f8eaaadadf231855704a5c585/Docs/Step%204/Auto-Healing_구현_결과서.md)에 보존돼 있다. 현재 결과서의 간결한 최신 본문과 이력을 구분한다.

## 1. 이전 main 및 409 브랜치 교차 검증

## 2. 최신 main 통합과 교차 확인

main **43b2d4db** 원본을 별도 추출해 기존 Healing 90건·응답 유실 1건, **91건 통과**를 재현했다. 여기에 제 Agent 연결 시험 한 개(2사례)만 추가해 **2건 통과**했다. 두 묶음 모두 실패·skip 0건이며, 팀장의 과거 332건과 합산하지 않는다. 판단은 고정 함수이고 실제 모델·외부 API 호출은 0회다.

| 확인 대상 | main 43b2d4db 확인 | 한계와 다음 확인 |
|---|---|---|
| 응답 유실·중복 적용 | fixture 포함, 같은 키의 계획·예약·시도 각 1건, 실제 Redis 신규 활성화 1회 | 워커 객체 재생성 시험. 실제 모델·워커 컨테이너 재기동 결합 시험 아님 |
| HTTP/워커 정책 | W48RecoveryPolicy 동등성·허용/거부 회귀 통과 | 정책이 허용하지 않은 미구현 조치를 열지 않음 |
| MTTR | 정상 복귀 이외 null. 일반 보류 3회 소진 종료의 실제 DB null 확인 | 과거 86bbd33a의 64초 기록은 보존 |
| 자연 종료 SQL | 원자성·실패 롤백·재시도·중복 종료 차단. B1 및 일반 Agent 보류의 자연 정상 종료 확인 | 합성 정상 시계열·평가 시각이며 실제 부하의 300초 유지 시험 아님 |
| 모델 설정 | 누락·빈 모델 시작 차단, 명시 모델 사용 회귀 통과 | 최신 main 실제 모델 재시험은 아직 미실행 |
| 일반 Recovery 보류 | 즉시 선점 해제, 다음 판단 +300초, 대기 중 idle, 3회 소진 unresolved·예약/시도 0·종료 이벤트 1건 | 입력 재조회 3회 확인. 새로운 실관측 창 반영과 실제 LLM 재판단은 별도 |
| 409 중복 제출 분류 | 중복 거부는 유지. DUPLICATE_PLAN·AGENT_RUN_ALREADY_SUBMITTED가 claim_lost_409로 분류됨 | yubeen ba3b8716에서 구분·동일 토큰 해제 및 새 소유자 선점 보존 확인. 당시 main 0c195a30에는 미반영. 이후 main c80e4b06의 수정 코드 존재 확인(전체 Healing 재실행과 구분) |

[최신 main 보류 연결·회귀 증빙](https://github.com/yubeenjjang/Final3team/blob/dfe1ddfd74e288536dc6edf8799dba9c57d5fc6a/Docs/Step%204/evidence/healing-worker/Healing_main43b2d4db_%EB%B3%B4%EB%A5%98%EC%97%B0%EA%B2%B0_%EA%B5%90%EC%B0%A8%EA%B2%80%EC%A6%9D_2026-12-21.md). DB는 새 일회용 PostgreSQL 17(pgvector), Redis 7, 001~040이다. 추가 두 사례의 재시도 가능 시각과 합성 정상 30개 창을 제어했으므로 실제 5분 대기·실부하 복구 시간으로 쓰지 않는다.

[이전 main 8615fc6d의 35건·MTTR DB 관찰](https://github.com/yubeenjjang/Final3team/blob/dfe1ddfd74e288536dc6edf8799dba9c57d5fc6a/Docs/Step%204/evidence/healing-worker/Healing_main8615fc6d_%EA%B5%90%EC%B0%A8%EA%B2%80%EC%A6%9D_2026-12-21.md)은 당시 범위로 보존한다. 이전 main e518253의 미반영 상태와 86bbd33a 실제 모델 제한 시험은 [당시 보완 결과서](https://github.com/yubeenjjang/Final3team/blob/dfe1ddfd74e288536dc6edf8799dba9c57d5fc6a/Docs/Step%204/evidence/Auto-Healing_dayoung_%EA%B2%B0%EA%B3%BC%EC%84%9C_2026-12-21.md), [통합 전 점검](https://github.com/yubeenjjang/Final3team/blob/dfe1ddfd74e288536dc6edf8799dba9c57d5fc6a/Docs/Step%204/evidence/Auto-Healing_%ED%94%BC%EB%93%9C%EB%B0%B1_%ED%86%B5%ED%95%A9%ED%8C%90%EC%A0%90%EA%B2%80_2026-12-18.md), [실제 모델 제한 시험](https://github.com/yubeenjjang/Final3team/blob/dfe1ddfd74e288536dc6edf8799dba9c57d5fc6a/Docs/Step%204/evidence/healing-worker/Healing_86bbd33a_%EC%8B%A4%EC%A0%9C%EB%AA%A8%EB%8D%B8_%EC%A0%9C%ED%95%9C%EC%8B%9C%ED%97%98_2026-12-21.md)에 남긴다. 과거 시험을 최신 main에서 재실행한 것으로 소급하지 않는다.

### 12/22 후속 브랜치: 409 분류 수정

**yubeen ba3b8716** 원본에서 Healing **105건**(409 분류 9건 포함)과 별도 A19·선점 DB **8건**을 교차 검증했다. 최종 실패·skip 0건이며 main 43b2d4db의 이전 수치와 합산하지 않는다. 중복 거부는 `duplicate_rejected`, 실제 선점 상실은 `claim_lost_409`로 구분하고, 재선점한 다른 워커의 토큰은 보존했다. 실제 A19 거부와 워커 분류는 별도 시험이며 하나의 전 과정 실행으로 표시하지 않는다.

최초 모델명 누락 환경에서는 104건 통과·1건 실패했고, 모의 환경에 모델명만 명시해 새 DB·Redis로 재실행했다. 제품 변경·유료 호출은 없었다. 시험 당시 DB는 040, 원격 main은 0c195a30(이 수정 미반영)이었다. 이후 c80e4b06에서 동일 분류 수정 코드가 포함됐음을 확인했다. [409 교차 검증·최초 실패·최종 출력](https://github.com/yubeenjjang/Final3team/blob/2fbd936ab389402fca02c705e918fd86193affe9/Docs/Step%204/evidence/healing-worker/Healing_ba3b8716_409%EB%B6%84%EB%A5%98_%EA%B5%90%EC%B0%A8%EA%B2%80%EC%A6%9D_2026-12-22.md)은 결과서 선별 반영 시 JSON·출력과 함께 반영해야 한다.


## 2. 기존 12/21 통합 기록

### Auto-Healing 최종 통합 반영 및 회귀 검증 (12/21)

`origin/main` `60886564` 기준으로 선별 반영(`c7a34feb`, `1732048b`, `bdd1082a`, `a02a9ce9`)을 유지한 통합 작업(`codex/autohealing-final-1221`)의 신규 검증 결과다. 기존 `86bbd33a` 제한 시험의 과거 기록(미복구 `mttr_s=64` 포함) 및 이전 증빙은 변경하지 않고 그대로 보존하며, 아래 신규 회귀 결과와 구분한다.

- 반영된 핵심 수정:
  - 자연 종료 시 `healing_store.set_status`/`append_event` 공통 경로 사용(`healing_worker.py`)
  - 미복구 종료(`unresolved` 등) 시 `mttr_s=None` 저장, 정상 복구(`normal_recovered`) 시에만 MTTR 산출(`services/healing.py`)
  - HTTP 서비스와 워커의 정책을 `W48RecoveryPolicy`로 통일(`services/healing.py`), 관련 PostgreSQL 회귀 시험 4건(`test_healing_postgres.py`)을 `W48RecoveryPolicy` 계약에 맞게 정렬
  - `HEALING_JUDGE_MODE=llm` 실행 시 `OPENAI_MODEL` 빈 값·공백 시작 차단(`healing_worker.py`)
  - DB 쿼리/제약/스키마 오류(`22`/`23`/`42`)를 503 재시도 대상에서 분리해 500 `HEALING_STORE_QUERY_INVALID`로 반환(`repositories/healing.py`)
- 검증 환경: 일회용 PostgreSQL(`001`~`040` 마이그레이션 적용)·일회용 Redis, 모의 판단(`HEALING_JUDGE_MODE=mock`). 실제 LLM·외부 API 호출 및 운영 DB/기존 볼륨 변경 없음.
- 신규 회귀 결과(모두 `0 failed / 0 skipped`):
  - 기존 핵심 시험 증빙 재사용: `24 passed / 0 failed / 0 skipped`
  - `backend/tests/healing/` (14개 파일, 자연 종료·MTTR·정책 통일·모델 설정·R2 중복 억제·후속 사건·재시작 복원 포함): `88 passed / 0 failed / 0 skipped`
  - `backend/tests/agents/test_healing_*.py` (9개 단위 파일): `97 passed / 0 failed / 0 skipped`
  - `backend/tests/agents/test_healing_response_loss_once_postgres.py` + `test_sec05_worker_submit_postgres.py` (응답 유실 1회 적용·SEC-05): `2 passed / 0 failed / 0 skipped`
  - `backend/tests/api/test_healing*.py` + `test_sec08_supervisor_festival_switch.py` (API·PostgreSQL·SEC-08): `145 passed / 0 failed / 0 skipped`
- 관련 12/21 증빙: [다영 보완 결과서](https://github.com/yubeenjjang/Final3team/blob/dfe1ddfd74e288536dc6edf8799dba9c57d5fc6a/Docs/Step%204/evidence/Auto-Healing_dayoung_%EA%B2%B0%EA%B3%BC%EC%84%9C_2026-12-21.md), [86bbd33a 실제 모델 제한 시험](https://github.com/yubeenjjang/Final3team/blob/dfe1ddfd74e288536dc6edf8799dba9c57d5fc6a/Docs/Step%204/evidence/healing-worker/Healing_86bbd33a_%EC%8B%A4%EC%A0%9C%EB%AA%A8%EB%8D%B8_%EC%A0%9C%ED%95%9C%EC%8B%9C%ED%97%98_2026-12-21.md), [86bbd33a 응답 유실 1회 적용](https://github.com/yubeenjjang/Final3team/blob/dfe1ddfd74e288536dc6edf8799dba9c57d5fc6a/Docs/Step%204/evidence/healing-worker/Healing_86bbd33a_%EC%9D%91%EB%8B%B5%EC%9C%A0%EC%8B%A4_%EC%A0%81%EC%9A%A91%ED%9A%8C_2026-12-21.md).
