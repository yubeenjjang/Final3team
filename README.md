# 오늘, 여기서 놀다가!
**축제도, 즐길 거리도, 안전한 귀가까지 한 번에!**

![놀다가 축제 배너](Docs/assets/noldaga-banner.gif)

[놀다가 서비스 바로가기](https://noldaga.43-203-242-210.sslip.io/)

**수다수다 3팀** · 개발 계획 기간 2026.11.10 ~ 2027.01.06

## 목차

### 📋 프로젝트 소개

- [프로젝트 소개](#프로젝트-소개) — 서비스 개발 배경과 목적
- [서비스 흐름](#서비스-흐름) — 축제 탐색부터 귀갓길까지 이어지는 이용 과정
- [주요 기능](#주요-기능) — 다섯 가지 핵심 기능과 시연
- [개발 결과와 검증](#개발-결과와-검증) — 구현 성과와 검증 기록
- [놀다가가 지키는 것](#놀다가가-지키는-것) — AI 안전과 신뢰성 원칙
- [시스템 아키텍처](#시스템-아키텍처) — 요청·데이터 처리와 배포 흐름
- [멀티 에이전트 아키텍처](#멀티-에이전트-아키텍처) — 다섯 에이전트의 협업과 장애 자동 복구
- [기술 스택](#기술-스택) — 개발에 사용한 기술과 도구
- [팀원](#팀원) — 수다수다 3팀과 담당 역할

### 🛠️ 개발자 가이드

- [로컬 실행](#로컬-실행) — 환경 설정과 Docker 실행 방법
- [프로젝트 문서](#프로젝트-문서) — 기획·설계·API·DB·검증 문서

## 프로젝트 소개

축제 정보와 현장 혼잡, 귀가 교통편이 흩어져 있어 방문 전후로 여러 서비스를 오가야 했습니다. 놀다가(NOLDAGA)는 전국 축제 탐색부터 동행과 귀갓길 선택까지 한곳에 모읍니다. 귀가 경로는 확인된 혼잡 근거를 보여 주고, 비교가 어려우면 추천을 보류한 이유를 안내합니다. [기획과 개발 일정](Docs/Step%201/놀다가_WBS.md)

## 서비스 흐름

1. 홈에서 축제를 검색하거나 취향에 맞는 추천을 살펴봅니다.
2. 상세와 지도에서 일정·위치·현장 정보를 확인하고, 필요하면 챗봇에 묻거나 동행을 구합니다.
3. 귀가할 때 교통수단별 경로와 소요 시간, 확인된 혼잡 근거를 비교해 경로를 선택합니다.

## 주요 기능

### 1. 축제 탐색·상세 / 2. 맞춤 추천

전국 축제를 검색하고 상세 화면에서 일정·위치·현장 정보를 확인합니다. 축제 목록은 한국관광공사 TourAPI를 기반으로 구성합니다. 관심과 취향에 따라 다섯 유형의 맞춤 축제를 추천합니다.

| 축제 탐색 | 맞춤형 추천 |
| :---: | :---: |
| <img src="Docs/assets/main-page.webp" alt="놀다가 홈과 인기 축제 목록" width="300"> | <img src="Docs/assets/ai-recommendation.webp" alt="취향에 맞는 축제 추천 화면" width="300"> |

### 3. 동행 모집과 채팅

함께 갈 사람을 모집하고, 친구와 실시간 채팅으로 방문을 계획합니다.

<img src="Docs/assets/companion.webp" alt="동행 모집 목록과 참여 신청 화면" width="300">

### 4. AI 챗봇

축제 정보와 현장 안내를 대화로 확인하고, 귀가 요청에 필요한 정보를 챗봇과 함께 확인합니다.

<img src="Docs/assets/ai-chatbot.webp" alt="AI 챗봇의 축제 추천 화면" width="300">

### 5. 통합 혼잡 지도 / 6. AI 안심 귀가

| 통합 혼잡 지도 | AI 안심 귀가 |
| :---: | :---: |
| <img src="Docs/assets/crowd-map.gif" alt="축제 주변 혼잡 구역과 교통시설을 확인하는 시연" width="300"> | <img src="Docs/assets/safe-route.gif" alt="귀가 경로 후보와 소요 시간을 비교하는 시연" width="300"> |

- **통합 혼잡 지도**는 서울 실시간 도시데이터의 공식 관측 구역에 연결된 축제의 인파와 공급원이 지원하는 도로 소통·돌발 정보를 표시합니다. 미지원·지연 상태도 안내합니다.
- **AI 안심 귀가**는 축제 가까이의 정류장·역부터 찾고, 실제 승하차 시설과 축제 쪽 도보 연결을 검증합니다. 서로 다른 시설·관측 구역의 최신 인파를 우선 비교합니다. 공식 관측이 ‘여유’인 단일 시설이나 혼잡 구역을 피해 가는 도보 경로도 조건을 충족하면 추천할 수 있습니다. 과거 보행·지하철 차내 통계를 활용한 결과는 추정으로 표시합니다.
- **추천 보류**는 연결이나 관측 근거가 부족하거나, 겹치는 관측 구역·동률·근거 충돌 등을 다른 유효한 근거로 해소할 수 없을 때 적용합니다. 최단 경로 대비 15분 또는 30%를 초과하는 우회는 혼잡 추천 후보에서 제외합니다. 보류 시 기본 경로를 볼 수 있습니다.
- **경로 공급원**은 공개 배포 시험에서 TMAP 대중교통을 확인했습니다. 실제 경로 모드는 조건에 따라 카카오 대중교통으로 전환하며 차량 경로·접근 도보 보강은 수단과 설정에 따라 사용합니다. [혼잡 추천 운영 가이드](Docs/3team/귀갓길_혼잡_추천_배포_및_운영_가이드.md)

### 7. 멀티 에이전트 Auto-Healing

장애를 감지하면 진단·복구 에이전트가 조치를 제안하고, 워커가 정책이 허용한 조치를 실행한 뒤 회복 여부를 재검증합니다. [복구 흐름과 격리 시연](#멀티-에이전트-아키텍처)

## 개발 결과와 검증

| 검증 항목 | 확인한 결과 |
| --- | --- |
| 시설 우선 귀가 추천 | 카카오 대중교통·도보와 서울 도시데이터를 사용한 표본에서 혼잡 우위 귀가 추천 1건과 방문 추천 보류 1건을 확인했습니다. [실측 원본](Docs/verification/route-crowding/evidence/v2/NEARBY_CROWD_STEP07_B_RESULT.md) |
| F-1 Auto-Healing | AWS 격리 환경에서 시험 API에 DB 응답 지연을 주입하고 AI·TMAP 호출 없이 복구 재검증까지 **21초에 완주(1회)**했습니다. 별도 강제 중단 시험에서 지연 해제를 확인했습니다. 운영 MTTR은 산출하지 않았습니다. [F-1 결과서](Docs/Step%204/Auto-Healing_구현_결과서.md) |
| 통합 검증 | 공개 서버에서 귀가·동행·채팅을 점검했습니다. 후속 격리 환경에서 챗봇의 대화·권한·중복 처리 자동 시험 53건이 통과했습니다. [공개 서버 기능 점검](Docs/Step%205/evidence/w70/README.md) · [격리 검증과 남은 결함](Docs/Step%205/evidence/w72/README.md) |

[AWS 공개 배포 점검 기록](Docs/Step%205/evidence/w71/README.md)

## 놀다가가 지키는 것

1. 긴급 상황에는 고정 신고 안내를 먼저 제공합니다.
2. 실시간 정보는 조회 근거를 확인하고, 문서 답변에는 승인 자료와 등록 출처를 사용합니다.
3. 경로 조회 권한과 복구 조치의 허용 범위는 서버에서 검증합니다.

[AI 보안 가드레일 설계](Docs/Step%204/놀다가_AI_보안_가드레일_설계서.md)

## 시스템 아키텍처

<img src="Docs/assets/noldaga-system-architecture.webp" alt="놀다가 시스템 구성과 요청·데이터·배포 흐름" width="100%">

AWS에서 Caddy가 HTTPS 요청을 받아 Next.js와 FastAPI에 전달합니다. PostgreSQL은 서비스 데이터와 에이전트 작업 큐를, Redis는 캐시와 실행 상태를 지원합니다. Scheduler는 TourAPI 수집·추천 유형 갱신·데이터 정리를 실행합니다. 서울시 문화행사 보강 수집은 별도 옵션으로 구현됐으며 검증 기록에서는 꺼져 있습니다. 그림의 F-1은 격리 시험 구성이고 로컬 Healing Worker는 선택 프로필입니다. [시스템 설계](Docs/3team/시스템_아키텍처.md) · [CI/CD 운영](Docs/3team/CI_CD_운영_및_수동설정_가이드.md)

## 멀티 에이전트 아키텍처

<img src="Docs/assets/noldaga-multi-agent-simple.webp" alt="사용자 요청 처리와 장애 복구의 멀티 에이전트 흐름" width="100%">

- **Festival · Supervisor · Route** — 일반 축제 질문은 Festival Agent가 조회해 답합니다. 귀가 의도가 확인되면 Supervisor가 축제·목적지 정보를 확인하고 필요할 때 Route Agent로 연결합니다.
- **Diagnosis · Recovery** — 장애를 진단하고 복구 조치를 제안합니다. 워커는 정책이 허용한 조치만 실행한 뒤 결과를 재검증합니다.
- **MCP(도구 연결 프로토콜)**는 Festival의 읽기 전용 조회 도구에 선택 적용할 수 있습니다. 공개 운영 확인 기록에서는 MCP를 끄고 기존 HTTP 경로를 사용했습니다. **RAG(검색 증강 생성)**는 승인 문서 검색과 출처 표시를 구현했으며, 운영 검증 기록상 재개 조건 확인까지 비활성 상태입니다. [멀티 에이전트 설계](Docs/Step%204/멀티_에이전트_협업_아키텍처_설계서.md) · [운영 상태와 검증 기록](Docs/Step%204/Auto-Healing_구현_결과서.md)

<details>
<summary>Auto-Healing F-1 격리 시험 시연 보기</summary>

<img src="Docs/assets/auto-healing.gif" alt="격리 환경에서 DB 응답 지연을 주입하고 복구를 확인하는 관리자 화면" width="100%">

</details>

## 기술 스택

| 분류 | 기술 |
| --- | --- |
| Frontend | ![Next.js](https://img.shields.io/badge/Next.js-000000?style=for-the-badge&logo=nextdotjs&logoColor=white) ![React](https://img.shields.io/badge/React-61DAFB?style=for-the-badge&logo=react&logoColor=000000) ![TypeScript](https://img.shields.io/badge/TypeScript-3178C6?style=for-the-badge&logo=typescript&logoColor=white) ![Tailwind CSS](https://img.shields.io/badge/Tailwind%20CSS-06B6D4?style=for-the-badge&logo=tailwindcss&logoColor=0F172A) ![Leaflet](https://img.shields.io/badge/Leaflet-199900?style=for-the-badge&logo=leaflet&logoColor=white) |
| Backend | ![Python](https://img.shields.io/badge/Python-3776AB?style=for-the-badge&logo=python&logoColor=white) ![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=for-the-badge&logo=fastapi&logoColor=white) |
| AI · Agent | ![LangGraph](https://img.shields.io/badge/LangGraph-1C3C3C?style=for-the-badge&logo=langgraph&logoColor=white) ![OpenAI](https://img.shields.io/badge/OpenAI-000000?style=for-the-badge) |
| Database | ![PostgreSQL](https://img.shields.io/badge/PostgreSQL-4169E1?style=for-the-badge&logo=postgresql&logoColor=white) ![pgvector](https://img.shields.io/badge/pgvector-336791?style=for-the-badge) ![Redis](https://img.shields.io/badge/Redis-FF4438?style=for-the-badge&logo=redis&logoColor=230000) |
| Infrastructure | ![AWS EC2](https://img.shields.io/badge/AWS%20EC2-FF9900?style=for-the-badge) ![AWS SSM](https://img.shields.io/badge/AWS%20SSM-232F3E?style=for-the-badge) ![Docker Compose](https://img.shields.io/badge/Docker%20Compose-2496ED?style=for-the-badge&logo=docker&logoColor=0B1521) ![Caddy](https://img.shields.io/badge/Caddy-1F88C0?style=for-the-badge&logo=caddy&logoColor=white) |
| CI/CD | ![GitHub Actions](https://img.shields.io/badge/GitHub%20Actions-2088FF?style=for-the-badge&logo=githubactions&logoColor=0B1521) |

## 팀원

| 팀원 | 담당 역할 |
| --- | --- |
| 신유빈 | 팀장, 인프라·배포, 백엔드, Auto-Healing |
| 정예진 | PM·기획, 프런트엔드 |
| 권오현 | 백엔드 API, DB 설계·인증 |
| 한다영 | Agent, RAG, 축제 데이터 수집 |
| 한태경 | QA·보안, 통합·복구 시험, 인프라 검증 |

## 로컬 실행

Ubuntu 또는 WSL2 Ubuntu에서 Docker Compose를 준비하고 저장소를 홈 디렉터리 아래에 받아 실행합니다.

1. 저장소를 클론하고 이동합니다.

   ```bash
   git clone https://github.com/yubeenjjang/Final3team.git ~/Final3team
   cd ~/Final3team
   ```

2. 루트 환경설정 파일을 복사합니다.

   ```bash
   cp .env.example .env
   ```

3. 저장소 루트의 `.env`에 개발용 값을 설정합니다. 공급원·필수 변수는 [로컬 실행 가이드](Docs/RUN-LOCAL.md)에서 확인할 수 있습니다. (혼잡 기능용 공개 원본 데이터 25개는 [data-v2026.12.30-r4 릴리스](https://github.com/yubeenjjang/Final3team/releases/tag/data-v2026.12.30-r4)에서 받아 배치하며, 실시간 관측·경로에는 별도 외부 API 키가 필요합니다.)
4. Docker 서비스를 실행하고 브라우저에서 `http://localhost:3000`을 엽니다.

   ```bash
   ./docker/start.sh
   ```

## 프로젝트 문서

- **기획·설계** [전체 문서 목차](Docs/README.md) · [기획서](Docs/Step%201/놀다가_기획서.md) · [API 설계](Docs/Step%202/API_설계문서.md) · [DB 설계](Docs/Step%202/DB_스키마_설계서.md)
- **검증·배포** [API·DB 검증 목차](Docs/Step%202/evidence/README.md) · [수용 테스트 설계](Docs/Step%205/evidence/놀다가_수용_테스트_설계서.md) · [Docker 배포 구성](Docs/3team/Docker_배포_구성.md)
