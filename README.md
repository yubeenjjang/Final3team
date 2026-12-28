# 놀다가 NOLDAGA

전국 축제를 탐색하고 현장 정보와 귀갓길 선택을 돕는 팀 프로젝트입니다. 축제·교통·혼잡 데이터를 연결하고, 근거가 부족한 추천은 보류하도록 설계했습니다.

![Python](https://img.shields.io/badge/Python-3.14-3776AB) ![FastAPI](https://img.shields.io/badge/FastAPI-Backend-009688) ![Next.js](https://img.shields.io/badge/Next.js-Frontend-000000) ![PostgreSQL](https://img.shields.io/badge/PostgreSQL-17-4169E1) ![Redis](https://img.shields.io/badge/Redis-7-DC382D) ![Docker](https://img.shields.io/badge/Docker-Compose-2496ED)

**계획 기간:** 2026-11-10 ~ 2027-01-06 · **팀:** 수다수다 3팀, 5명 · **상태:** 통합 개발·검증 진행 중

## 핵심 기능

- 축제 검색·상세·지도, 현장 혼잡·날씨·교통 정보
- 방문·귀가 경로와 5유형 추천
- 동행·친구·채팅 및 축제 정보 AI 챗봇
- 장애 관측·진단·복구·재검증을 위한 Auto-Healing 경로

## 기술 스택

- **화면:** Next.js, React, TypeScript
- **API·데이터:** Python, FastAPI, PostgreSQL, pgvector, Redis
- **실행·연동:** Docker Compose, AI Agent, 공공데이터·지도·경로 API

## 시스템 아키텍처

```mermaid
flowchart LR
    U[사용자 · 관리자] --> WEB[Next.js 화면]
    WEB --> API[FastAPI API]
    API --> DB[(PostgreSQL · pgvector)]
    API --> REDIS[(Redis)]
    API --> PROV[축제 · 지도/경로 · 서울시 · 공공데이터 API]
    API --> AW[Agent Worker]
    AW --> DB
    AW --> REDIS
    HW[Healing Worker · 선택 프로필] --> DB
    HW --> REDIS
    SCH[Scheduler] --> DB
```

Docker Compose의 기본 구성은 DB·Redis, API·Web, Agent Worker·Scheduler 및 준비용 마이그레이션 작업입니다. Healing Worker는 `healing` 선택 프로필에 정의돼 있습니다. 상세 흐름은 [시스템 아키텍처](Docs/3team/시스템_아키텍처.md)와 [Docker 구성](docker/README.md)을 참고하세요.

## 주요 기술 구현

| 영역 | 구현과 데이터 흐름 |
| --- | --- |
| 데이터 파이프라인 | 축제·시설·교통 원천을 수집하고 형식·식별자·좌표를 정규화해 DB와 API에 연결합니다. 출처와 관측 시각을 함께 관리합니다. |
| 혼잡도 분석 | 경로와 서울시 관측 구역을 연결해 보행·역 주변 혼잡 근거를 비교합니다. 관측이 부족하거나 경로 연결이 불확실하면 추천을 보류합니다. |
| 멀티 에이전트 | 축제 정보·경로·진단 역할과 도구 호출 경계를 나누고, API와 작업 워커가 실행 상태를 연계합니다. |
| Auto-Healing | 장애 관측과 정책 판단, Worker의 선점·멱등 처리, 복구 실행·재검증·원복을 단계별로 분리합니다. |

## 실제 데이터 출처와 지원 범위

| 기능 | 데이터 출처 | 지원 범위 |
| --- | --- | --- |
| 축제 목록·상세 | 한국관광공사 TourAPI, 서울시 문화행사 정보 | 전국 축제는 TourAPI 수집 자료를 기반으로 제공합니다. 서울시 자료는 일치가 확인된 축제에 보완 적용합니다. |
| 지도·길찾기 | 카카오맵, TMAP 대중교통, 카카오모빌리티 자동차 경로 | 지도와 경로는 공급원이 응답하는 지역·수단에서 이용할 수 있습니다. 차량 경로와 대중교통 경로의 제공 범위는 다릅니다. |
| 인파·도로·교통 돌발 | 서울 실시간 도시데이터, 서울 TOPIS 및 교통 돌발 공급원 | 인파는 서울 공식 관측 구역에 연결된 축제에서 제공하며, 도로 소통·돌발은 공급원별 지원 구간에서 별도로 표시합니다. 서울 밖이나 미매핑 구역은 미지원 안내를 표시합니다. |
| 날씨·주변 시설 | 기상청, 공공시설 위치 자료, 카카오 장소 검색 보완 | 날씨는 조회 가능한 축제 위치의 관측·예보를 표시합니다. 주변 시설은 확인된 위치와 자료 범위에 따라 제공하며, 위치 자료만으로 영업·운영 여부를 판단하지 않습니다. |
| 혼잡 적은 귀갓길 | 경로 공급원의 후보와 매칭된 혼잡 관측 | 검증된 관측과 경로 구간 매칭이 충분할 때 후보를 비교합니다. 근거가 부족하면 빠른 경로 순서를 유지합니다. |

로컬 기본 설정의 모의 응답과 실제 공급원 응답은 구분됩니다. 실자료 화면은 확인 가능한 출처와 관측 시각을 기준으로 해석합니다. [로컬 설정](Docs/RUN-LOCAL.md) · [실자료 및 수용 시험 범위](Docs/Step%205/evidence/w70/README.md)

## 팀 역할

| 담당 | 역할 | 세부 담당 |
| --- | --- | --- |
| 정예진 | PM·기획 및 프론트엔드 | 기획·요구사항·WBS 정합화, 반응형 웹 공통 UI, 축제·지도·경로·추천·계정·커뮤니티·챗봇·관리자 화면 |
| 한다영 | 에이전트 / 품질 | W98 전국 축제 원본 호출·정리, BFCL·Agent 협업 |
| 권오현 | 백엔드 / 에이전트 | W11 API·W15 ERD·M02 설계서 취합·제출, 실호출 원본 검토, 자체 JWT 인증·신규 API/DB |
| 한태경 | 품질·인프라 지원 | W10 길찾기(TMAP·카카오맵) 실호출·후속 연동 검증, W16 보존/삭제 정책, 장애 주입·재시험·QA |
| 신유빈 | 인프라 / 백엔드·팀장 | API·DB 최종 기술 검토, VM·Docker Compose 배포, 부하 계측·자동 복구, WBS 관리 |

## 로컬 실행

Ubuntu 또는 WSL2 Ubuntu에서 저장소를 홈 디렉터리 아래에 두고 Docker Compose를 준비합니다.

```bash
cp .env.example .env
./docker/start.sh
```

화면: `http://localhost:3000` · API 상태: `http://127.0.0.1:8000/api/v1/health`. 키가 필요한 공급자, 시험용 DB 복원과 안전한 종료 방법은 [로컬 실행 가이드](Docs/RUN-LOCAL.md)를 확인하세요. `.env`와 실제 사용자 데이터는 Git에 올리지 않습니다.

## 문서

- [전체 문서 목차](Docs/README.md)
- [기획서](Docs/Step%201/놀다가_기획서.md) · [WBS](Docs/Step%201/놀다가_WBS.md)
- [API 설계](Docs/Step%202/API_설계문서.md) · [DB 설계](Docs/Step%202/DB_스키마_설계서.md)
- [API 구현·검증](Docs/Step%202/evidence/api-db/API_구현_검증기록.md) · [DB 구현·검증](Docs/Step%202/evidence/api-db/DB_구현_검증기록.md)
- [귀갓길 혼잡도 구현·검증](Docs/verification/route-crowding/귀갓길_혼잡적음_최종_구현_검증결과.md) · [Auto-Healing 검증 목차](Docs/verification/auto-healing/README.md)
- [귀갓길 혼잡 설계](Docs/3team/귀갓길_혼잡적음_설계문서.md) · [혼잡도 검증 결과 모음](Docs/README.md#기능별-검증-결과)
- [로컬 실행](Docs/RUN-LOCAL.md) · [Docker 구성](docker/README.md) · [협업 규칙](Docs/3team/GitHub_협업_규칙_및_디렉터리.md)
