# 놀다가 디렉터리 및 GitHub 협업 규칙

프론트엔드는 Next.js App Router와 TypeScript를 사용합니다. 코드 위치와 실행 방법은 각 구성요소 README를 참고하고, 담당과 병합 절차는 아래 기준을 따릅니다.

## 1. 개인 브랜치에서 작업

1. 팀원은 최신 `main`을 반영한 개인 브랜치에서 작업한다.
2. 로컬에서 실행·시험한 변경만 개인 브랜치에 커밋한다. `main` 직접 push는 금지한다.
3. 신유빈이 `main` 병합 완료를 알리면, 팀원은 진행 중인 변경을 먼저 커밋하고 최신 `main`을 자기 브랜치에 반영한다.
4. 커밋 메시지는 `[feat]`, `[fix]`, `[docs]`처럼 간단한 말머리와 작업 내용을 적는다.

## 2. 사람별 주 작업 공간

| 팀원 | 담당 영역 |
|---|---|
| 정예진 | 프론트 계정·추천·커뮤니티·공통 파일 및 축제·경로·AI·운영 화면 |
| 권오현 | 백엔드 주요 API·실시간 연결 |
| 한다영 | Agent·RAG·축제 원본 수집 |
| 신유빈 | 인프라 구축·시설/운영 API·내부 복구 |
| 한태경 | 통합·부하·장애 시험·인프라 기동 검증 |

### 상세 폴더 경로

#### 정예진

- `frontend/src/features/accounts/`
- `frontend/src/features/festivals/recommendations/`
- `frontend/src/features/community/`
- 위 기능에 해당하는 `frontend/src/app/` 화면
- `frontend/src/components/`, `frontend/src/lib/` 공통 파일 취합

#### 정예진 (축제·경로·AI·운영 화면)

- `frontend/src/features/festivals/explore/`, `detail/`, `live-info/`
- `frontend/src/features/routes/`, `assistant/`, `admin/operations/`
- 위 기능에 해당하는 `frontend/src/app/` 화면

#### 권오현

- `backend/api/routers/festivals/catalog.py`, `info.py`
- `backend/api/routers/routes/`, `accounts/`, `community/`, `assistant/`
- `backend/api/routers/admin/festival_review.py`
- `backend/api/providers/tmap.py`, `kakao.py`
- `backend/api/realtime/chat_socket.py`, `job_events.py`

#### 한다영

- `backend/agents/`
- `backend/api/providers/tourapi.py`
- `backend/api/ingestion/` 중 축제 원본 수집 코드

#### 신유빈

- `backend/api/routers/festivals/recommendations.py`, `facilities.py`, `data_sources.py`
- `backend/api/routers/admin/operations.py`, `ingestion.py`
- `backend/api/healing/`, `backend/shared/`
- `infra/`, `docker/`, GitHub Actions 주 담당

#### 한태경

- `backend/tests/integration/`, `load/`, `healing/`와 실시간 API 시험
- `infra/` 설정·기동·검증 지원

`backend/api/schemas/`, `backend/api/services/`, `backend/api/repositories/`에서는 각자 맡은 router 기능에 해당하는 파일을 함께 담당한다. 프론트도 자신이 맡은 `features/` 기능에 대응하는 `app/` 화면을 담당한다.


## 3. 함께 쓰는 파일

- 프론트 공통 레이아웃·컴포넌트·API 연결 파일은 **정예진**이 취합한다.
- `backend/api/main.py`는 **권오현**, `backend/shared/`의 공통 설정·DB 연결은 **신유빈**, `backend/agents/graph.py`·`state.py`는 **한다영**이 취합한다.
- `backend/api/realtime/chat_socket.py`는 **권오현**이 채팅 WebSocket을 구현한다. `backend/api/realtime/job_events.py`는 **권오현**이 API의 진행 이벤트 중계를 맡고, **한다영**이 `backend/agents/events.py`의 이벤트 발행을 맡는다. Redis 연결·공통 설정 변경은 **신유빈**이 취합한다.
- `infra/`는 **신유빈이 주로 취합하고 한태경이 설정·기동·검증을 지원**한다.
- 다른 사람의 담당 파일을 수정해야 하면 먼저 담당자에게 알린다. 공통 파일의 구조·이름·사용 방법을 바꿀 때도 영향을 받는 팀원에게 미리 알린다.
- API 요청·응답 형식을 바꾸면 API 설계문서도 함께 수정한다.

## 4. 병합 요청

1. 개인 브랜치에는 작업 중인 코드도 올릴 수 있다.
2. `main`에 합칠 기능이 완성되면 Discord `#깃허브`에 **`[병합 요청] 브랜치명 / 작업 내용 / 실행 확인 결과 / 미완성 작업`**를 남긴다.
3. **`main` 병합은 신유빈이 진행한다. 신유빈의 작업도 병합 요청과 실행 확인 내용을 동일하게 기록한다.**
4. 같은 브랜치에 **미완성 작업이 섞여 있으면 반드시 알린다.** 신유빈과 병합 범위를 확인하기 전에는 브랜치 전체를 병합하지 않는다.
5. 병합 중 충돌이 나면 신유빈이 임의로 코드를 지우지 않고 해당 작업 담당자와 함께 해결한다.

## 5. 병합 후 확인

- 신유빈과 작업 담당자가 합쳐진 `main`에서 변경 기능이 실행되는지 확인한다.
- `main`에서 오류가 발견되면 팀 채널에 바로 알린다. 수정에 시간이 오래 걸리면 해당 병합을 되돌리고 개인 브랜치에서 고친 뒤 다시 병합을 요청한다.

## 6. 패키지·설정·DB 변경

- 백엔드 패키지를 추가·변경하면 해당 `requirements.txt`도 함께 올린다.
- 프론트 패키지를 추가·변경하면 `frontend/package.json`과 사용 중인 잠금 파일(예: `package-lock.json`)도 함께 올린다.
- 환경변수가 필요하면 `.env.example`에 **이름만** 추가하고 팀에 알린다. 실제 값은 GitHub나 공개 채팅에 올리지 않는다.
- DB 테이블·컬럼을 바꾸면 [DB 마이그레이션](../Step%202/db/)에 다음 번호의 SQL을 추가한다. 번호는 작성 전에 Discord `#일반`에 알리고 원격 브랜치에서 중복을 확인한다. 적용된 SQL은 보존한다.

## 7. GitHub에 올리지 않을 것

`.env`, API 키, 비밀번호, `node_modules/`, `.venv/`, `__pycache__/`, 임시 로그와 실제 사용자 데이터는 올리지 않는다. 외부 API 증빙에서는 키를 가리고, 저장이 제한된 카카오 경로 본문은 증빙 파일에도 넣지 않는다.

## 전체 디렉터리 구조

| 경로 | 내용 |
| --- | --- |
| [frontend/](../../frontend/README.md) | 화면 진입점, 기능 모듈, 공통 UI와 API 연결 |
| [backend/](../../backend/README.md) | API, Agent, 공통 DB 계층, 큐·스케줄러·시험 |
| [docker/](../../docker/README.md) | 공통 서비스 Compose, 이미지, 로컬 실행 스크립트 |
| [infra/](../../infra/README.md) | AWS 오버레이와 배포 운영 문서 |
| [.github/workflows/](../../.github/workflows/) | CI 및 수동 AWS 배포 |
| [Docs/](../README.md) | Step 1~5 제출물과 검증 기록, 운영 가이드 |
