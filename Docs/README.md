# 놀다가(NOLDAGA) 문서 안내

## 1. 문서 안내

이 문서는 저장소 `Docs/` 아래의 설계서, 운영·배포 가이드, 기능별 검증 기록, 수용 테스트·제출 증빙, 과거 작업 기록의 **진입점(목차)**입니다.

- **최신 기준 vs 과거 기록**: 현재 구현·운영의 기준이 되는 계약·가이드·최신 검증은 3~6절에 두고, 초기 설계·인계·중간 실험 기록(초기 프런트엔드 설계, 혼잡도 v2 실험, 완료 프롬프트 등)은 7절로 분리했습니다.
- **완료 판정 원칙**: 각 문서에 기록된 실제 상태만 적습니다. 미완료·일부 통과·범위 제외 항목을 완료로 표기하지 않으며, 상세 수치와 근거는 각 원본 문서를 따릅니다.
- **프론트엔드 OpenAPI 스키마**: OpenAPI 스키마 사본은 [`frontend/config/openapi.json`](../frontend/config/openapi.json)에 있으며(`frontend/Doc/` 삭제), `frontend`의 `npm run gen:api`에서 참조합니다.

| 찾는 내용 | 바로가기 |
| --- | --- |
| 로컬 실행·협업·아키텍처 | [로컬 실행](RUN-LOCAL.md) · [협업 규칙](3team/GitHub_협업_규칙_및_디렉터리.md) · [시스템 아키텍처](3team/시스템_아키텍처.md) |
| 배포·환경설정·CI/CD | [환경설정 가이드](3team/환경설정_가이드.md) · [Docker 배포 구성](3team/Docker_배포_구성.md) · [CI/CD 운영 가이드](3team/CI_CD_운영_및_수동설정_가이드.md) |
| 기획·요구사항·WBS | [기획서](Step%201/놀다가_기획서.md) · [WBS](Step%201/놀다가_WBS.md) · [요구사항·시험 상세](Step%201/놀다가_요구사항_시험_상세.md) |
| API·DB 계약 | [API 설계문서](Step%202/API_설계문서.md) · [DB 스키마 설계서](Step%202/DB_스키마_설계서.md) · [Step 2 검증 목차](Step%202/evidence/README.md) |
| Agent·Auto-Healing·보안 | [Step 3 단일 Agent](Step%203/README.md) · [Step 4 멀티 에이전트·복구·보안](Step%204/README.md) · [Auto-Healing 검증 목차](verification/auto-healing/README.md) |
| 수용 테스트·통합 검증 | [수용 테스트 설계서](Step%205/놀다가_수용_테스트_설계서.md) · [W69](Step%205/evidence/w69/README.md) · [W70](Step%205/evidence/w70/README.md) · [W128](Step%205/evidence/w128/README.md) |

---

## 2. 전체 디렉터리 구조

