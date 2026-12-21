# 놀다가 Auto-Healing 구현 결과서 — 1차 피드백 보완본

최신 보완일: **2026-12-21**. 최초 1차본: `e2aae95`. main 정적 대조는 **e518253(12/18)**, 최신 실제 모델 제한 시험은 별도 검증 브랜치 **86bbd33a(12/21)** 기준이다. 이 문서의 갱신 기준과 각 시험의 실행 코드는 구분한다. 검증 브랜치 시험을 main 시험으로 표시하지 않는다.

## 1. 확인된 성과와 남은 확인

| 항목 | 확인된 결과 | 범위와 남은 확인 |
|---|---|---|
| W51 B0/B1 규칙 비교 | 계획 12회 중 유효 **10회**. 고유 경로의 장애 구간 유효 완료율 중앙값 **16.6% → 82.7%**, 나쁜 창 **47/48 → 12/48** | 시험 공급원·내부 경합 장애, 제품 fd2cf41. 실제 운영 공급원 성능이 아님 |
| 반복 경로 | B0/B1 모두 **16.8%**, 나쁜 창 모두 **47/48** | 당시 정책이 R2를 고유 경로에만 허용해 조치 미적용. 개선 없음 |
| 실제 모델 M1 | **유효 시범 1회**, 단일 seed 4801. 실제 모델 판단 4회 성공, 두 사건에서 R2 선택·정책 허용 | 제품 1732048, B1과 코드가 다르고 사실상 R2만 허용. 정식 AI 효과 비교 미완료 |
| 최신 통합판 실제 모델 | 86bbd33a에서 사전 점검 포함 **10회**, 오류 0·예상 USD **0.0014775**. 첫 사건의 감지→판단→예약→적용→원복·미복구 종료 확인 | 후속 사건 반복 중 호출 상한으로 중단. 300초 정상 복귀 미확인, 미복구 MTTR 64초 기록 확인 필요. W51 완주·성능 비교에 합산하지 않음 |
| 조치 귀속 복구 | 장애 자체가 조치 덕분에 해결됐다고 판정한 사건 **0건** | R2의 응답 보호 효과와 장애 원인 제거를 구분. 장애 종료 후 정상화는 조치 효과로 세지 않음 |
| 정식 복구 성공률·평균 복구 시간 | **미산출: 근거 부족** | 사전에 확정한 유효 사건 모집단·인과 기준의 성공 사건이 부족. 0%·0초로 대신 표시하지 않음 |
| 자동 워커와 정책 | 별도 86bbd33a 제품의 실제 모델·DB040·Redis 연결 확인. 응답 유실 후 Redis 적용 1회는 별도 고정 판단 시험 | main 반영 상태와 검증 브랜치 실행을 구분(2절). 실제 모델+응답 유실+300초 정상 복귀 통합 완료 아님 |
| LogHub | 고유 표본 8개, 장애 감지 **4/4**, 정상 오탐 **0/4** | 팀 서비스 사건→Agent→복구→화면 연결 미실행. 합성 지표 300초 시험은 별도 |

**결론:** 규칙 기반 응답 보호와 실제 모델의 판단·조치 연결은 부분 확인했다. 최신 통합판의 전체 자동 복구 완료, 조치에 의한 정상 복구 성공, AI 우월성을 주장하지 않는다.

## 2. 최신 통합판과 브랜치의 차이

2026-12-18에 Git 원격 소스를 대조했다. main e518253의 정적 확인이며 이번 보완에서 새 LLM·부하·DB 시험은 실행하지 않았다.

| 확인 대상 | main e518253 | 확인한 보완본·근거 | 다음 조건 |
|---|---|---|---|
| 전용 워커·Agent 연결 | 있음. healing_worker.py 마지막 변경 376ce8e | 사건 선점→prepare_healing_job→기록·진단 저장→제출 경로 존재 | 최신 코드·DB·정책 조합에서 연속 실행 필요 |
| HTTP/워커 공통 정책 | **불일치**. HTTP 서비스는 MockA2Policy, 워커는 W48RecoveryPolicy | yubeen a02a9ce의 HTTP 서비스는 W48RecoveryPolicy. 0a776e44 별도 정책·DB 검증 있음 | 서비스 정책 변경 및 관련 시험을 main에 반영 후 재확인 |
| 보류 사건 자연 종료 SQL | **구버전**. incident_events INSERT에 changed_at 사용, actor 누락 | yubeen 1732048에서 공통 set_status·append_event 사용. 별도 재검증에서 사건 2건 자연 종료 확인 | 수정본 반영 후 실제 DB 경로 재시험 |
| LLM 모델명 누락 차단 | **미반영**. 빈 값이면 DEFAULT_HEALING_MODEL 사용 | yubeen a02a9ce에서 누락·빈값·공백을 Redis 연결 전 차단, 별도 교차 검증 23건 통과 | 수정·시험 반영 후 명시 모델로 사전 점검 |
| 관련 Healing 집중 시험 | main의 backend/tests/healing에는 .gitkeep만 확인 | 브랜치 집중 시험은 별도 증빙 | 제품과 대응 시험을 함께 선별 반영 |

