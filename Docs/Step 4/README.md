# Step 4 — 멀티 에이전트·Auto-Healing·보안

에이전트 간 역할과 실행 권한, 장애 감지부터 재검증·원복까지의 흐름, AI 보안 가드레일을 정리합니다.

| 구분 | 핵심 문서 |
| --- | --- |
| 멀티 에이전트 | [협업 아키텍처 설계서](멀티_에이전트_협업_아키텍처_설계서.md) · [Agent 저장·제출 계약 검증](evidence/agent/agent-integration/Agent_backend_contract_2026-12-15.md) |
| Auto-Healing | [구현 결과서](Auto-Healing_구현_결과서.md) · [W48 복구 정책](evidence/auto-healing/healing-history/W48_복구정책_v1.md) · [기능별 검증 목차](../verification/auto-healing/README.md) |
| AI 보안 | [AI 보안 가드레일 설계서](놀다가_AI_보안_가드레일_설계서.md) · [JBB 시험 기록](evidence/guardrails/jbb/README.md) |

## 실측과 제출 증빙

| 자료 | 링크 |
| --- | --- |
| W51 실측 | [시험 개요](evidence/auto-healing/w51/README.md) · [B0/B1/A1 비교 기록과 원자료](evidence/auto-healing/w51/b1/README.md) |
| Healing Worker | [격리 환경 재현](evidence/auto-healing/healing-worker/Healing_Worker_dd6a666_재현.md) · [실제 경과 시간 제어 시험](evidence/auto-healing/healing-worker/Healing_Worker_실제시간_검증.md) |
| 제출 패키지 | [JBB](evidence/submission/data_submission/jbb_package/README.md) · [Loghub](evidence/submission/data_submission/loghub_package/README.md) · [Auto-Healing 1차 제출 안내](evidence/auto-healing/healing-history/Auto-Healing_1차제출_전달안내.md) |

[Step 4 증빙 전체 목차](evidence/README.md) · [전체 문서 안내](../README.md)

## 검증 주제별 경로

- [Agent·Festival 통합·화면·회귀](evidence/agent/agent-integration/)
- [W49·W50과 Healing 단계별 통합](evidence/auto-healing/healing-integration/)
- [Healing 워커·모델 설정](evidence/auto-healing/healing-worker/)
- [Auto-Healing 보완·제출 이력](evidence/auto-healing/healing-history/)
- [W51 자연 종료](evidence/auto-healing/w51/)
- [MCP](evidence/rag-mcp/mcp/)
- [RAG](evidence/rag-mcp/rag/)
- [JBB](evidence/guardrails/jbb/)
