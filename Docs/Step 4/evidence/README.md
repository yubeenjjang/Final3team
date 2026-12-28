# Step 4 — 멀티 에이전트·Auto-Healing·보안 검증 증빙

| 하위 폴더 | 내용 |
| --- | --- |
| [agent-integration](agent-integration/) | Supervisor, Agent 실행·저장, A19 인계 및 공지 검증 |
| [diagnosis-recovery](diagnosis-recovery/) | 진단 근거, 모델 판단, 복구 정책 연결 및 실측 비교 |
| [healing-worker](healing-worker/) | 워커 재현, 연속 관측, 사용량 및 후속 검증 |
| [rag](rag/) | 검색, 출처, 승인 문서 연결과 평가 기록 |
| [healing-integration](healing-integration/) | W49·W50 단계별 통합, 정책·DB·Redis 검증 및 원복 |
| [healing-history](healing-history/) | 이전 결과서, 피드백 보완 및 제출 이력 |
| [w51](w51/) | 자연 종료 및 B0·B1·A1 원자료 |
| [mcp](mcp/) | HTTP 비교, 도구 연결, 큐·별도 워커 검증 및 [MCP·RAG 교차 검증](mcp/MCP_RAG_안정화_검증_2026-12-18.md) |
| [jbb](jbb/) | JBB 실행 기록과 지시문 변경 검증 |
| [design-history](design-history/) | W44 협업 계약 초안 |

| 주제 | 주요 문서 |
| --- | --- |
| 멀티 에이전트 협업 | [협업 아키텍처 설계](../멀티_에이전트_협업_아키텍처_설계서.md) · [Supervisor 분리 워커 검증](agent-integration/MA-01_separate_worker_2026-12-15.md) · [Agent 실행·저장 계약 검증](agent-integration/Agent_backend_contract_2026-12-15.md) |
| Auto-Healing | [검증 목차](../../verification/auto-healing/README.md) · [구현 결과서](../Auto-Healing_구현_결과서.md) · [Worker 격리 환경 재현](healing-worker/Healing_Worker_dd6a666_재현.md) · [실제 경과 시간 제어 시험](healing-worker/Healing_Worker_실제시간_검증.md) |
| W51 비교 시험 | [시험 개요](w51/README.md) · [B0/B1/A1 비교 기록과 원자료](w51/b1/README.md) |
| RAG·출처 검증 | [실제 검색 시험](rag/MA-05_RAG_live_retrieval_2026-12-14.md) · [승인 문서 A06 연결](rag/MA-05_approved_DB_A06_2026-12-14.md) · [평가 도구 보완](rag/RAG_평가도구_DB20_보완_검증기록_2026-12-15.md) |
| 보안 가드레일 | [가드레일 설계서](../놀다가_AI_보안_가드레일_설계서.md) · [JBB 시험 기록](jbb/README.md) |
| 제출 증빙 | [제출 요건과 기존 증빙 대조](data_submission/제출요건_기존증빙_대조.md) · [JBB 제출 패키지](data_submission/jbb_package/README.md) · [Loghub 제출 패키지](data_submission/loghub_package/README.md) · [Auto-Healing 1차 제출 안내](healing-history/Auto-Healing_1차제출_전달안내.md) |

시험 환경과 측정 기준은 각 보고서에 기록합니다. W51 원자료와 JBB·Loghub 제출 증빙은 각 패키지의 목차와 경로를 따릅니다.

[워커 어댑터 최종 인계와 재실행 안내](Healing_Worker_어댑터_최종인계.md)
