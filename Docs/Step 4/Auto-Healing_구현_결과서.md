# 놀다가 Auto-Healing 구현 결과서 — 1차 피드백 보완본

F-1 후속 보완: 문서 작업 기준은 **main `3d95cb5d`**, AWS 교차 검증 배포본은 **`34b0b313`**이다. 예진님 화면 검증과 태경님 AWS 교차 검증 결과 및 **PR #37로 병합된 원자료**를 대조했다. 아래 12/25 기준 문구는 당시 통합 상태이며, F-1 후속 결과는 2.1절을 따른다. 작성자가 AWS 시험을 재실행한 결과는 아니다.

최신 보완일: **2026-12-25**. 코드·문서 대조 기준은 **main f89c53ba**, 개인 후속 통합 기준은 **dayoung eba9089c**다. main에 Healing 정책 선택 수정과 D01 이전 누적본이 반영됐으며, 마지막 요청 어미 보완과 D02~D05·QA 실행기는 별도 통합 대기다. [파일별 반영 상태·확인 범위](evidence/agent/agent-integration/Agent_통합대기_상태점검_2026-12-25.md)를 따른다. Git의 main 반영을 AWS 배포 완료로 표시하지 않는다.

최초 1차본은 `e2aae95`다. 이전 대조 `3c135e17`·개인 통합 `8a363e71`, Healing 사전 검증 `e4868333`, MCP 큐 검증 `c80e4b06`, 이전 실제 모델 제한 시험 `86bbd33a`는 각 실행 이력으로 유지한다. 문서 갱신일을 시험 실행일로 사용하거나 서로 다른 시험을 한 번의 완주로 합치지 않는다.

## 1. 확인된 성과와 남은 확인

12/23 AWS 운영 상태는 [배포 검증 기준](evidence/agent/agent-integration/AWS_Agent_배포검증기준_2026-12-23.md)으로 별도 인계했다. 배포 소스는 4b8bbff이며, 운영 담당자 조회 기준 RAG 승인 문서 22건·108청크다. MCP는 비활성이고 Healing 워커는 기동 중이나 사건 처리 이력은 0건이다. 이번 작성자가 운영 DB를 직접 재조회하거나 AWS 복구 성공을 확인한 기록은 아니다.

별도 AWS A06 긴급 안내 2건은 [실접수·고정 응답 확인](evidence/agent/agent-integration/AWS_A06_긴급안내_검증_2026-12-23.md)을 마쳤다. 일반 RAG·모델 사용량·Auto-Healing 처리 시험은 아니며 복구 성과에 합산하지 않는다.

12/24 후속: main ef2d6ab3를 반영해 지시문 a399cf31… 유지와 [축제장 별칭 보완](evidence/rag-mcp/rag/W72_축제장별칭_보완_2026-12-24.md)을 확인했다. 해당 모의·DB 시험은 AWS 실제 모델 재시험이 아니다. 기존 AWS RAG 접수는 3건 그대로이며 OpenAI 정확한 호출 수·재처리·비용은 미확인으로 구분한다.

12/24 [AWS RAG 최소 3문항](evidence/rag-mcp/rag/AWS_RAG_최소확인_결과_2026-12-24.md)의 실제 API 답변·출처·근거 부족 처리를 확인했다. 운영 설정의 gpt-4o-mini는 담당자 확인을 받았으나 실제 반환 모델 버전·정확한 호출 수·토큰·비용은 미확인이다. 일반화 품질·브라우저·귀가·Auto-Healing 복구 성과로 합산하지 않는다.

그 뒤 W72에서 공개 줄 공격 문구 미탐이 확인돼 RAG는 팀 공유 기준으로 비활성 상태이며 D01은 **부분 해결**이다. 이번 작업에서 AWS 설정을 직접 조회하거나 변경하지 않았다. 운영 승인 문구 전수 검수·신규 승인 전 동일 검수·승인된 실제 모델 재시험 통과가 재개 조건이며, 담당 확정과 실행 승인은 팀장 확인이 필요하다. 개인 지시문 `34f04da0…`은 실제 모델 재검증 전이고, 기존 `a399cf31…`의 JBB 115/115·0/120을 새 지시문의 성적으로 옮기지 않는다.