```text
Docs/
├── README.md                          문서 진입점(이 문서)
├── RUN-LOCAL.md                       로컬 전체 서비스 실행 안내
├── 3team/                             팀 협업 규칙·아키텍처·환경설정·Docker·CI/CD·기능별 운영 가이드
├── Step 1/                            기획서·WBS·요구사항 및 시험 상세
├── Step 2/                            API·DB 계약, 마이그레이션, 구현 검증, 초기 인계 자료
│   ├── db/                            PostgreSQL 마이그레이션 SQL (001부터 번호순)
│   ├── evidence/                      API·DB·추천·경로·RAG·Agent 연동 검증 기록 및 원자료
│   │   ├── agent-healing/             A06·Auto-Healing 연동 검증
│   │   ├── api-db/                    API·DB 구현 검증 기록
│   │   ├── rag/                       RAG K01~K05 반영·출처 표시 검증
│   │   ├── recommendation/            맞춤 추천 5유형 검증
│   │   └── route-providers/           외부 길찾기 호출·오류·막차 시각 검증
│   ├── handoff/                       과거 인계·초기 설계 자료 (frontend/, rag-design/, tools/)
│   └── rag/                           RAG 보류 문서 준비 스크립트 및 pending 자료
├── Step 3/                            단일 Festival Agent 설계, 자기성찰 결과서
│   └── evidence/                      festival-agent/, route-agent/, self-reflection/, rag/, demo/, auto-healing/
├── Step 4/                            멀티 에이전트·Auto-Healing 구현 결과·AI 보안 가드레일 설계서
│   └── evidence/
│       ├── agent/                     멀티 에이전트 통합 검증 및 설계 이력
│       ├── auto-healing/              diagnosis-recovery/, healing-history/, healing-integration/, healing-worker/, w51/
│       ├── guardrails/                jbb/, prod_lockdown/, w72_model_regression/, w72_sec05_sec08/, worker_readonly/
│       ├── rag-mcp/                   rag/, mcp/ 검증 기록
│       └── submission/                data_submission/ (JBB·Loghub 제출 패키지)
├── Step 5/                            수용 테스트 설계서·결함 기록 양식
│   └── evidence/
│       ├── w54/                       보안 인젝션 실측 기록
│       ├── w69/                       데이터 미지원·지연·오류·Auto-Healing 상태 검증
│       ├── w70/                       전체 기능 E2E 시험 계획·재검증·공개 서버 점검·F-1 시연
│       └── w128/                      맞춤 추천·동행·친구·채팅 통합 상태표
├── verification/                      기능별 구현·검증 결과
│   ├── auto-healing/                  Auto-Healing 구현·검증 요약 목차
│   ├── integrated-crowd-map/          통합 혼잡 지도 검증 증빙 (evidence/)
│   └── route-crowding/                귀갓길 혼잡적음 최종 구현 검증 및 v2 단계별 증빙 (evidence/)
└── archive/
    └── codex/                         완료된 작업 프롬프트 및 모의 API·경로 작업 기록 (mock-api/, route-providers/)
```

---

## 3. Step 1~5 주요 산출물

| 단계 | 핵심 산출물 | 하위 목차·증빙 |
| --- | --- | --- |
| **Step 1** 기획·요구사항 | [놀다가 기획서](Step%201/놀다가_기획서.md) · [WBS](Step%201/놀다가_WBS.md) · [요구사항 시험 상세](Step%201/놀다가_요구사항_시험_상세.md) | — |
| **Step 2** API·DB·설계 | [API 설계문서](Step%202/API_설계문서.md) · [DB 스키마 설계서](Step%202/DB_스키마_설계서.md) · [대화형 AI 웹 애플리케이션 설계서](Step%202/놀다가_대화형_AI_웹_애플리케이션_설계서.md) | [Step 2 검증 목차](Step%202/evidence/README.md) · [DB 마이그레이션](Step%202/db/) |
| **Step 3** 단일 Agent | [단일 Festival Agent 상태 전이 그래프 설계서](Step%203/놀다가_단일_Festival_Agent_상태_전이_그래프_설계서.md) · [W30 자기성찰 로직 테스트 결과서](Step%203/W30_자기성찰_로직_테스트_결과서.md) | [Step 3 안내](Step%203/README.md) · [Step 3 증빙 목차](Step%203/evidence/README.md) |
| **Step 4** 멀티 에이전트·복구·보안 | [멀티 에이전트 협업 아키텍처 설계서](Step%204/멀티_에이전트_협업_아키텍처_설계서.md) · [Auto-Healing 구현 결과서](Step%204/Auto-Healing_구현_결과서.md) · [AI 보안 가드레일 설계서](Step%204/놀다가_AI_보안_가드레일_설계서.md) | [Step 4 안내](Step%204/README.md) · [Step 4 증빙 목차](Step%204/evidence/README.md) |
| **Step 5** 수용 테스트 | [수용 테스트 설계서](Step%205/놀다가_수용_테스트_설계서.md) · [결함 기록 양식](Step%205/놀다가_결함_기록_양식.md) | [W69](Step%205/evidence/w69/README.md) · [W70](Step%205/evidence/w70/README.md) · [W128](Step%205/evidence/w128/README.md) · [W54](Step%205/evidence/w54/) |

---

## 4. 시스템 구성·환경설정·Docker·AWS·CI/CD

