# AGENTS.md — 놀다가(NOLDAGA) 저장소 작업 지침

> 이 저장소에서 일하는 AI 코딩 에이전트(Codex·Claude·agy 등)와 팀원이 **가장 먼저 읽는 문서**입니다.
> 기준: `main` `5619b8a`(2026-12-17) · 작성 2026-12-02 · 갱신 2026-12-18(DB·배포 현황, 번호 규칙, 일정은 WBS로)
> 이 저장소는 **공개(PUBLIC)** 입니다. 비밀값·서버 주소·IP·개인 연락처를 어떤 파일에도 쓰지 마세요.

## 1. 프로젝트 한 줄 요약

전국 축제 탐색 + **AI 안심 귀가** 서비스. 축제 검색·상세·혼잡도 지도·맞춤 추천(5유형)·동행/친구/채팅·AI 챗봇을 제공하고, 멀티 에이전트 **Auto-Healing**으로 장애(혼잡 데이터 지연, 트래픽 폭주 등)를 감지·복구합니다.

- 팀: 3팀 '수다수다' — 신유빈(팀장·인프라), 정예진(PM·화면), 권오현(백엔드 API), 한다영(Agent·RAG·수집), 한태경(QA·보안·인프라 검증)
- 일정·마감: [`Docs/Step 1/놀다가_WBS.md`](Docs/Step%201/놀다가_WBS.md) 4절 마일스톤을 따릅니다(날짜는 이 문서에 적지 않습니다).

## 2. 먼저 읽을 문서

| 문서 | 내용 |
|---|---|
| [`Docs/RUN-LOCAL.md`](Docs/RUN-LOCAL.md) | **내 컴퓨터(Ubuntu/WSL)에서 전체 서비스 실행** — `cp .env.example .env` → `./docker/start.sh` |
| [`Docs/3team/GitHub_협업_규칙_및_디렉터리.md`](Docs/3team/GitHub_협업_규칙_및_디렉터리.md) | **폴더 구조와 사람별 담당**, 브랜치·병합 규칙 (이 문서가 최우선) |
| [`Docs/3team/시스템_아키텍처.md`](Docs/3team/시스템_아키텍처.md) | 구성요소·요청 흐름·외부 API·Agent·Auto-Healing 위치 |
| [`Docs/3team/Docker_배포_구성.md`](Docs/3team/Docker_배포_구성.md) | Docker Compose 구성(강사님 지시 `docker/` 구조), VM 배포·CI/CD·롤백 |
| [`Docs/3team/환경설정_가이드.md`](Docs/3team/환경설정_가이드.md) | `.env` 하나 규칙, 변수 목록, 로컬 실행 |
| `Docs/Step 2/API_설계문서.md`, `DB_스키마_설계서.md` | API·DB 계약 (구현 기록은 `*_구현_검증기록.md`) |
| `Docs/Step 3/` | 단일 Festival Agent 상태 전이·자기성찰·중간발표 시연 시나리오 |
| `Docs/Step 4/` | Auto-Healing 구현 결과서·AI 보안 가드레일 설계서·멀티 에이전트 협업 아키텍처 설계서 |
| `Docs/Step 5/` | 수용 테스트 설계서 |

## 3. 저장소 구조 (요약 — 상세·담당은 협업 규칙)

```
frontend/            Next.js 화면 (features/ 기능별, app/ 화면 경로)       — 정예진
backend/api/         FastAPI: routers/·schemas/·services/·repositories/   — 권오현(주요 API), 신유빈(시설·운영·추천 일부)
backend/api/providers/   외부 API 연결(TMAP·카카오·서울시·기상청·TourAPI…)
backend/api/healing/     내부 복구 조치·지표·재검증                        — 신유빈
backend/api/jobs/        정기 작업(scheduler·정리·워커)
backend/agents/      LangGraph Agent(roles/ 5개)·RAG·Celery 워커           — 한다영
backend/shared/      API·Agent 공통 설정·DB 연결·계약                       — 신유빈
backend/tests/       API·Agent·실시간·복구·통합·부하 시험                   — 한태경(통합·부하·복구)
Docs/Step 2/db/      DB 마이그레이션 SQL (001부터 번호순)
docker/              전체 서비스 Docker 구성(nol-*: build/start/stop/restart.sh) — 아래 7절
infra/               기존 Compose 초안·AWS 계획(그대로 유지)                — 신유빈 주, 한태경 부
```

## 4. 작업 규칙 (반드시)

1. **개인 브랜치에서만 작업**합니다. `main`에 직접 push 금지. 병합은 팀장(신유빈)이 합니다.
2. 병합 요청은 Discord `#깃허브` 채널에 아래 형식으로:
   ```
   [병합 요청]
   - 브랜치:
   - 작업 내용:
   - 실행 확인:
   - 미완성 작업:   (같은 브랜치에 있으면 반드시 적기)
   ```