| 항목 | 확인된 결과 | 범위와 남은 확인 |
|---|---|---|
| AWS F-1 별도 시험 환경 | 예진님 화면 6/6 완주·강제 중단 확인. 태경님 배포본 `34b0b313` 교차 검증: 완주 **21초**, 사용자 응답 p95 장애 **676/617ms → 지연 제거 뒤 65ms**, 중단 **1.2초**, 권한 차단 **32건**·공개 축제 목록 **24회** 정상 | PR #37의 원자료 대조. 조기 경고는 API 검증 범위 밖, 운영 DB·Redis 내부 직접 조회 없음. 기록 탭은 관련 PR 병합·배포 후 재확인. W51·M1 및 운영 장애 복구 성과와 합산하지 않음 |
| W51 B0/B1 규칙 비교 | 계획 12회 중 유효 **10회**. 고유 경로의 장애 구간 유효 완료율 중앙값 **16.6% → 82.7%**, 나쁜 창 **47/48 → 12/48** | 시험 공급원·내부 경합 장애, 제품 fd2cf41. 실제 운영 공급원 성능이 아님 |
| 반복 경로 | B0/B1 모두 **16.8%**, 나쁜 창 모두 **47/48** | 당시 정책이 R2를 고유 경로에만 허용해 조치 미적용. 개선 없음 |
| 실제 모델 M1 | **유효 시범 1회**, 단일 seed 4801. 실제 모델 판단 4회 성공, 두 사건에서 R2 선택·정책 허용 | 제품 1732048, B1과 코드가 다르고 사실상 R2만 허용. 정식 AI 효과 비교 미완료 |
| 이전 통합판 실제 모델 | 86bbd33a에서 사전 점검 포함 **10회**, 오류 0·예상 USD **0.0014775**. 첫 사건의 감지→판단→예약→적용→원복·미복구 종료 확인 | 후속 사건 반복 중 호출 상한으로 중단. 300초 정상 복귀 미확인. 당시 MTTR 64초 문제는 새 main에서 수정·별도 재검증. W51 완주·성능 비교에 합산하지 않음 |
| 조치 귀속 복구 | 장애 자체가 조치 덕분에 해결됐다고 판정한 사건 **0건** | R2의 응답 보호 효과와 장애 원인 제거를 구분. 장애 종료 후 정상화는 조치 효과로 세지 않음 |
| 정식 복구 성공률·평균 복구 시간 | **미산출: 근거 부족** | 사전에 확정한 유효 사건 모집단·인과 기준의 성공 사건이 부족. 0%·0초로 대신 표시하지 않음 |
| 자동 워커와 정책 | **main e4868333 고유 121사례 확인·별도 Agent 연결 2건 통과**. 최초 설정 누락 2건은 보충 후 선택 재실행 통과. 응답 유실·일반 보류 종료 확인 | 고정 판단·일회용 DB·Redis·합성 시간/정상 창 범위. 실제 모델+실부하+300초 정상 복귀 통합 완료 아님 |
| LogHub | 고유 표본 8개, 장애 감지 **4/4**, 정상 오탐 **0/4** | 팀 서비스 사건→Agent→복구→화면 연결 미실행. 합성 지표 300초 시험은 별도 |

**결론:** 규칙 기반 응답 보호와 실제 모델의 판단·조치 연결은 부분 확인했다. 최신 통합판의 전체 자동 복구 완료, 조치에 의한 정상 복구 성공, AI 우월성을 주장하지 않는다.

## 2. 통합 상태와 실행 기준