| 주제 | 문서 | 내용 |
| --- | --- | --- |
| 로컬 실행 | [RUN-LOCAL.md](RUN-LOCAL.md) | Ubuntu/WSL 환경에서 `.env` 준비 후 전체 서비스 실행 |
| 아키텍처·협업 | [시스템 아키텍처](3team/시스템_아키텍처.md) · [GitHub 협업 규칙 및 디렉터리](3team/GitHub_협업_규칙_및_디렉터리.md) | 구성요소·요청 흐름·외부 API·담당 폴더·브랜치 규칙 |
| 환경설정·정기작업 | [환경설정 가이드](3team/환경설정_가이드.md) · [정기작업 운영 예시](3team/정기작업_운영_예시.md) | 루트 `.env` 단일 규칙, 변수 목록, 스케줄러 운영 |
| Docker·AWS 배포 | [Docker 배포 구성](3team/Docker_배포_구성.md) · [AWS 배포 계획·런북](../infra/deployment/README.md) | `docker/` Compose 구성(`nol-*`), 이미지 빌드·기동·롤백, AWS 구성 참고 |
| CI/CD 운영 | [CI/CD 운영 및 수동설정 가이드](3team/CI_CD_운영_및_수동설정_가이드.md) | GitHub Actions CI 4종(`backend`, `backend-db`, `compose`, `frontend`) 및 CD 수동 설정·운영 기준 |

---

## 5. 핵심 기능 5가지 설계·검증

1. **전국 축제 탐색·실시간 혼잡 지도·현장 정보**
   - 설계·계약: [API 설계문서](Step%202/API_설계문서.md) · [DB 스키마 설계서](Step%202/DB_스키마_설계서.md)
   - 검증: [통합 혼잡 지도 증빙](verification/integrated-crowd-map/evidence/MENTORING-INTEGRATED-MAP-2026-12-01.md) · [수도권 통합 지도](verification/integrated-crowd-map/evidence/METRO-INTEGRATED-MAP-2026-12-01.md) · [CityData 안정화](verification/integrated-crowd-map/evidence/CITYDATA-STABILITY-IMPROVEMENT-2026-12-01.md) · [W69 데이터·화면 검증](Step%205/evidence/w69/README.md)
2. **AI 안심 귀가 경로·혼잡적음 추천**
   - 설계·운영: [귀갓길 혼잡적음 설계문서](3team/귀갓길_혼잡적음_설계문서.md) · [4종 데이터 구현계획](3team/귀갓길_혼잡적음_4종데이터_구현계획.md) · [배포 및 운영 가이드](3team/귀갓길_혼잡_추천_배포_및_운영_가이드.md)
   - 검증: [귀갓길 혼잡적음 최종 구현 검증결과](verification/route-crowding/귀갓길_혼잡적음_최종_구현_검증결과.md) · [외부 길찾기·막차 검증](Step%202/evidence/route-providers/) · [W70 공개 서버 실경로 점검](Step%205/evidence/w70/README.md)
3. **맞춤 추천(5유형)·동행·친구·실시간 채팅**
   - 설계·계약: [API 설계문서](Step%202/API_설계문서.md) · [5유형 v1.7 반영 검증](Step%202/evidence/recommendation/5유형_v17_반영_검증기록_2026-12-15.md)
   - 검증: [W128 통합 상태표](Step%205/evidence/w128/README.md) (REC-TC-01~07, COM-TC-01~11) · [W70 S7 통합·신고 연결 확인](Step%205/evidence/w70/README.md)
4. **AI 챗봇(멀티 에이전트)·RAG·AI 보안 가드레일**
   - 설계: [Step 3 단일 Agent](Step%203/README.md) · [멀티 에이전트 협업 아키텍처](Step%204/멀티_에이전트_협업_아키텍처_설계서.md) · [AI 보안 가드레일 설계서](Step%204/놀다가_AI_보안_가드레일_설계서.md)
   - 검증: [Supervisor·Agent 계약 검증](Step%204/evidence/agent/agent-integration/Agent_backend_contract_2026-12-15.md) · [RAG·MCP 증빙](Step%204/evidence/rag-mcp/) · [보안 가드레일·JBB·운영 잠금 증빙](Step%204/evidence/guardrails/)
   - 현재 상태 참고: RAG는 W72-D01 재개 조건 충족 전까지 비활성화 상태이며, AI 코스 기능(W70-D07)은 미구현으로 이번 제출 범위에서 제외되었습니다([W70 9.4·9.6절](Step%205/evidence/w70/README.md)).