3. **로컬에서 실행·시험한 코드만 커밋**합니다. 확인용 반복 커밋(5분마다 올리기 등) 금지 (멘토 12/1).
4. **담당 폴더 밖·공통 파일을 고치기 전에 담당자에게 먼저 알립니다.** AI가 제안한 수정은 **어떤 파일을 건드리는지 확인한 뒤** 승인하세요. 요청 범위 밖 파일을 고치지 마세요.
5. 다음 작업 전에 최신 `main`을 내 브랜치에 반영합니다. 충돌은 담당자와 함께 풉니다(임의로 지우지 않음).
6. Git에 올리지 않는 것: `.env`·API 키·비밀번호, `node_modules/`, `.venv/`, `__pycache__/`, 빌드 결과, 실제 사용자 데이터, 저장이 제한된 경로(TMAP·카카오) 응답 본문.

## 5. 환경 설정 규칙 (팀 결정 2026-12-02)

- **설정은 저장소 맨 위 `.env` 하나**(백엔드·화면 공통). 이름 목록은 `.env.example`, 값은 팀 비공개 경로로 받습니다. 자세한 변수 표: [환경설정 가이드](Docs/3team/환경설정_가이드.md).
- `.env`는 **LF 줄바꿈**으로 저장합니다(CRLF면 값 끝에 `\r`이 붙어 카카오 지도 등이 깨짐).
- `NEXT_PUBLIC_*` 값은 브라우저에 공개되고 **화면 빌드 때 굳습니다.** 비밀키를 `NEXT_PUBLIC_` 이름으로 만들지 마세요.
- `ROUTE_KEY_SECRET`·`JWT_SECRET`·`ASSISTANT_TOKEN_SECRET`은 **같은 DB를 쓰는 모든 API 인스턴스가 같은 값**이어야 합니다(다르면 다른 인스턴스가 만든 경로·작업을 열 때 권한 오류).
- 로컬 개발 기본값: `ROUTE_PROVIDER=mock`(`real` = TMAP·카카오, `kakao_car` = 카카오 차량 경로만. TMAP은 **팀 전체 하루 10회**, 사용량은 컴퓨터마다 따로 셈), `ASSISTANT_PROVIDER=mock`(OpenAI 비용). 실제 호출이 필요하면 팀에 먼저 알립니다.
- 카카오 지도 JS 키는 **카카오 콘솔에 등록된 주소**에서만 동작합니다(로컬·SSH 터널은 `http://localhost:3000`). 새 주소(배포 도메인 등)는 등록 후 사용.

## 6. DB 규칙

- 구조 변경은 `Docs/Step 2/db/NNN_이름.sql`(+ `_down.sql`)로만 합니다. 실행기 `python -m backend.shared.db.migrate`는 번호순 적용, 적용 기록·**파일 해시**를 `migration_meta.schema_migrations`에 남기며 **이미 적용한 파일의 내용이 바뀌면 멈춥니다** → 적용된 SQL은 절대 고치지 말고 새 번호로 추가하세요.
- 실행기는 **001부터 번호가 빠짐없이 이어져야** 동작합니다. 번호가 겹치거나 비면 멈춥니다 → 병합도 번호 순서대로(예: 038은 037이 main에 들어간 뒤).
- **새 SQL 번호는 쓰기 전에 `#일반`에 알리고, 모든 원격 브랜치에서 같은 번호가 없는지 확인**합니다(12/18 040 번호가 두 브랜치에서 겹친 사례).
- DB는 배포를 되돌려도 **롤백되지 않습니다** → 컬럼은 "추가 먼저, 삭제는 나중에".
- 계정: 관리자(마이그레이션 전용) / `noldaga_app`(일반 요청, RLS) / `noldaga_service`(내부 작업). API에는 관리자 비밀번호를 주지 않습니다.
- **지금은 팀 공용 DB를 쓰지 않습니다**(12/17 팀장 확인). 각자 자기 컴퓨터의 `nol-db`로 작업하고, 시험·검증 기록에는 **실행한 DB의 마지막 적용 번호**(`migration_meta.schema_migrations`)와 커밋을 적습니다.
- 데이터(축제·회원·채팅·5유형 판정)는 Git에 올리지 않습니다.

## 7. 배포 — 지금 상태와 다음 작업

**지금 (12/18 기준 — 바뀌면 팀장 공지가 기준)**
- **강사님 제공 VM**(Ubuntu, 메모리 약 3.3GB + 스왑, 외부 포트는 SSH만)은 있지만 **지금은 사용하지 않습니다.** 접속 정보는 비공개 채널로만 공유.
- 각자 자기 컴퓨터에서 `docker/`(아래)로 전체 서비스를 띄워 개발·시험합니다.
- 외부 접속 주소(도메인·HTTPS)와 배포 환경은 **아직 정하지 않았습니다.** 배포 환경은 WBS 일정에 맞춰 팀장이 준비합니다(12/18).
- 저장소의 예전 Compose 초안 `infra/deployment/compose.yaml`(한태경, 11/24)은 화면이 없고 API 설정이 빠져 있어 **`docker/`로 새로 구성**했습니다(infra는 AWS 계획 문서와 함께 그대로 둠).

