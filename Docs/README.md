# 놀다가 문서 안내

기획·설계는 STEP 순서로, 기능별 검증은 `verification/`에서 찾을 수 있습니다.

```text
Docs/
├── 3team/           협업 규칙·시스템 구조·배포 구성
├── RUN-LOCAL.md     로컬 실행
├── Step 1/          기획·요구사항·WBS
├── Step 2/          API·DB 계약, 마이그레이션, 연동·검증
├── Step 3/          단일 Agent 설계, 자기성찰, 시연
├── Step 4/          멀티 에이전트, Auto-Healing, 보안
├── Step 5/          수용 테스트, 결함 기록, 통합 증빙
├── verification/    기능별 구현·검증 목차와 결과
└── archive/codex/   완료된 작업 프롬프트
```

| 찾는 내용 | 주요 문서 |
| --- | --- |
| 로컬 실행·시스템 구조 | [로컬 실행](RUN-LOCAL.md) · [아키텍처](3team/시스템_아키텍처.md) · [Docker 배포](3team/Docker_배포_구성.md) |
| 기획·일정·요구사항 | [기획서](Step%201/놀다가_기획서.md) · [WBS](Step%201/놀다가_WBS.md) · [요구사항·시험 상세](Step%201/놀다가_요구사항_시험_상세.md) |
| API·DB | [API 설계](Step%202/API_설계문서.md) · [DB 스키마](Step%202/DB_스키마_설계서.md) · [검증 목차](Step%202/evidence/README.md) |
| 프론트엔드·RAG 인계 설계 | [프론트엔드 기획](Step%202/handoff/frontend/FRONTEND-PLAN.md) · [UI 디자인 시스템](Step%202/handoff/frontend/UI-DESIGN-SYSTEM.md) · [구현 계획](Step%202/handoff/frontend/FRONTEND-IMP-PLAN.md) · [API 연동](Step%202/handoff/frontend/API-INTEGRATION.md) · [1차 코드 리뷰](Step%202/handoff/frontend/REVIEW_1122_codex.md) · [RAG 설계안](Step%202/handoff/rag-design/%EB%86%80%EB%8B%A4%EA%B0%80%28NOLDAGA%29%20RAG%20%EC%8B%9C%EC%8A%A4%ED%85%9C%20%EC%84%A4%EA%B3%84%EC%95%88.md) · [RAG 지식베이스](Step%202/handoff/rag-design/%EB%86%80%EB%8B%A4%EA%B0%80%28NOLDAGA%29%20RAG%20%EC%A7%80%EC%8B%9D%EB%B2%A0%EC%9D%B4%EC%8A%A4%20%EA%B5%AC%EC%84%B1%EC%95%88.md) |
| Agent·복구·보안 | [Step 3 단일 Agent](Step%203/README.md) · [Step 4 멀티 에이전트·Auto-Healing·보안](Step%204/README.md) |
| 수용 테스트·결함 | [수용 테스트 설계](Step%205/놀다가_수용_테스트_설계서.md) · [결함 기록 양식](Step%205/놀다가_결함_기록_양식.md) |
| 기능별 검증 | [귀갓길 혼잡도 결과](verification/route-crowding/귀갓길_혼잡적음_최종_구현_검증결과.md) · [통합 혼잡 지도 증빙](verification/integrated-crowd-map/evidence/MENTORING-INTEGRATED-MAP-2026-12-01.md) · [Auto-Healing 검증](verification/auto-healing/README.md) |

## 기능별 검증 결과

- 귀갓길 설계: [설계](3team/귀갓길_혼잡적음_설계문서.md) · [기능 분석](3team/귀갓길_혼잡적음_기능_구현분석.md) · [4종 데이터 구현 계획](3team/귀갓길_혼잡적음_4종데이터_구현계획.md)
- 통합 혼잡 지도 (2026-12-01): [멘토링 통합 지도](verification/integrated-crowd-map/evidence/MENTORING-INTEGRATED-MAP-2026-12-01.md) · [수도권 통합 지도](verification/integrated-crowd-map/evidence/METRO-INTEGRATED-MAP-2026-12-01.md) · [도로 오버레이 검증](verification/integrated-crowd-map/evidence/MAP-OVERLAY-ROAD-VERIFY-2026-12-01.md) · [CityData 안정화](verification/integrated-crowd-map/evidence/CITYDATA-STABILITY-IMPROVEMENT-2026-12-01.md) (`verification/integrated-crowd-map/evidence/` 하위 문서 13개·이미지 15개)
- 혼잡도 v2: [정책 구현](verification/CROWD_V2_POLICY_IMPLEMENTATION_RESULT_2026-12-03.md) · [실제 관측](verification/CROWD_V2_REAL_OBSERVATION_VALIDATION_RESULT_2026-12-03.md) · [기준 시뮬레이션](verification/CROWD_V2_THRESHOLD_SIMULATION_RESULT_2026-12-03.md) · [UI·정책 최종 검증](verification/CROWD_V2_UI_POLICY_FINAL_RESULT_2026-12-03.md) · [로컬 통합](verification/LOCAL_CROWD_V2_INTEGRATION_RESULT_2026-12-03.md)
- Festival Auto-Healing: [A06 시연](verification/FESTIVAL_AUTOHEALING_A06_DEMO_RESULT_2026-12-03.md) · [최종 보고](verification/FESTIVAL_AUTOHEALING_FINAL_REPORT_2026-12-03.md)

## 프론트엔드 기준 요약 (작성 당시 2026-11-25 기준, 기존 `frontend/Doc/README.md` 통합)

- 작성 당시(2026-11-25) 기준 문서(`Docs/Step 2/handoff/frontend/`): `FRONTEND-PLAN.md`, `UI-DESIGN-SYSTEM.md`, `FRONTEND-IMP-PLAN.md`, `API-INTEGRATION.md` (11/22 1차 코드 리뷰 및 E2E 8/8 재시험 증빙: `REVIEW_1122_codex.md`)
- 작성 당시(2026-11-25) 핵심 확정 사항: 브랜드 기본색 `#F74F85`, 축제 포스터·썸네일 `1:1.414`, 지도 주변 시설 가로형 썸네일, 축제 찜·좋아요 제공, 알림·소셜 로그인 제외, Next.js App Router + TypeScript + Tailwind CSS.
- OpenAPI 스키마 사본은 `frontend/config/openapi.json`으로 이동했으며(`frontend/Doc/` 삭제), `frontend`의 `npm run gen:api`에서 참조합니다.

## 문서 관리 기준

- **설계와 검증**은 구분합니다. 설계서에는 계약과 기준을, `evidence/`에는 실행 조건·결과·원자료를 기록합니다.
- **검증 조건**에는 기준 커밋·환경과 실제 호출 또는 모의 시험 여부를 남깁니다.
- **증빙 보존**을 위해 실측 원자료·제출 자료와 적용된 DB 마이그레이션을 유지합니다. 완료된 프롬프트는 `archive/codex/`에서 찾을 수 있습니다.
- 공통·담당 문서의 경로를 바꿀 때는 담당자와 확인하고 문서 링크와 실행 경로를 함께 점검합니다. [협업 규칙](3team/GitHub_협업_규칙_및_디렉터리.md)