5. **멀티 에이전트 Auto-Healing(감지·진단·복구·재검증)**
   - 설계·결과: [Auto-Healing 구현 결과서](Step%204/Auto-Healing_구현_결과서.md) · [개발 명세](3team/FESTIVAL_CROWD_AUTO_HEALING_DEV_SPEC.md) · [W48 복구 정책](Step%204/evidence/auto-healing/healing-history/W48_복구정책_v1.md)
   - 검증: [Auto-Healing 검증 목차](verification/auto-healing/README.md) · [W51 B0/B1/A1 비교](Step%204/evidence/auto-healing/w51/b1/README.md) · [A06 시연](verification/FESTIVAL_AUTOHEALING_A06_DEMO_RESULT_2026-12-03.md) · [최종 보고](verification/FESTIVAL_AUTOHEALING_FINAL_REPORT_2026-12-03.md) · [W70 F-1 분리 시험 서버 시연](Step%205/evidence/w70/README.md)

---

## 6. 통합 검증·수용 테스트·제출 증빙

| 구분 | 문서 | 현재 기록된 상태 (원본 문서 기준) |
| --- | --- | --- |
| 수용 테스트 기준 | [수용 테스트 설계서](Step%205/놀다가_수용_테스트_설계서.md) · [결함 기록 양식](Step%205/놀다가_결함_기록_양식.md) | 전체 시험 ID 및 합격 기준 정의 |
| **W128** 추천·동행·친구·채팅 | [W128 통합 상태표](Step%205/evidence/w128/README.md) | REC-TC-01~07·COM-TC-01~11 점검 기록. 친구 삭제 뒤 1:1 새 메시지 정책 확인(Q01), 사용자 신고 버튼(W128-D07)은 12/28 제출 포함 결정 후 W70 9.8절에서 연결 확인 |
| **W69** 데이터·Auto-Healing | [W69 검증 결과](Step%205/evidence/w69/README.md) | 총 57건: 통과 33 · 일부 10 · 실패 4 · 해당 없음 10 · 차단/미시험 0 (12/25 W70-D01 해결로 HEAL-TC-05·06 통과 정정, 잔여 일부/실패 항목 존재) |
| **W70** 전체 기능 E2E·F-1 | [W70 시험 계획과 결과](Step%205/evidence/w70/README.md) | 최종 `main` 모의 흐름 재검증·공개 서버 1·2차 점검·F-1 분리 시험 서버 시연 통과·신고 버튼 연결 확인 완료. **W70 완료 판정은 아님** (실호출·RAG·AI 코스 미구현 등 잔여 항목 존재; 운영 워커 공유 방식 F-1 결함 W70-D03~D05는 미사용 처리) |
| 보안·운영 제한 | [W54 실측](Step%205/evidence/w54/) · [prod_lockdown](Step%204/evidence/guardrails/prod_lockdown/README.md) · [worker_readonly](Step%204/evidence/guardrails/worker_readonly/README.md) · [w72_sec05_sec08](Step%204/evidence/guardrails/w72_sec05_sec08/README.md) · [w72_model_regression](Step%204/evidence/guardrails/w72_model_regression/README.md) | 관리자 API 권한, 읽기 전용 워커, SEC-05·SEC-08 및 모델 회귀 검증 기록 |
| 제출 증빙 패키지 | [제출 요건 대조](Step%204/evidence/submission/data_submission/제출요건_기존증빙_대조.md) · [JBB 패키지](Step%204/evidence/submission/data_submission/jbb_package/README.md) · [Loghub 패키지](Step%204/evidence/submission/data_submission/loghub_package/README.md) · [Auto-Healing 1차 제출 안내](Step%204/evidence/auto-healing/healing-history/Auto-Healing_1차제출_전달안내.md) | 외부 제출용 데이터·보안·복구 증빙 패키지 |