**`docker/` 구성 (강사님 지시 구조)** — 사용법은 [`docker/README.md`](docker/README.md), 배경·전환 계획은 [Docker 배포 구성](Docs/3team/Docker_배포_구성.md)
```
docker/
├─ images/backend/   Dockerfile, VERSION  → nol-backend  (api·migrate·role-passwords·scheduler)
├─ images/agents/    Dockerfile, VERSION  → nol-agents   (에이전트 워커, 지금은 PostgreSQL 큐 워커)
├─ images/frontend/  Dockerfile, VERSION  → nol-frontend (화면)
├─ build.sh   모든 이미지 빌드 (nol-<이름>:<YYMMDD-hhmm> + :latest, 성공 시에만 VERSION 기록, VERSION은 Git 제외)
├─ start.sh   docker compose up -d      (맨 위 .env 사용)
├─ stop.sh    docker compose down       (-v는 막아 둠: DB 볼륨 삭제)
├─ restart.sh stop → start
└─ compose/compose.yaml   nol-db·nol-redis·nol-migrate·nol-role-passwords·nol-api·nol-web·nol-agent-worker·nol-scheduler
```
- 이미지·컨테이너 이름은 모두 `nol-*`(Compose 프로젝트 이름 `nol`), 볼륨은 `nol-db`(DB)·`nol-state`(사용량·탈퇴 기록).
- 지킬 원칙: 비밀값을 이미지에 넣지 않음 · 서비스마다 필요한 값만 넘김 · 포트는 `127.0.0.1` · non-root(uid 10001) · `db → migrate → role-passwords → api → web·agent-worker` 순서.
- 서버 전환 때(아직 안 함): 기존 DB 볼륨을 그대로 연결(`.env`의 `NOL_DB_VOLUME`, 새 빈 DB로 시작 금지), `POSTGRES_PASSWORD`는 기존 값 유지, TMAP 등 **사용량 기록 파일**(`route_quota.json`·`crowd_quota.json`·`info_quota.json`)을 `nol-state`로 옮겨 이어 쓰기, 기존 컨테이너는 지우지 말고 정지(되돌리기용).
- CI/CD: **아직 없습니다**(저장소에 GitHub Actions 설정 없음). 계획은 학원 자료 **방식 A**(GitHub Actions → SSH → 서버에서 `git pull` → `build.sh` → `start.sh` → `/api/v1/health` 확인) 또는 **방식 B**(Actions 빌드 → 이미지 저장소 → 서버는 받기만). Secrets 등록은 팀장 권한.

## 8. 실행·시험 명령

```bash
# 백엔드 (저장소 루트에 .env가 있다고 가정)
cd backend
uv run --python 3.14 --with-requirements api/requirements-realtime.txt \
  uvicorn api.main:app --host 127.0.0.1 --port 8000 --env-file ../.env

# 화면
cd frontend && npm ci
set -a; source ../.env; set +a; npm run dev      # 맨 위 .env 값을 화면에 넘김

# 백엔드 시험 (DB 시험은 TEST_DB_URL·TEST_DB_APP_URL 설정 시에만 실행)
uv run --with-requirements backend/api/requirements.txt \
  --with-requirements backend/requirements-dev.txt python -m pytest backend/tests -q

# 화면 시험
cd frontend && npx tsc --noEmit && npx vitest run
```
- 시험에서 **실제 LLM·TMAP을 부르지 않습니다**(고정값·모의 사용).
- Swagger: `http://localhost:8000/docs`

## 9. 에이전트에게 특히 당부

- 작업 전 "어느 파일을 고칠지" 계획을 먼저 보여 주고 승인받은 뒤 수정하세요.
- 다른 사람 담당 파일·공통 파일(`backend/shared/`, `.env.example`, `frontend/src/lib/`, `infra/`·`docker/`)은 담당자 확인 없이 구조를 바꾸지 마세요.
- 비밀값·서버 주소를 코드·문서·커밋 메시지·로그 출력에 남기지 마세요.
- 설계서(`Docs/Step N/*설계*`)는 계약만 적고, 실행 결과·검증 기록·시험 초안은 **`Docs/Step N/evidence/`**에 남깁니다. `Docs/Step N/` 바로 아래에는 산출물만 둡니다(팀장 12/9).
- **새 API는 번호(A__)를 `#일반`에 알리고, `Docs/Step 2/API_설계문서.md`에 행을 같이 추가**합니다(12/18 `main` 기준 A108까지 반영. A93~A95·A109~A111은 다른 브랜치가 예약, 새 번호는 A112부터).
