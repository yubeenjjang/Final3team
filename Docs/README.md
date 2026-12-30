# 놀다가 문서 목차

## 실행과 유지보수

| 목적 | 문서 |
| --- | --- |
| 로컬에서 서비스 시작 | [로컬 실행](RUN-LOCAL.md) · [환경 설정](3team/환경설정_가이드.md) |
| 코드와 요청 흐름 파악 | [시스템 아키텍처](3team/시스템_아키텍처.md) · [백엔드](../backend/README.md) · [프론트엔드](../frontend/README.md) |
| 배포 구성과 운영 절차 확인 | [Docker 구성](../docker/README.md) · [AWS 구성](../infra/deployment/README.md) · [CI/CD 운영 가이드](3team/CI_CD_운영_및_수동설정_가이드.md) |
| 담당과 병합 기준 확인 | [협업 규칙](3team/GitHub_협업_규칙_및_디렉터리.md) · [에이전트 작업 지침](../AGENTS.md) |

## 단계별 제출물

| 단계 | 산출물 |
| --- | --- |
| Step 1 · 기획과 일정 | [기획서](Step%201/놀다가_기획서.md) · [WBS](Step%201/놀다가_WBS.md) |
| Step 2 · 계약과 설계 | [API](Step%202/API_설계문서.md) · [DB](Step%202/DB_스키마_설계서.md) · [실행 SQL](Step%202/db/) |
| Step 3 · 단일 Agent | [산출물과 시연 자료](Step%203/README.md) |
| Step 4 · 멀티 Agent·복구·가드레일 | [산출물과 검증 목차](Step%204/README.md) |
| Step 5 · 수용·통합 시험 | [수용 테스트 설계](Step%205/evidence/놀다가_수용_테스트_설계서.md) · [통합 테스트 결과](Step%205/놀다가_통합_테스트_결과서.md) |

## 기능별 검증 결과

- 각 단계의 `evidence/`에는 실행 결과, 실험, 설계 이력이 있습니다. 검증 범위는 기록에 명시된 커밋과 환경을 기준으로 읽습니다.
- [Step 2 인수인계](Step%202/handoff/)는 당시 결정과 제안입니다. 현재 경로는 시스템 아키텍처와 각 구성요소 README를 기준으로 확인합니다.
- [기능별 검증 자료](verification/)에서 기능별 시험 결과를 확인합니다.
- [기존 지도 대비 귀갓길 혼잡 추천 비교 검증 (2026-12-30)](verification/route-crowding/evidence/final/20261230_기존지도_귀갓길_비교검증.md)에서 12/21 실측·12/30 동률·45분 경계 모의 검증 결과를 확인합니다.

## README 이미지

[README 이미지 저장 위치](assets/)에서 새 이미지의 저장과 연결 방법을 확인합니다.