---

## 7. 과거 설계·작업 기록

아래 자료는 작성 시점의 설계·인계·실험 이력을 보존하기 위한 문서입니다. 현재 구현 계약은 3~6절의 최신 문서를 우선합니다.

- **초기 프런트엔드 설계·리뷰 (2026-11-22~25, 기존 `frontend/Doc/` 통합)**
  - [FRONTEND-PLAN.md](Step%202/handoff/frontend/FRONTEND-PLAN.md) · [UI-DESIGN-SYSTEM.md](Step%202/handoff/frontend/UI-DESIGN-SYSTEM.md) · [FRONTEND-IMP-PLAN.md](Step%202/handoff/frontend/FRONTEND-IMP-PLAN.md) · [API-INTEGRATION.md](Step%202/handoff/frontend/API-INTEGRATION.md) · [REVIEW_1122_codex.md](Step%202/handoff/frontend/REVIEW_1122_codex.md)
- **초기 RAG 설계안 (기존 `frontend/Doc/` 통합)**
  - [놀다가(NOLDAGA) RAG 시스템 설계안](Step%202/handoff/rag-design/%EB%86%80%EB%8B%A4%EA%B0%80%28NOLDAGA%29%20RAG%20%EC%8B%9C%EC%8A%A4%ED%85%9C%20%EC%84%A4%EA%B3%84%EC%95%88.md) · [놀다가(NOLDAGA) RAG 지식베이스 구성안](Step%202/handoff/rag-design/%EB%86%80%EB%8B%A4%EA%B0%80%28NOLDAGA%29%20RAG%20%EC%A7%80%EC%8B%9D%EB%B2%A0%EC%9D%B4%EC%8A%A4%20%EA%B5%AC%EC%84%B1%EC%95%88.md)
- **초기 모의 API·도구 인계 및 시나리오 초안**
  - [11/23 주간 인계(모의 API)](Step%202/handoff/README.md) · [에이전트 도구 스키마](Step%202/handoff/tools/) · [기능 시나리오 초안](3team/놀다가_기능_시나리오_초안.md) · [귀갓길 혼잡적음 기능 구현분석](3team/귀갓길_혼잡적음_기능_구현분석.md)
- **혼잡도 v2 단계별 실험·검증 기록 (2026-12-03)**
  - [정책 구현](verification/CROWD_V2_POLICY_IMPLEMENTATION_RESULT_2026-12-03.md) · [실제 관측](verification/CROWD_V2_REAL_OBSERVATION_VALIDATION_RESULT_2026-12-03.md) · [기준 시뮬레이션](verification/CROWD_V2_THRESHOLD_SIMULATION_RESULT_2026-12-03.md) · [UI·정책 최종 검증](verification/CROWD_V2_UI_POLICY_FINAL_RESULT_2026-12-03.md) · [로컬 통합](verification/LOCAL_CROWD_V2_INTEGRATION_RESULT_2026-12-03.md) · [v2 단계별 원자료](verification/route-crowding/evidence/)
- **완료된 작업 프롬프트·모의 API/경로 작업 기록**
  - [`archive/codex/`](archive/codex/) (`mock-api/`, `route-providers/` 포함)

---

## 8. 문서 관리 기준

- **설계와 검증 분리**: 설계서(`Docs/Step N/*설계*`)에는 계약과 기준만 적고, 실행 결과·검증 기록·원자료는 `evidence/`에 남깁니다.
- **검증 조건 명시**: 모든 검증 기록에는 기준 커밋·실행 환경(DB 마이그레이션 번호 포함)·실호출/모의 여부를 명시합니다.
- **증빙 및 마이그레이션 보존**: 실측 원자료·제출 패키지와 적용된 DB 마이그레이션 SQL은 임의로 수정·삭제하지 않습니다.
- **경로 변경 및 공개 저장소 주의**: 문서 경로를 바꿀 때는 담당자와 확인하고 상대 링크·실행 경로를 함께 검증합니다. 비밀값·서버 주소·IP·개인 연락처는 어떤 문서에도 기록하지 않습니다. ([협업 규칙](3team/GitHub_협업_규칙_및_디렉터리.md))