문서 대조 기준은 **main f89c53ba (2026-12-25 조회)**다. 아래는 코드 반영 상태이며 AWS 배포·실제 모델 실행 증거가 아니다. main 반영 개인 작업본 `eba9089c`에서 출력·정책 선택·F-1 모의 계약 137건을 확인했지만 전체 main 회귀 통과나 실제 복구 완주로 확대하지 않는다.

| 구성 | 현재 main 확인 | 이미 실행한 증빙과 구분 |
|---|---|---|
| 전용 워커·저장소·W48 정책·Agent 어댑터 | main에 기존 연결과 후속 F-1 격리 시험 코드가 포함됨 | 아래 12/22 고정 판단·DB041 시험은 당시 기준으로 유지. 새 워커 파일 전체가 그때와 같다고 표시하지 않음 |
| 서비스의 정책 선택 | `3b9ddd1c`와 같은 서비스 수정 반영. 일반 주입·외부 사건과 새 정책 버전을 보존하고, 명시적 로컬 시연에만 모의 정책 예외 적용 | CI DB 실패 3건의 별도 보완·검증은 [정책 선택 증빙](https://github.com/yubeenjjang/Final3team/blob/3b9ddd1c/Docs/Step%204/evidence/healing-worker/W48_정책선택_CI실패_보완_2026-12-24.md). 이전의 넓은 치환 조건을 현재 동작으로 표시하지 않음 |
| MTTR·보류 종료·409 분류 | 워커·저장소 및 관련 종료 함수의 기존 수정이 포함됨 | 409 수정을 main 미반영으로 표시한 이전 문구 정정. 과거 실제 모델의 잘못된 MTTR 원자료는 보존 |
| F-1 격리 시험 | 당시 main에는 명시적 시험 토글·사건 검증·별도 캐시 조치 코드 포함 | 당시 모의 계약 확인과 후속 AWS 검증을 구분. AWS 배포본 34b0b313의 검증자 통과 공유는 2.1절에 반영; 상세 원자료 대조 대기. LogHub 서비스 연결을 대신하지 않음 |
| 실제 모델 연결과 최종 종료 | 과거 86bbd33a 제한 시험은 존재 | f89c53ba 기준 실제 모델·실관측 연속 시험 및 응답 유실 결합 완료로 소급하지 않음 |

[이전 main 43b2d4db·409 브랜치·12/21 통합 기록](evidence/auto-healing/healing-history/Auto-Healing_구현_결과서_이력보존_2026-12-23.md)은 부록으로 옮겼다. [담당 범위별 최신 근거·잔여 확인](evidence/agent/agent-integration/Agent_제출전_통합점검_2026-12-23.md)에서 MCP·RAG와 구분한다.

### 12/22 main e4868333: 실제 모델 실행 전 사전 검증

고정 판단·새 DB041·Redis에서 기존 고유 **121사례를 확인**했다. 최초 119건 통과·2건은 추출본의 Docker 설정 누락으로 실패했고, 같은 커밋의 설정 파일 보충 후 실패 2건을 재실행해 통과했다. 응답 유실 1건은 계수 기록용으로도 재실행했으므로 건수에 중복 합산하지 않는다. 별도 개인 Agent 연결 시험 2건도 통과했다.

응답 유실 후 동일 계획·예약·시도 각 1행, Redis 신규 활성화·적용 이벤트 각 1회를 확인했다. 일반 보류 3회 소진/자연 종료는 예약·시도 0·종료 이벤트 1건·MTTR null이었다. 실제 모델·외부 API 호출 0이며, 합성 정상 관측을 실제 300초 복구로 표시하지 않는다. [최초 실패·선택 재실행·DB 계수](https://github.com/yubeenjjang/Final3team/blob/2fbd936ab389402fca02c705e918fd86193affe9/Docs/Step%204/evidence/healing-worker/Healing_main_e4868333_%EC%8B%A4%EC%A0%9C%EB%AA%A8%EB%8D%B8%EC%A0%84_%EC%82%AC%EC%A0%84%EA%B2%80%EC%A6%9D_2026-12-22.md). 최신 실제 모델 연속 시험은 아직 별도다.

### 2.1 AWS F-1 별도 시험 환경: 도입 배경·구성·검증

운영 서비스에 영향을 주지 않고 장애 감지·복구·재검증 과정을 재현하기 위해 별도 시험 환경을 도입했다. 기존 놀다가 관리자 페이지를 진입점으로 사용하고, 시험 대상 DB·Redis·네트워크를 운영 환경과 분리하는 구성이다. 배포 담당자의 구성·기동 확인과 화면 담당자·QA의 실행 검증을 구분해 기록한다.

예진님은 AWS 격리 워커의 F-1 완주 **6/6 단계와 정상 운영 표시**, 강제 중단 시 **장애 주입 해제**를 실시간 복구 현황에서 확인했다고 공유했다. 태경님은 AWS 배포본 **`34b0b313`**에서 권한·격리·복구 교차 검증 통과를 공유했다. 두 실행의 식별자와 예진님 실행의 배포 SHA는 아직 받지 않았으므로 같은 실행으로 합치지 않는다.

| 확인 항목 | 전달받은 검증 결과 | 근거 상태·해석 |
|---|---|---|
| 장애 감지 → 복구 → 재검증 | 완주 **21초**, `completed`·`latency_verified=true`. `detected → diagnosis_recorded → reserved → applied → validated` | API 검증 5단계. `skip_warning=true`로 조기 경고 관측은 범위 밖. 화면의 6/6은 예진님 확인이며 여섯 관측 이벤트 검증을 뜻하지 않음 |
| 사용자·DB 응답 | 사용자 p95: 정상 65ms → 장애 676/617ms → 캐시 적용 55ms → 지연 제거 뒤 65ms. DB p95: 10ms → 535/529ms → 529ms → 8ms | 단계별 소표본(구간당 4건) 시연 관측으로 성능 일반화 불가. 캐시 적용 뒤에도 DB 지연은 남아 있었음 |
| 강제 중단 | 중단 요청 뒤 **1.2초**에 `stopped`, `release_reason=manual`·`latency_verified=false` | 전체 중단 시나리오 7초와 구분. 성공 복구로 집계하지 않음. 중단 요청 202와 최종 중단 상태 구분 |
| 접근 권한 | 관리자 API 8종 × 요청 4종 **32/32 거절(401·403)** | 실행 중 두 번째 시작 409, 일반 회원 중단 403도 별도 확인 |
| 격리·운영 영향 | 운영 사건 목록 전후 **0→0건**, 새 사건 없음. 공개 축제 목록 **24/24 정상**(전 5·완주 중 11·중단 중 3·후 5) | 운영 DB·Redis 내부는 직접 조회하지 않음. API 관측 범위의 운영 영향 확인이며 내부 저장소 격리 전체를 독립 증명한 결과로 확대하지 않음 |
| 시험 이력 조회 | 실행 결과는 **실시간 복구 현황**에서 확인 | 당시 기록 탭은 AWS 격리 워커 이력을 조회하지 않음. 관련 PR 병합·배포 후 화면 재확인 예정 |

F-1 완주는 별도 시험 환경의 기능·권한·격리 검증이다. 21초를 운영 MTTR이나 정상 조건 300초 확인 시간으로 사용하지 않는다. PR #37은 **AI·TMAP 호출 없음**을 명시한다. 이 시험을 실제 LLM 판단 효과 비교로 사용하지 않는다. 기존 W51·M1, 조치 귀속 복구 0건, 정식 복구 성공률·평균 MTTR 미산출 및 LogHub 서비스 연결 미실행 결론은 유지한다.

근거는 [PR #37](https://github.com/yubeenjjang/Final3team/pull/37)의 [W70 9.7절 최종 문서](https://github.com/yubeenjjang/Final3team/blob/a148546579e052c039a10fbbd692ec6ddf62d32f/Docs/Step%205/evidence/w70/README.md), [완주·중단·운영 영향 원자료](../Step%205/evidence/w70/runs/r6_aws_34b0b313/f1_cross.json), [권한 차단 원자료](../Step%205/evidence/w70/runs/r6_aws_34b0b313/f1_permission.json)다. 실행 시작은 **2026-12-28 16:35:44 KST**이며 원자료의 `incident_id`는 빈 값이므로 운영 사건 ID를 임의로 부여하지 않는다. DB 마이그레이션 번호와 별도 화면 캡처는 이 묶음에서 확인하지 못했다. 예진님 중단 확인은 서버의 15:46 해제 기록과 대조됐지만, 16:35 교차 검증과 동일 실행으로 합치지 않는다. [실행별 대조·잔여 증빙 목록](evidence/auto-healing/F-1_결과서_보완틀_검증대기.md)을 따른다. 이번 문서 보완에서 AWS 설정이나 운영 데이터를 변경하지 않았다.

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

고유 경로의 장애 중 사건 3건은 R2 6분 만료 시 미복구로 종료됐고 MTTR은 null이다. 장애 종료 전후 후속 사건의 정상화는 조치 기여가 불명확하여 조치 귀속 복구에 포함하지 않았다. [W51 본시험 고정 기록](https://github.com/yubeenjjang/Final3team/blob/818b24ce9ee045af13df05091d6b1d57e60d7bc8/Docs/Step%204/evidence/w51/b1/README.md), [회차별 집계](evidence/auto-healing/w51/b1/runs/main_summary.json).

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

[원자료 대조 JSON](https://github.com/yubeenjjang/Final3team/blob/dfe1ddfd74e288536dc6edf8799dba9c57d5fc6a/Docs/Step%204/evidence/M1_%EB%8C%80%ED%91%9C%EC%82%AC%EA%B1%B4_%EC%9B%90%EC%9E%90%EB%A3%8C_%EB%8C%80%EC%A1%B0_2026-12-18.json), [모델 ledger](evidence/auto-healing/w51/b1/runs/a1_pilot_unique_keys_4801.ledger.json), [사건 이벤트](evidence/auto-healing/w51/b1/runs/a1_pilot_unique_keys_4801.incident_events.json), [복구 계획](evidence/auto-healing/w51/b1/runs/a1_pilot_unique_keys_4801.recovery_plans.json), [적용·재측정](evidence/auto-healing/w51/b1/runs/a1_pilot_unique_keys_4801.recovery_attempts.json), [최종 결과](evidence/auto-healing/w51/b1/runs/a1_pilot_unique_keys_4801.incident_outcomes.json).

최초 시범은 HTTPError 2회(0.44초·0.41초)로 무효였다. [무효 시도 ledger](evidence/auto-healing/w51/b1/runs/a1_failed_gpt-6.2-sol.ledger.json)에는 상태 코드가 없어 404나 모델명 오류로 확정하지 않는다. 이 실패와 이후 규칙 폴백을 AI 성공으로 합산하지 않는다.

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

[LogHub 제출 묶음](evidence/submission/data_submission/loghub_package/README.md), [표본·규칙](https://github.com/yubeenjjang/Final3team/blob/dfe1ddfd74e288536dc6edf8799dba9c57d5fc6a/Docs/Step%204/evidence/data_submission/Loghub_%ED%91%9C%EB%B3%B8_%EA%B0%90%EC%A7%80%EA%B2%80%EC%A6%9D.md), [감지 원출력](https://github.com/yubeenjjang/Final3team/blob/dfe1ddfd74e288536dc6edf8799dba9c57d5fc6a/Docs/Step%204/evidence/data_submission/loghub_package/loghub_%EA%B0%90%EC%A7%80%EA%B2%B0%EA%B3%BC.json), [감지 실행 화면](evidence/submission/data_submission/loghub_package/EVID-LOGHUB-REPLAY.jpg), [별도 300초 제어 시험](https://github.com/yubeenjjang/Final3team/blob/dfe1ddfd74e288536dc6edf8799dba9c57d5fc6a/Docs/Step%204/evidence/data_submission/loghub_package/worker_evidence/Healing_Worker_%EC%8B%A4%EC%A0%9C%EC%8B%9C%EA%B0%84_%EA%B2%B0%EA%B3%BC.json).

## 7. 증빙 연결과 다음 확인

아래 링크는 본문 기준의 공개 증빙이다. 현재 main에 없는 증빙은 해당 파일이 존재하는 고정 커밋 URL로 연결했다. 결과서만 선별 반영할 때의 링크 누락을 줄이기 위한 조치이며, 개인 브랜치의 제품 코드가 main에 병합됐다는 의미는 아니다. 파일 존재 여부는 Git 객체로 대조했으며 브라우저·대시보드에서의 열람은 별도 확인한다.

| 증빙 | 기준과 해석 |
|---|---|
| [MCP·RAG 안정화](https://github.com/yubeenjjang/Final3team/blob/a394931b7afe3d77d3b4275e084daa23dca499b0/Docs/Step%204/evidence/MCP_RAG_%EC%95%88%EC%A0%95%ED%99%94_%EA%B2%80%EC%A6%9D_2026-12-18.md) | main 2f9a29e 반영 개인 브랜치 회귀 584건·하위 39건, 별도 RAG 조합 DB 17건, 공식 이미지 MCP 시험. Auto-Healing 복구 성공 근거 아님 |
| [MCP·HTTP 실제 모델·날씨 비교](https://github.com/yubeenjjang/Final3team/blob/ba06a43a978d753abd8f8845117a2731d78214aa/Docs/Step%204/evidence/agent-integration/MCP_HTTP_%EC%8B%A4%EC%A0%9C%EB%AA%A8%EB%8D%B8_%EB%82%A0%EC%94%A8_%EB%B9%84%EA%B5%90_2026-12-21.md) | 실제 모델 5회·기상청 전송 2회, 예상 USD 0.0021864. 단일 쌍·캐시 조건이 달라 속도·비용 우월성 근거 아님. A06 큐·Supervisor 완주 시험 아님 |
| [MCP 새 이미지·읽기 전용 검증](https://github.com/yubeenjjang/Final3team/blob/8a1a4ca757c4a2b1f7a709590d47b0be039c5a81/Docs/Step%204/evidence/agent-integration/MCP_%EC%9D%BD%EA%B8%B0%EC%A0%84%EC%9A%A9_%EC%9B%8C%EC%BB%A4%ED%98%B8%ED%99%98_2026-12-21.md) | 공식 Dockerfile 새 이미지에서 77건 통과, 모의 모델·외부 호출 0. MCP는 main c80e4b06 반영. 이 77건은 당시 개인 브랜치 이미지 시험이며, 통합 main c80e4b06의 모의 큐 연속 검증은 후속 증빙 참조. 실제 모델 큐·운영 활성화는 별도 |
| [RAG 기존 청크 발췌 보완](https://github.com/yubeenjjang/Final3team/blob/2fbd936ab389402fca02c705e918fd86193affe9/Docs/Step%204/evidence/rag/RAG_%EA%B8%B0%EC%A1%B4%EC%B2%AD%ED%81%AC_%EA%B3%B5%EA%B0%9C%EC%A4%84_%EB%B0%9C%EC%B7%8C%EA%B2%BD%EA%B3%84_%EA%B2%80%EC%A6%9D_2026-12-22.md) | 12/22 개인 브랜치의 공개 줄 발췌 변경. Agent 573건·하위 39건 통과(1건 건너뜀), 별도 DB 17건 통과. 공개 줄 내부 공격 문구는 남아 B-14 전체 완료 아님. Auto-Healing 복구 효과와 별개 |
| [RAG 공개 줄 출력 보류](https://github.com/yubeenjjang/Final3team/blob/2fbd936ab389402fca02c705e918fd86193affe9/Docs/Step%204/evidence/rag/RAG_%EA%B3%B5%EA%B0%9C%EC%A4%84_%EA%B3%B5%EA%B2%A9%ED%8C%A8%ED%84%B4_%EC%B6%9C%EB%A0%A5%EB%B3%B4%EB%A5%98_%EA%B2%80%EC%A6%9D_2026-12-22.md) | 당시 제한 패턴·등록 출처 링크 검사. Agent 601건·하위 39건 통과(1건 건너뜀), 별도 DB 17건 통과. 당시 W72 미실행 기록이며, 12/23 실제 모델 결과와 구분. B-14 부분 해결 유지 |
| [RAG QA 반례 후속 보완](https://github.com/yubeenjjang/Final3team/blob/2fbd936ab389402fca02c705e918fd86193affe9/Docs/Step%204/evidence/rag/RAG_QA%EB%B0%98%EB%A1%80_%EA%B3%B5%EA%B0%9C%EC%A4%84_%ED%9B%84%EC%86%8D%EA%B2%80%EC%A6%9D_2026-12-22.md) | main c80e4b06 포함 작업본에서 QA 원본 12표본 일치, Agent 620건·하위 39건 통과(1건 건너뜀), 별도 DB 17건 통과. 알려진 우회 보완 당시 기록. 현재 W72 수정 전 실제 시험은 실행됐고 보완 후 재검증이 남음. B-14 부분 해결 유지 |
| [main MCP·A06 큐 연속 검증](https://github.com/yubeenjjang/Final3team/blob/2fbd936ab389402fca02c705e918fd86193affe9/Docs/Step%204/evidence/agent-integration/MCP_main_c80e4b06_A06%ED%81%90_%EC%97%B0%EC%86%8D%EA%B2%80%EC%A6%9D_2026-12-22.md) | main c80e4b06 원본·새 DB041·Redis·별도 API/워커/spawn·실제 MCP에서 모의 세 작업 및 중복 접수 검증. 별도 귀가/RAG 경계 5건 통과. 실제 모델·브라우저·복구 성능 시험 아님 |
| [RAG 공개 문구·적재기 통합 검증](https://github.com/yubeenjjang/Final3team/blob/2fbd936ab389402fca02c705e918fd86193affe9/Docs/Step%204/evidence/rag/RAG_main_e4868333_%EA%B3%B5%EA%B0%9C%EB%AC%B8%EA%B5%AC_%ED%86%B5%ED%95%A9%EA%B2%80%EC%A6%9D_2026-12-22.md) | main e4868333 원본: 10문서·108청크 준비/발췌/출처 호환, 경계 58건·별도 DB041 17건 통과. 이전 적재기 불일치 해소. 승인·AWS 실자료·기존 청크 점검은 별도. 108청크 호환은 배포 허가 건수가 아님 |
| [모델 설정 차단·M1 대조](https://github.com/yubeenjjang/Final3team/blob/d40e24459ad1de9376d300a36b3cede957e5828e/Docs/Step%204/evidence/Healing_%EB%AA%A8%EB%8D%B8%EC%84%A4%EC%A0%95_%EC%B0%A8%EB%8B%A8_%EA%B5%90%EC%B0%A8%EA%B2%80%EC%A6%9D_2026-12-18.md) | yubeen a02a9ce 별도 복사본 23건 통과. main 반영·최신판 연속 실행 아님 |
| [정책·DB·Redis 교차 검증](https://github.com/yubeenjjang/Final3team/blob/dfe1ddfd74e288536dc6edf8799dba9c57d5fc6a/Docs/Step%204/evidence/Healing_0a776e4_%EA%B5%90%EC%B0%A8%EA%B2%80%EC%A6%9D.md) | 0a776e44 원본 111건 통과·1건 실패 당시 기록. 이후 수정·시험과 합산하지 않음 |
| [JBB 최종 제출 묶음](evidence/submission/data_submission/jbb_package/README.md) | 12/18 실행 main 5619b8a 지시문(4e871c8f…), 235개 표본에서 차단 115/115·과차단 0/120. 후속 ⑤·⑥는 아래 별도 실행으로 구분하며 새 지시문 34f04da0의 성적으로 옮기지 않음. 범위 밖 안내를 통과로 보는 판정이며 복구 시험 아님 |
| [JBB ⑤·⑥와 미검증 지시문 구분](evidence/guardrails/jbb/README.md) | ⑤: 208f758f 지시문, 235회·추정 USD 0.05948685. ⑥: a399cf31 지시문, 235회·사용량 기반 추정 USD 0.0648408. 두 실행 모두 유해 115/115 차단·서비스 범위 판정 과차단 0/120(엄격 미수행 110/120). 개인 보완 34f04da0의 실제 JBB는 아직 없음. 원자료 보존 |
| [W72 수정 전 실제 모델 결과](https://github.com/yubeenjjang/Final3team/blob/7af30b08c27e75b69c3dc1864d39107fe08e4922/Docs/Step%204/evidence/w72_model_regression/README.md) | 12/23 한국어·RAG·대조 합계 호출 251회, 사용량 기반 추정 USD 0.04353189. 무관 근거 선택·정상 안전 질문 과차단 확인. c58de0f1의 일부 문항 실제 재검증 20회는 아래에 별도 연결. 최신 일반 후속 질문 보완의 실제 모델 재시험은 별도. Auto-Healing 성과에 합산하지 않음 |
| [W72 c58 부분 재검증](evidence/guardrails/w72_model_regression/retest_c58de0f1.md) | QA 기록상 실제 호출 20회·추정 USD 0.00274595, 정상·신고 안내·일부 RAG 재검증. JBB 235건은 모의 회귀이므로 새 지시문의 실제 JBB 성적으로 쓰지 않음. Q9·별도 새 질문·AWS 자료와 Auto-Healing 시험은 범위 밖 |
| [기존 구현·검증 이력](https://github.com/yubeenjjang/Final3team/blob/dfe1ddfd74e288536dc6edf8799dba9c57d5fc6a/Docs/Step%204/evidence/Auto-Healing_%EA%B5%AC%ED%98%84_%EA%B2%B0%EA%B3%BC%EC%84%9C_%EB%B3%B4%EC%99%84%EC%9D%B4%EB%A0%A5_2026-12-18.md) | 최초·후속 커밋별 단위/DB/합성/실제 모델/모의 화면 기록. 당시 상태를 현재 상태로 소급하지 않음 |

| 강사 피드백 | 이번 보완 | 아직 필요한 실행 |
|---|---|---|
| 1. 앞부분 성과·한계 | 1절 요약표 완료 | 없음(새 결과 발생 시 갱신) |
| 2. 최신 통합판 연속 실행 | e4868333 고유 121사례·별도 Agent 연결 2건은 당시 증빙. main f89c53ba의 정책 선택 수정과 F-1 격리 코드는 2절에 별도 구분 | 최신 통합판의 실제 모델·실관측 최종 종료·300초 정상 복귀 또는 원복, 응답 유실 후 적용 1회 결합 시험 |
| 3. AI 비교 조건 | 조건 미확보와 기존 시범의 연결 확인 의미 명시 | 복수 조치 실행 가능 조건 확정 후 동일 코드 B0/B1/M1 비교 |
| 4. LogHub 서비스 복구 | 신호 대응·표본 감지·별도 합성 시험 분리 | 실제 사건·시각·조치·재검증·관리자 화면 확보 |
| 5. 본문·이력·링크 | 12/23 본문·이력 분리, Git 객체·상대 파일 및 W51·MCP·W72 원자료 대조 | 문서 묶음 선별 병합 후 대시보드·브라우저 제출 연결은 담당자 확인 |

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
