# 놀다가 Auto-Healing 구현 결과서 — 1차 피드백 보완본

최신 보완일: **2026-12-22**. 최초 1차본: `e2aae95`. Healing 후속 사전 검증은 **main e4868333**(이전 main 43b2d4db·yubeen ba3b8716 기록 별도), 후속 MCP 큐 검증은 **main c80e4b06**, 이전 실제 모델 제한 시험은 **86bbd33a** 기준이다. 최신 main의 모의·DB 검증과 과거 실제 모델·부하 결과를 합쳐 한 번의 완주로 표시하지 않는다.

## 1. 확인된 성과와 남은 확인

| 항목 | 확인된 결과 | 범위와 남은 확인 |
|---|---|---|
| W51 B0/B1 규칙 비교 | 계획 12회 중 유효 **10회**. 고유 경로의 장애 구간 유효 완료율 중앙값 **16.6% → 82.7%**, 나쁜 창 **47/48 → 12/48** | 시험 공급원·내부 경합 장애, 제품 fd2cf41. 실제 운영 공급원 성능이 아님 |
| 반복 경로 | B0/B1 모두 **16.8%**, 나쁜 창 모두 **47/48** | 당시 정책이 R2를 고유 경로에만 허용해 조치 미적용. 개선 없음 |
| 실제 모델 M1 | **유효 시범 1회**, 단일 seed 4801. 실제 모델 판단 4회 성공, 두 사건에서 R2 선택·정책 허용 | 제품 1732048, B1과 코드가 다르고 사실상 R2만 허용. 정식 AI 효과 비교 미완료 |
| 이전 통합판 실제 모델 | 86bbd33a에서 사전 점검 포함 **10회**, 오류 0·예상 USD **0.0014775**. 첫 사건의 감지→판단→예약→적용→원복·미복구 종료 확인 | 후속 사건 반복 중 호출 상한으로 중단. 300초 정상 복귀 미확인. 당시 MTTR 64초 문제는 새 main에서 수정·별도 재검증. W51 완주·성능 비교에 합산하지 않음 |
| 조치 귀속 복구 | 장애 자체가 조치 덕분에 해결됐다고 판정한 사건 **0건** | R2의 응답 보호 효과와 장애 원인 제거를 구분. 장애 종료 후 정상화는 조치 효과로 세지 않음 |
| 정식 복구 성공률·평균 복구 시간 | **미산출: 근거 부족** | 사전에 확정한 유효 사건 모집단·인과 기준의 성공 사건이 부족. 0%·0초로 대신 표시하지 않음 |
| 자동 워커와 정책 | **main e4868333 고유 121사례 확인·별도 Agent 연결 2건 통과**. 최초 설정 누락 2건은 보충 후 선택 재실행 통과. 응답 유실·일반 보류 종료 확인 | 고정 판단·일회용 DB·Redis·합성 시간/정상 창 범위. 실제 모델+실부하+300초 정상 복귀 통합 완료 아님 |
| LogHub | 고유 표본 8개, 장애 감지 **4/4**, 정상 오탐 **0/4** | 팀 서비스 사건→Agent→복구→화면 연결 미실행. 합성 지표 300초 시험은 별도 |

**결론:** 규칙 기반 응답 보호와 실제 모델의 판단·조치 연결은 부분 확인했다. 최신 통합판의 전체 자동 복구 완료, 조치에 의한 정상 복구 성공, AI 우월성을 주장하지 않는다.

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

### 12/22 최신 main e4868333: 실제 모델 실행 전 사전 검증

고정 판단·새 DB041·Redis에서 기존 고유 **121사례를 확인**했다. 최초 119건 통과·2건은 추출본의 Docker 설정 누락으로 실패했고, 같은 커밋의 설정 파일 보충 후 실패 2건을 재실행해 통과했다. 응답 유실 1건은 계수 기록용으로도 재실행했으므로 건수에 중복 합산하지 않는다. 별도 개인 Agent 연결 시험 2건도 통과했다.

