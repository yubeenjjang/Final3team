# Step 4 — 멀티 에이전트·Auto-Healing·보안 검증 증빙

## 증빙 목차

### [agent](agent/)

멀티 에이전트 설계와 통합 증빙입니다.

- [agent-integration](agent/agent-integration/) — Supervisor와 Agent 실행·저장 계약 및 통합 검증
- [design-history](agent/design-history/) — W44 협업 계약 초안과 설계 이력

### [auto-healing](auto-healing/)

장애 감지·진단·복구와 워커 검증 증빙입니다.

- [diagnosis-recovery](auto-healing/diagnosis-recovery/) — 장애 진단 근거, 복구 정책과 실측 비교
- [healing-history](auto-healing/healing-history/) — 구현 결과서 보완과 제출 이력
- [healing-integration](auto-healing/healing-integration/) — W49·W50 정책·DB·Redis 통합 검증과 원복
- [healing-worker](auto-healing/healing-worker/) — 워커 재현, 연속 관측, 최종 인계와 격리 DB 재실행
- [w51](auto-healing/w51/) — 자연 종료 및 B0·B1·A1 비교 시험과 원자료

### [rag-mcp](rag-mcp/)

문서 검색과 도구 연결 검증 증빙입니다.

- [rag](rag-mcp/rag/) — 승인 문서 검색, 출처 표시 및 RAG 평가
- [mcp](rag-mcp/mcp/) — HTTP 비교, 도구 연결, 큐와 분리 워커 검증

### [guardrails](guardrails/)

AI 보안 가드레일과 운영 제한 검증 증빙입니다.

- [design-history](guardrails/design-history/) — 최종 정리 전 가드레일 설계서 v0.7.30 전문(시험 경과·변경 이력)
- [jbb](guardrails/jbb/) — JBB 시험과 지시문 검증
- [prod_lockdown](guardrails/prod_lockdown/) — 운영 환경 제한 설정과 검증 결과
- [w72_model_regression](guardrails/w72_model_regression/) — W72 실제 모델 회귀 시험
- [w72_sec05_sec08](guardrails/w72_sec05_sec08/) — SEC-05 워커 제출과 SEC-08 축제 전환 검증
- [worker_readonly](guardrails/worker_readonly/) — 워커 읽기 전용 권한 확인

### [submission](submission/)

제출 요구사항과 데이터·증빙 패키지입니다.

- [data_submission](submission/data_submission/) — 제출 요구사항 대조와 JBB·Loghub 제출 패키지

## 주요 문서

| 주제 | 주요 문서 |
| --- | --- |
| 멀티 에이전트 협업 | [협업 아키텍처 설계](../멀티_에이전트_협업_아키텍처_설계서.md) · [Supervisor 분리 워커 검증](agent/agent-integration/MA-01_separate_worker_2026-12-15.md) · [Agent 실행·저장 계약 검증](agent/agent-integration/Agent_backend_contract_2026-12-15.md) |
| Auto-Healing | [검증 목차](../../verification/auto-healing/README.md) · [구현 결과서](../Auto-Healing_구현_결과서.md) · [Worker 격리 환경 재현](auto-healing/healing-worker/Healing_Worker_dd6a666_재현.md) · [실제 경과 시간 제어 시험](auto-healing/healing-worker/Healing_Worker_실제시간_검증.md) |
| W51 비교 시험 | [시험 개요](auto-healing/w51/README.md) · [B0/B1/A1 비교 기록과 원자료](auto-healing/w51/b1/README.md) |
| RAG·출처 검증 | [실제 검색 시험](rag-mcp/rag/MA-05_RAG_live_retrieval_2026-12-14.md) · [승인 문서 A06 연결](rag-mcp/rag/MA-05_approved_DB_A06_2026-12-14.md) · [평가 도구 보완](rag-mcp/rag/RAG_평가도구_DB20_보완_검증기록_2026-12-15.md) |
| 보안 가드레일 | [가드레일 설계서](../놀다가_AI_보안_가드레일_설계서.md) · [JBB 시험 기록](guardrails/jbb/README.md) |
| 제출 증빙 | [제출 요건과 기존 증빙 대조](submission/data_submission/제출요건_기존증빙_대조.md) · [JBB 제출 패키지](submission/data_submission/jbb_package/README.md) · [Loghub 제출 패키지](submission/data_submission/loghub_package/README.md) · [Auto-Healing 1차 제출 안내](auto-healing/healing-history/Auto-Healing_1차제출_전달안내.md) |

시험 환경과 측정 기준은 각 보고서에 기록합니다. W51 원자료와 JBB·Loghub 제출 증빙은 각 패키지의 목차와 경로를 따릅니다.

[워커 어댑터 최종 인계와 재실행 안내](auto-healing/healing-worker/Healing_Worker_어댑터_최종인계.md)