상세 소스 위치·다음 실행 조건은 [통합판 점검과 후속 시험 계획](evidence/Auto-Healing_피드백_통합판점검_2026-12-18.md)에 기록했다. 담당자 구현을 중복 수정하지 않았으며, 코드가 브랜치에 존재하는 것과 main 통합·실행 검증을 구분한다.

12/21 후속 시험은 위 main 정적 대조와 별도로 `verify/auto-healing-a6e652ff`의 `86bbd33ac82f771affb0538cf35e4bc3a1cca107`에서 실행했다. API·Agent·shared 제품 파일 335개를 Git archive와 대조해 유지했고 제한 실행기만 추가했다. [실제 모델 제한 시험](evidence/healing-worker/Healing_86bbd33a_실제모델_제한시험_2026-12-21.md), [별도 응답 유실·실제 적용 1회](evidence/healing-worker/Healing_86bbd33a_응답유실_적용1회_2026-12-21.md). 이 실행은 해당 보완 코드가 main에 병합됐다는 근거가 아니다.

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

[원자료 대조 JSON](evidence/M1_대표사건_원자료_대조_2026-12-18.json), [모델 ledger](evidence/w51/b1/runs/a1_pilot_unique_keys_4801.ledger.json), [사건 이벤트](evidence/w51/b1/runs/a1_pilot_unique_keys_4801.incident_events.json), [복구 계획](evidence/w51/b1/runs/a1_pilot_unique_keys_4801.recovery_plans.json), [적용·재측정](evidence/w51/b1/runs/a1_pilot_unique_keys_4801.recovery_attempts.json), [최종 결과](evidence/w51/b1/runs/a1_pilot_unique_keys_4801.incident_outcomes.json).

최초 시범은 HTTPError 2회(0.44초·0.41초)로 무효였다. [무효 시도 ledger](evidence/w51/b1/runs/a1_failed_gpt-6.2-sol.ledger.json)에는 상태 코드가 없어 404나 모델명 오류로 확정하지 않는다. 이 실패와 이후 규칙 폴백을 AI 성공으로 합산하지 않는다.

### 12/21 최신 통합판 제한 시험

별도 제품 86bbd33a·일회용 PostgreSQL 17(001~040)·Redis 7·모의 경로 공급원에서 실제 gpt-4o-mini를 호출했다. 사전 점검 2회·Diagnosis 4회·Recovery 4회, 총 **10회**, 오류 0, 입력 7,706·출력 536토큰, 예상 **USD 0.0014775**다. 준비 중 모의 축제 참조 행 누락을 수정했고 처음 사전 점검 1회도 누적 한도에 포함했다.

대표 사건 `inc_01MAB759MM8CQ4A4340A2G9F1S`는 실제 모델 판단 후 R2 계획 `rp_01MAB75GCVRWR3SVZD9G5QPZNG`·시도 `ra_01MAB75GCVRWR3SVZD9G5QPZNH`로 예약·적용됐다. 재측정에서 실제 시간 초과 53/264가 관측되어 worse → 해제 → unresolved로 종료했다. **미복구인데 mttr_s=64가 저장되어 null 계약 확인이 필요하다.**

기존 수정 `c7a34feb`에 normal_recovered만 시간 기록·나머지 null 처리가 있으나, main 5f2a24a·검증판 86bbd33a에는 미포함임을 후속 확인했다. 기존 수정 반영 후 재시험하며 다른 종료 모드의 null 범위는 담당자 정책 확인을 따른다.

안전 감지 규칙의 후속 사건이 생겨 총 호출 10회에서 중단했다. 최종 사건 4개 중 closed 1·diagnosing 2·recovering 1이며 후속 사건의 최종 종료와 300초 정상 복귀는 미확인이다. 중간 종료한 부하를 W51 완주 또는 AI 성능 비교로 쓰지 않는다. 응답 유실 주입은 별도 고정 판단 시험이며 이번 실제 모델 실행과 합쳐서 통과로 표시하지 않는다. [동일 사건 시각·호출·DB 증빙](evidence/healing-worker/Healing_86bbd33a_실제모델_제한시험_2026-12-21.md).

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