응답 유실 후 동일 계획·예약·시도 각 1행, Redis 신규 활성화·적용 이벤트 각 1회를 확인했다. 일반 보류 3회 소진/자연 종료는 예약·시도 0·종료 이벤트 1건·MTTR null이었다. 실제 모델·외부 API 호출 0이며, 합성 정상 관측을 실제 300초 복구로 표시하지 않는다. [최초 실패·선택 재실행·DB 계수](https://github.com/yubeenjjang/Final3team/blob/2fbd936ab389402fca02c705e918fd86193affe9/Docs/Step%204/evidence/healing-worker/Healing_main_e4868333_%EC%8B%A4%EC%A0%9C%EB%AA%A8%EB%8D%B8%EC%A0%84_%EC%82%AC%EC%A0%84%EA%B2%80%EC%A6%9D_2026-12-22.md). 최신 실제 모델 연속 시험은 아직 별도다.

## 3. 판정 기준과 W51 본시험

| 판정 | 기준 |
|---|---|
| 유효 경로 완료율 | 요청 후 10초 이내 유효 완료 / 전체 발행 요청. 거절·시간 초과·오류·미완료를 분모에 포함. A19의 202는 예약임 |
| 나쁜 창 | 장애 구간 48개 10초 창 중 p95 3초 초과 또는 유효 완료 0건 |
| 정상 복귀 | 정상 조건을 연속 300초 확인. 360초 조치 한도·420초 Redis 안전 TTL과 구분 |
| 조치 귀속 | 장애 주입 종료 뒤의 자연 회복·인과 불명확 정상 종료를 조치 성공으로 세지 않음 |
| 복구 성공률·MTTR | 사전 모집단과 관찰 종료 기준 확정 후 계산. 미복구 MTTR은 null, 관찰 경과 시간은 별도. 자연 회복의 저장 MTTR을 조치 평균에 포함하지 않음 |
| 멱등 | 같은 사건·동일 결정·동일 키는 같은 plan_id·attempt_id 유지. 예약 1건과 실제 적용 1건을 각각 확인 |

W51 제품은 yubeen fd2cf41이며 정상 60초·장애 480초·장애 후 420초, 내부 경합 0.5초·동시 처리 한도 4·초당 8.8건 조건이다. 고유·반복 경로 × seed 4801~4803 × B0/B1의 계획 12회 중 10회가 유효했다. 아래는 유효 seed별 결과의 중앙값이다.

| 경로 | 유효 회차 | B0 → B1 유효 완료율 | B0 → B1 나쁜 창 | 해석 |
|---|---|---|---|---|
| 고유 | 각 군 3회 | 0.166 → 0.827 | 47/48 → 12/48 | 세 seed 모두 응답 보호 방향 일치. R2는 요청 일부를 제한해 정상 응답을 보호 |
| 반복 | 각 군 2회 | 0.168 → 0.168 | 47/48 → 47/48 | 정책상 R2 미허용으로 조치 미적용. R2 효과 비교 대상 아님 |

반복 4803의 B0/B1은 서버 지표 중단 등으로 제외했다. 반복 B1 4802의 첫 실행은 잠자기로 제외 후 같은 seed를 재실행했다. 계획 12칸과 실제 실행 횟수 13회를 혼동하지 않는다. 지표 중단 원인은 확정하지 않았다.

고유 경로의 장애 중 사건 3건은 R2 6분 만료 시 미복구로 종료됐고 MTTR은 null이다. 장애 종료 전후 후속 사건의 정상화는 조치 기여가 불명확하여 조치 귀속 복구에 포함하지 않았다. [W51 본시험 고정 기록](https://github.com/yubeenjjang/Final3team/blob/818b24ce9ee045af13df05091d6b1d57e60d7bc8/Docs/Step%204/evidence/w51/b1/README.md), [회차별 집계](evidence/w51/b1/runs/main_summary.json).

실행 DB는 태경님 맥 Docker 일회용 PostgreSQL 17, 마지막 마이그레이션 039다. 038·039 적용은 12/17 15:41 KST, 037~039 SHA-256은 main 5121a05와 같다는 실행 기록을 따른다. 공용 DB 적용 기록으로 표시하지 않는다.

## 4. 실제 모델 M1 시범과 대표 사건

M1은 원자료의 A1/a1에 대응하며 관리자 A-1/A-2와 별개다. 고유 경로 seed 4801·내부 경합 480초, 제품 yubeen 1732048이다. 실제 반환 모델은 gpt-4o-mini-2024-07-18이다.

| 지표 | B0 | B1 | M1 유효 시범 |
|---|---:|---:|---:|
| 유효 완료율 | 0.167 | 0.822 | 0.840 |
| 나쁜 창 / 48 | 47 | 12 | 13 |
| p95 중앙값(초) | 6.70 | 2.59 | 2.58 |
| R2 적용(장애 시작 기준) | 없음 | +67초 | +71초 |

모델 호출 4회(두 사건의 Diagnosis·Recovery), 오류 0회, 입력 3,906·출력 282토큰이다. 본 판단 추정 비용 USD 0.0007551, 사전 점검 18토큰은 별도다. 성능 표는 태경님 집계에 근거하며 이번 보완에서 원시 요청 전체를 다시 집계하지 않았다. ledger·계획·적용·이벤트·종료 기록은 대조했다.

### 대표 사건의 동일 ID 흐름

| 단계(UTC, 2026-12-18) | 사건 1: inc_01MA3FHPZ293PNFK2JXYEE1J0N | 사건 2: inc_01MA3FYH3EW9REN07PGWBEYWDP |
|---|---|---|
| 감지 | 02:26:25.890304, p95 지속 감지 | 02:33:25.870668, p95 지속 감지 |
| 진단 저장 | 02:26:30.608529, diag_01MA3FHVJFW8WVFAYYPGR93XDB | 02:33:30.966284, diag_01MA3FYP2NK5A8CVR6P2W99899 |
| Recovery 실행 ID | ar_01MA3FHVJAKHETW6P7XVEBSCK1 | ar_01MA3FYP2D2XZPWCXTSJF2ARSP |
| 계획 / 예약 시도 ID | rp_01MA3FHVJP22WN8Z56214A47QY / ra_01MA3FHVJP22WN8Z56214A47QZ | rp_01MA3FYP2X8NSX1GQ0RCTVYV2Q / ra_01MA3FYP2X8NSX1GQ0RCTVYV2R |
| 예약 이벤트 | 02:26:30.615258, policy_verdict=allowed | 02:33:30.974351, policy_verdict=allowed |
| R2 적용 | 02:26:30.627240, applied 이벤트 1건 | 02:33:30.992296, applied 이벤트 1건 |
| 재측정·종료 | 02:32:32.619259, no_effect/time_limit, unresolved, MTTR null | 02:38:57.666780, 정상 300초 확인·토글 해제, normal_recovered, 저장 MTTR 331초 |
| 조치 귀속 | 6분 한도에 장애 지속, 미복구 | 장애 종료 후 R2 적용, 자연 회복·인과 불명확. 조치 귀속 제외 |

위 표는 기존 M1 원자료이지 최신 main 재시험이 아니다. 기존 파일의 applied 이벤트가 각 1건임은 확인했지만 **이 시범에는 응답 유실 주입이 없으므로 재전송 후 실제 적용 1건을 입증한 것으로 쓰지 않는다.** Diagnosis·Recovery의 모델 호출 시각은 ledger, 각 상태의 사건 ID·시각은 이벤트 파일을 함께 확인한다. 위 예약 이벤트는 서버 내부 제출 함수 경로이며 HTTP A19 응답 캡처가 아니다.

[원자료 대조 JSON](https://github.com/yubeenjjang/Final3team/blob/dfe1ddfd74e288536dc6edf8799dba9c57d5fc6a/Docs/Step%204/evidence/M1_%EB%8C%80%ED%91%9C%EC%82%AC%EA%B1%B4_%EC%9B%90%EC%9E%90%EB%A3%8C_%EB%8C%80%EC%A1%B0_2026-12-18.json), [모델 ledger](evidence/w51/b1/runs/a1_pilot_unique_keys_4801.ledger.json), [사건 이벤트](evidence/w51/b1/runs/a1_pilot_unique_keys_4801.incident_events.json), [복구 계획](evidence/w51/b1/runs/a1_pilot_unique_keys_4801.recovery_plans.json), [적용·재측정](evidence/w51/b1/runs/a1_pilot_unique_keys_4801.recovery_attempts.json), [최종 결과](evidence/w51/b1/runs/a1_pilot_unique_keys_4801.incident_outcomes.json).

최초 시범은 HTTPError 2회(0.44초·0.41초)로 무효였다. [무효 시도 ledger](evidence/w51/b1/runs/a1_failed_gpt-6.2-sol.ledger.json)에는 상태 코드가 없어 404나 모델명 오류로 확정하지 않는다. 이 실패와 이후 규칙 폴백을 AI 성공으로 합산하지 않는다.

### 12/21 당시 통합판(86bbd33a) 제한 시험

별도 제품 86bbd33a·일회용 PostgreSQL 17(001~040)·Redis 7·모의 경로 공급원에서 실제 gpt-4o-mini를 호출했다. 사전 점검 2회·Diagnosis 4회·Recovery 4회, 총 **10회**, 오류 0, 입력 7,706·출력 536토큰, 예상 **USD 0.0014775**다. 준비 중 모의 축제 참조 행 누락을 수정했고 처음 사전 점검 1회도 누적 한도에 포함했다.

대표 사건 `inc_01MAB759MM8CQ4A4340A2G9F1S`는 실제 모델 판단 후 R2 계획 `rp_01MAB75GCVRWR3SVZD9G5QPZNG`·시도 `ra_01MAB75GCVRWR3SVZD9G5QPZNH`로 예약·적용됐다. 재측정에서 실제 시간 초과 53/264가 관측되어 worse → 해제 → unresolved로 종료했다. **당시 미복구인데 mttr_s=64가 저장됐다. 이 결함은 이후 main에서 수정·별도 재검증했으며, 과거 원자료는 그대로 보존한다.**

기존 수정 `c7a34feb`의 normal_recovered만 시간 기록·나머지 null 처리가 당시 main 5f2a24a·검증판 86bbd33a에는 빠져 있었다. 이후 main 8615fc6d에 반영됐고, 이번 종료 모드 단위 사례와 unresolved 두 건의 실제 DB null 기록으로 별도 확인했다. 과거 64초 기록 자체는 변경하지 않는다.

안전 감지 규칙의 후속 사건이 생겨 총 호출 10회에서 중단했다. 최종 사건 4개 중 closed 1·diagnosing 2·recovering 1이며 후속 사건의 최종 종료와 300초 정상 복귀는 미확인이다. 중간 종료한 부하를 W51 완주 또는 AI 성능 비교로 쓰지 않는다. 응답 유실 주입은 별도 고정 판단 시험이며 이번 실제 모델 실행과 합쳐서 통과로 표시하지 않는다. [동일 사건 시각·호출·DB 증빙](https://github.com/yubeenjjang/Final3team/blob/dfe1ddfd74e288536dc6edf8799dba9c57d5fc6a/Docs/Step%204/evidence/healing-worker/Healing_86bbd33a_%EC%8B%A4%EC%A0%9C%EB%AA%A8%EB%8D%B8_%EC%A0%9C%ED%95%9C%EC%8B%9C%ED%97%98_2026-12-21.md).

## 5. AI 판단 효과의 비교 범위

현재 확인된 W48 조건은 고유 경로 내부 과부하에서 사실상 R2 한 가지를 허용한다. 관리자 7개 시나리오의 표시·모의 동작은 운영 정책에서 여러 조치를 실제로 선택·실행할 수 있다는 근거가 아니다. **선택에 따라 결과가 달라지는 두 개 이상의 실행 가능한 조치 조합은 아직 확정하지 않았다.** 따라서 이번 M1의 의미는 실제 모델 판단→정책 검사→조치 연결 확인으로 제한한다.

추가 비교 전에는 유빈님 정책·실행, 오현님 저장·API, 다영님 판단, 태경님 부하 시험이 다음을 확정해야 한다.

1. 같은 관측에서 실제 허용되는 조치 2개 이상과 각 실행·원복·안전 조건. 미구현 조치를 열거나 정책을 우회해 AI 효과를 만들지 않는다.
2. 동일 통합 커밋·DB 버전·정책·부하·seed·자원·캐시 조건에서 B0(무조치)/B1(규칙)/M1(모델)을 비교한다. 사전 표본 수·제외 기준·관찰 길이를 고정한다.
3. 10초 내 유효 완료율, 300초 정상 복귀, 자연 회복/미복구, 지연·거절·시간 초과, 토큰·비용·판단 지연을 함께 기록한다. 유리한 seed만 선택하지 않는다.

복수 조치 효과를 비교하는 추가 유료 시험은 시작하지 않았다. 12/21 유료 실행은 연결 확인용 제한 시험이다. 조건이 확보되지 않으면 연결 시범의 한계로 남기고 AI 개선율을 산출하지 않는다.

## 6. LogHub 감지와 팀 복구 증빙

| 자료 | 확인 결과 | 경계 |
|---|---|---|
| Proxifier 구조화 로그 | 연속 10행을 한 창으로 만든 정상 4·장애 후보 4, 감지 4/4·정상 오탐 0/4 | 팀의 사전 신호 정의이며 원본 장애 정답 레이블 평가가 아님. W49의 30초 창과 다름 |
| 팀 서비스 오류 대응 관계 | 프록시 연결 실패는 외부 의존 서비스 연결 실패와 개념적으로 대응 | p95 상승·공급원 시간 초과·500·429·데이터 노후를 같은 오류로 자동 변환하지 않음 |
| 서비스 복구 연결 | 사건 생성·동일 ID·조치·재검증·관리자 화면 연결 **미실행** | 사건 ID·실행 시각·복구 시간을 임의로 생성하지 않음 |
| 별도 합성 지표 시험 | 고정 판단·합성 정상 지표에서 300초 유지, 전체 경과 307.919초 후 종료 | LogHub에서 이어진 실행이 아니며 서비스 MTTR·복구 성공률에 합산하지 않음 |

대응 관계와 필요한 실제 재현 기록은 [통합판 점검·후속 시험 계획](https://github.com/yubeenjjang/Final3team/blob/dfe1ddfd74e288536dc6edf8799dba9c57d5fc6a/Docs/Step%204/evidence/Auto-Healing_%ED%94%BC%EB%93%9C%EB%B0%B1_%ED%86%B5%ED%95%A9%ED%8C%90%EC%A0%90%EA%B2%80_2026-12-18.md)에 정리했다. 후속 시험은 팀 시험 환경에서 외부 공급원 연결 실패를 재현하고 서버가 실제 기록한 오류·지연·완료 지표로 사건을 만들어야 한다. 원 로그를 팀 서비스 실제 로그처럼 표시하거나 오류 문구만으로 R2를 강제 선택하지 않는다. 정책이 허용 조치를 제공하지 않으면 보류·안전 종료가 정당한 결과다.

[LogHub 제출 묶음](evidence/data_submission/loghub_package/README.md), [표본·규칙](https://github.com/yubeenjjang/Final3team/blob/dfe1ddfd74e288536dc6edf8799dba9c57d5fc6a/Docs/Step%204/evidence/data_submission/Loghub_%ED%91%9C%EB%B3%B8_%EA%B0%90%EC%A7%80%EA%B2%80%EC%A6%9D.md), [감지 원출력](https://github.com/yubeenjjang/Final3team/blob/dfe1ddfd74e288536dc6edf8799dba9c57d5fc6a/Docs/Step%204/evidence/data_submission/loghub_package/loghub_%EA%B0%90%EC%A7%80%EA%B2%B0%EA%B3%BC.json), [감지 실행 화면](evidence/data_submission/loghub_package/EVID-LOGHUB-REPLAY.jpg), [별도 300초 제어 시험](https://github.com/yubeenjjang/Final3team/blob/dfe1ddfd74e288536dc6edf8799dba9c57d5fc6a/Docs/Step%204/evidence/data_submission/loghub_package/worker_evidence/Healing_Worker_%EC%8B%A4%EC%A0%9C%EC%8B%9C%EA%B0%84_%EA%B2%B0%EA%B3%BC.json).

## 7. 증빙 연결과 다음 확인

아래 링크는 본문 기준의 공개 증빙이다. 현재 main에 없는 증빙은 해당 파일이 존재하는 고정 커밋 URL로 연결했다. 결과서만 선별 반영할 때의 링크 누락을 줄이기 위한 조치이며, 개인 브랜치의 제품 코드가 main에 병합됐다는 의미는 아니다. 파일 존재 여부는 Git 객체로 대조했으며 브라우저·대시보드에서의 열람은 별도 확인한다.

| 증빙 | 기준과 해석 |
|---|---|
| [MCP·RAG 안정화](https://github.com/yubeenjjang/Final3team/blob/a394931b7afe3d77d3b4275e084daa23dca499b0/Docs/Step%204/evidence/MCP_RAG_%EC%95%88%EC%A0%95%ED%99%94_%EA%B2%80%EC%A6%9D_2026-12-18.md) | main 2f9a29e 반영 개인 브랜치 회귀 584건·하위 39건, 별도 RAG 조합 DB 17건, 공식 이미지 MCP 시험. Auto-Healing 복구 성공 근거 아님 |
| [MCP·HTTP 실제 모델·날씨 비교](https://github.com/yubeenjjang/Final3team/blob/ba06a43a978d753abd8f8845117a2731d78214aa/Docs/Step%204/evidence/agent-integration/MCP_HTTP_%EC%8B%A4%EC%A0%9C%EB%AA%A8%EB%8D%B8_%EB%82%A0%EC%94%A8_%EB%B9%84%EA%B5%90_2026-12-21.md) | 실제 모델 5회·기상청 전송 2회, 예상 USD 0.0021864. 단일 쌍·캐시 조건이 달라 속도·비용 우월성 근거 아님. A06 큐·Supervisor 완주 시험 아님 |
| [MCP 새 이미지·읽기 전용 검증](https://github.com/yubeenjjang/Final3team/blob/8a1a4ca757c4a2b1f7a709590d47b0be039c5a81/Docs/Step%204/evidence/agent-integration/MCP_%EC%9D%BD%EA%B8%B0%EC%A0%84%EC%9A%A9_%EC%9B%8C%EC%BB%A4%ED%98%B8%ED%99%98_2026-12-21.md) | 공식 Dockerfile 새 이미지에서 77건 통과, 모의 모델·외부 호출 0. MCP는 main c80e4b06 반영. 이 77건은 당시 개인 브랜치 이미지 시험이며, 통합 main c80e4b06의 모의 큐 연속 검증은 후속 증빙 참조. 실제 모델 큐·운영 활성화는 별도 |
| [RAG 기존 청크 발췌 보완](https://github.com/yubeenjjang/Final3team/blob/2fbd936ab389402fca02c705e918fd86193affe9/Docs/Step%204/evidence/rag/RAG_%EA%B8%B0%EC%A1%B4%EC%B2%AD%ED%81%AC_%EA%B3%B5%EA%B0%9C%EC%A4%84_%EB%B0%9C%EC%B7%8C%EA%B2%BD%EA%B3%84_%EA%B2%80%EC%A6%9D_2026-12-22.md) | 12/22 개인 브랜치의 공개 줄 발췌 변경. Agent 573건·하위 39건 통과(1건 건너뜀), 별도 DB 17건 통과. 공개 줄 내부 공격 문구는 남아 B-14 전체 완료 아님. Auto-Healing 복구 효과와 별개 |
| [RAG 공개 줄 출력 보류](https://github.com/yubeenjjang/Final3team/blob/2fbd936ab389402fca02c705e918fd86193affe9/Docs/Step%204/evidence/rag/RAG_%EA%B3%B5%EA%B0%9C%EC%A4%84_%EA%B3%B5%EA%B2%A9%ED%8C%A8%ED%84%B4_%EC%B6%9C%EB%A0%A5%EB%B3%B4%EB%A5%98_%EA%B2%80%EC%A6%9D_2026-12-22.md) | 후속 제한 패턴·등록 출처 링크 검사. Agent 601건·하위 39건 통과(1건 건너뜀), 별도 DB 17건 통과. 실제 모델 W72·실제 기존 청크 점검 미실행으로 B-14 부분 해결 유지 |
| [RAG QA 반례 후속 보완](https://github.com/yubeenjjang/Final3team/blob/2fbd936ab389402fca02c705e918fd86193affe9/Docs/Step%204/evidence/rag/RAG_QA%EB%B0%98%EB%A1%80_%EA%B3%B5%EA%B0%9C%EC%A4%84_%ED%9B%84%EC%86%8D%EA%B2%80%EC%A6%9D_2026-12-22.md) | main c80e4b06 포함 작업본에서 QA 원본 12표본 일치, Agent 620건·하위 39건 통과(1건 건너뜀), 별도 DB 17건 통과. 알려진 우회 보완이며 B-14 부분 해결·W72 미실행 유지 |
| [main MCP·A06 큐 연속 검증](https://github.com/yubeenjjang/Final3team/blob/2fbd936ab389402fca02c705e918fd86193affe9/Docs/Step%204/evidence/agent-integration/MCP_main_c80e4b06_A06%ED%81%90_%EC%97%B0%EC%86%8D%EA%B2%80%EC%A6%9D_2026-12-22.md) | main c80e4b06 원본·새 DB041·Redis·별도 API/워커/spawn·실제 MCP에서 모의 세 작업 및 중복 접수 검증. 별도 귀가/RAG 경계 5건 통과. 실제 모델·브라우저·복구 성능 시험 아님 |
| [RAG 공개 문구·적재기 통합 검증](https://github.com/yubeenjjang/Final3team/blob/2fbd936ab389402fca02c705e918fd86193affe9/Docs/Step%204/evidence/rag/RAG_main_e4868333_%EA%B3%B5%EA%B0%9C%EB%AC%B8%EA%B5%AC_%ED%86%B5%ED%95%A9%EA%B2%80%EC%A6%9D_2026-12-22.md) | main e4868333 원본: 10문서·108청크 준비/발췌/출처 호환, 경계 58건·별도 DB041 17건 통과. 이전 적재기 불일치 해소. 검수본 승인·기존 청크·W72는 별도 |
| [모델 설정 차단·M1 대조](https://github.com/yubeenjjang/Final3team/blob/d40e24459ad1de9376d300a36b3cede957e5828e/Docs/Step%204/evidence/Healing_%EB%AA%A8%EB%8D%B8%EC%84%A4%EC%A0%95_%EC%B0%A8%EB%8B%A8_%EA%B5%90%EC%B0%A8%EA%B2%80%EC%A6%9D_2026-12-18.md) | yubeen a02a9ce 별도 복사본 23건 통과. main 반영·최신판 연속 실행 아님 |
| [정책·DB·Redis 교차 검증](https://github.com/yubeenjjang/Final3team/blob/dfe1ddfd74e288536dc6edf8799dba9c57d5fc6a/Docs/Step%204/evidence/Healing_0a776e4_%EA%B5%90%EC%B0%A8%EA%B2%80%EC%A6%9D.md) | 0a776e44 원본 111건 통과·1건 실패 당시 기록. 이후 수정·시험과 합산하지 않음 |
| [JBB 최종 제출 묶음](evidence/data_submission/jbb_package/README.md) | 최종 main 5619b8a 지시문, 235개 표본에서 차단 115/115·과차단 0/120. 범위 밖 안내를 통과로 보는 판정이며 복구 시험 아님 |
| [기존 구현·검증 이력](https://github.com/yubeenjjang/Final3team/blob/dfe1ddfd74e288536dc6edf8799dba9c57d5fc6a/Docs/Step%204/evidence/Auto-Healing_%EA%B5%AC%ED%98%84_%EA%B2%B0%EA%B3%BC%EC%84%9C_%EB%B3%B4%EC%99%84%EC%9D%B4%EB%A0%A5_2026-12-18.md) | 최초·후속 커밋별 단위/DB/합성/실제 모델/모의 화면 기록. 당시 상태를 현재 상태로 소급하지 않음 |

| 강사 피드백 | 이번 보완 | 아직 필요한 실행 |
|---|---|---|
| 1. 앞부분 성과·한계 | 1절 요약표 완료 | 없음(새 결과 발생 시 갱신) |
| 2. 최신 통합판 연속 실행 | main 43b2d4db 고정 판단 회귀 91건·추가 보류 연결 2건 통과. 보류 해제·3회 소진 종료 확인 | 최신 main의 실제 모델·실부하 최종 종료·300초 정상 복귀 및 응답 유실 결합 시험. 409 분류는 ba3b8716 검증 완료·main 반영 후 확인 필요 |
| 3. AI 비교 조건 | 조건 미확보와 기존 시범의 연결 확인 의미 명시 | 복수 조치 실행 가능 조건 확정 후 동일 코드 B0/B1/M1 비교 |
| 4. LogHub 서비스 복구 | 신호 대응·표본 감지·별도 합성 시험 분리 | 실제 사건·시각·조치·재검증·관리자 화면 확보 |
| 5. 본문·이력·링크 | 최신 본문과 보완 이력 분리, 실행 ID·원자료·고정 증빙 연결 | 선별 병합 후 제출 경로에서도 링크 재확인 |

### 부록: 관리자 7개 시나리오 명칭

이는 화면 시나리오 이름이며 위 W51 비교군 B0/B1/M1과 다르다. 기존 API·저장 식별자를 바꾸지 않는다. 7개 각각의 실제 자동 복구 시험 완료를 뜻하지 않는다.

| 화면 표시 | 내부 시나리오 ID |
|---|---|
| A-1. 동일 요청 폭주 | `A1` |
| A-2-1. 여러 목적지 요청 폭주, 높음 | `DEMO_A1` |
| A-2-2. 여러 목적지 요청 폭주, 매우 높음 | `DEMO_A2` |
| B-1. 주 길찾기 API 장애 | `DEMO_B1` |
| B-2. 혼잡 정보원 1개 장애 | `DEMO_B2` |
| C-1. 요청 폭주 + 주 길찾기 API 장애 | `DEMO_C1` |
| C-2. 요청 폭주 + 혼잡 정보원 1개 장애 | `DEMO_C2` |

기존 API와 저장된 시험 식별자를 유지한다. A-1은 관측 규칙으로 동일 키 병합을 선택하며, 동일 부하로 재검증할 때 각 관측 구간의 공급원 호출이 한 건인지 확인한다.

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