대응 관계와 필요한 실제 재현 기록은 [통합판 점검·후속 시험 계획](evidence/Auto-Healing_피드백_통합판점검_2026-12-18.md)에 정리했다. 후속 시험은 팀 시험 환경에서 외부 공급원 연결 실패를 재현하고 서버가 실제 기록한 오류·지연·완료 지표로 사건을 만들어야 한다. 원 로그를 팀 서비스 실제 로그처럼 표시하거나 오류 문구만으로 R2를 강제 선택하지 않는다. 정책이 허용 조치를 제공하지 않으면 보류·안전 종료가 정당한 결과다.

[LogHub 제출 묶음](evidence/data_submission/loghub_package/README.md), [표본·규칙](evidence/data_submission/Loghub_표본_감지검증.md), [감지 원출력](evidence/data_submission/loghub_package/loghub_감지결과.json), [감지 실행 화면](evidence/data_submission/loghub_package/EVID-LOGHUB-REPLAY.jpg), [별도 300초 제어 시험](evidence/data_submission/loghub_package/worker_evidence/Healing_Worker_실제시간_결과.json).

## 7. 증빙 연결과 다음 확인

아래 링크는 본문 기준의 공개 고정 증빙이다. main에 없는 MCP·RAG 및 모델 설정 점검 문서는 개인 브랜치의 고정 커밋 URL로 연결해, 결과서만 선별 반영되어도 열리도록 했다.

| 증빙 | 기준과 해석 |
|---|---|
| [MCP·RAG 안정화](https://github.com/yubeenjjang/Final3team/blob/a394931b7afe3d77d3b4275e084daa23dca499b0/Docs/Step%204/evidence/MCP_RAG_%EC%95%88%EC%A0%95%ED%99%94_%EA%B2%80%EC%A6%9D_2026-12-18.md) | main 2f9a29e 반영 개인 브랜치 회귀 584건·하위 39건, 별도 RAG 조합 DB 17건, 공식 이미지 MCP 시험. Auto-Healing 복구 성공 근거 아님 |
| [모델 설정 차단·M1 대조](https://github.com/yubeenjjang/Final3team/blob/d40e24459ad1de9376d300a36b3cede957e5828e/Docs/Step%204/evidence/Healing_%EB%AA%A8%EB%8D%B8%EC%84%A4%EC%A0%95_%EC%B0%A8%EB%8B%A8_%EA%B5%90%EC%B0%A8%EA%B2%80%EC%A6%9D_2026-12-18.md) | yubeen a02a9ce 별도 복사본 23건 통과. main 반영·최신판 연속 실행 아님 |
| [정책·DB·Redis 교차 검증](evidence/Healing_0a776e4_교차검증.md) | 0a776e44 원본 111건 통과·1건 실패 당시 기록. 이후 수정·시험과 합산하지 않음 |
| [JBB 최종 제출 묶음](evidence/data_submission/jbb_package/README.md) | 최종 main 5619b8a 지시문, 235개 표본에서 차단 115/115·과차단 0/120. 범위 밖 안내를 통과로 보는 판정이며 복구 시험 아님 |
| [기존 구현·검증 이력](evidence/Auto-Healing_구현_결과서_보완이력_2026-12-18.md) | 최초·후속 커밋별 단위/DB/합성/실제 모델/모의 화면 기록. 당시 상태를 현재 상태로 소급하지 않음 |

| 강사 피드백 | 이번 보완 | 아직 필요한 실행 |
|---|---|---|
| 1. 앞부분 성과·한계 | 1절 요약표 완료 | 없음(새 결과 발생 시 갱신) |
| 2. 최신 통합판 연속 실행 | 86bbd33a 실제 모델의 원복·미복구 종료 1건, 별도 고정 판단의 응답 유실 후 실제 적용 1회 확인 | 미복구 MTTR 수정·후속 사건 처리 확인 후 실제 모델 최종 종료·300초 정상 복귀 재검증. 같은 실제 모델 실행에 응답 유실을 결합한 시험은 미실행 |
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
- 관련 12/21 증빙: [다영 보완 결과서](evidence/Auto-Healing_dayoung_결과서_2026-12-21.md), [86bbd33a 실제 모델 제한 시험](evidence/healing-worker/Healing_86bbd33a_실제모델_제한시험_2026-12-21.md), [86bbd33a 응답 유실 1회 적용](evidence/healing-worker/Healing_86bbd33a_응답유실_적용1회_2026-12-21.md).
