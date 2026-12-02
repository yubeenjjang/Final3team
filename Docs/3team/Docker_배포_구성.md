# 놀다가 Docker 배포 구성

> 기준: `main` `645f656` (2026-12-02) · 작성: 권오현 · 담당 폴더: `infra/`·`docker/` = 신유빈(주)·한태경(부)
> 근거: 강사님 지시 `docker/` 폴더 구조(12/2) · 학원 자료 「API 서버 + 백그라운드 워커」 20~23장 · 「CI/CD 따라가기」 · 기존 Compose 초안 `infra/deployment/compose.yaml`(한태경 11/24) · 12/2 집 PC 시험
> 상태: **전환 작업 시작 전 기준 문서.** 아래 "목표 구조"를 만들고 나면 이 문서의 "지금" 표를 고칩니다.

## 1. 목표 구조 (강사님 지시)

```
docker/                          # 모든 이미지·컨테이너 이름은 noldaga-* 로 시작
├─ images/
│  ├─ backend/
│  │  ├─ Dockerfile              # api·agent-worker·scheduler·migrate·role-passwords가 같이 쓰는 이미지
│  │  └─ VERSION                 # 마지막으로 빌드한 시각 YYMMDD-hhmm (예: 261202-1502)
│  └─ frontend/
│     ├─ Dockerfile              # Next.js 화면 이미지
│     └─ VERSION
├─ build.sh                      # 모든 이미지 빌드 (인자로 일부만: ./docker/build.sh backend)
├─ start.sh                      # docker compose up -d
├─ stop.sh                       # docker compose down   ※ -v 금지(DB 볼륨 삭제)
├─ restart.sh                    # stop → start
└─ compose/
   └─ compose.yaml               # 서비스 정의
```

| 스크립트 | 하는 일 |
|---|---|
| `build.sh` | 저장소 루트를 빌드 컨텍스트로 `docker build -f docker/images/<이름>/Dockerfile -t noldaga-<이름>:<시각> -t noldaga-<이름>:latest .` → **성공했을 때만** `VERSION`에 시각 기록. 화면 이미지는 맨 위 `.env`의 `NEXT_PUBLIC_*`을 빌드 값으로 넘김 |
| `start.sh` | `docker compose --env-file <저장소>/.env -f docker/compose/compose.yaml up -d` (Compose는 빌드하지 않고 만들어진 이미지를 씀) |
| `stop.sh` | `down` (DB 데이터는 볼륨에 남음) |
| `restart.sh` | `stop.sh` → `start.sh` |

**왜 이렇게 나누나**: 빌드가 실패해도 돌고 있는 서비스는 그대로이고, 이미지가 시각별로 남아 **이전 버전으로 바로 되돌릴 수 있습니다**(`BACKEND_VERSION=261202-1502 ./docker/start.sh`).

## 2. 컨테이너

| 서비스 | 이미지 | 하는 일 | 계속 켜짐 | 포트(호스트) |
|---|---|---|---|---|
| `web` | noldaga-frontend | 화면. `/api/v1/*`를 `http://api:8000`으로 넘김 | ✅ | `127.0.0.1:3000` |
| `api` | noldaga-backend | FastAPI, 채팅 WebSocket, Agent 작업 접수·SSE | ✅ | `127.0.0.1:8000` |
| `agent-worker` | noldaga-backend | Agent 작업 실행 (지금 PostgreSQL 큐 워커 `assistant-worker` → Celery 구현 시 명령만 교체) | ✅ | 없음 |
| `redis` | redis:7-alpine | 큐·이벤트·캐시 | ✅ | 없음 |
| `db` | pgvector/pgvector:pg17 | PostgreSQL + pgvector, 데이터는 볼륨 | ✅ | `127.0.0.1:5432` |
| `scheduler` | noldaga-backend | 정기 수집·정리(1시간 반복) | ✅ | 없음 |
| `migrate` | noldaga-backend | 켤 때 새 SQL만 적용하고 종료 | 한 번 | 없음 |
| `role-passwords` | noldaga-backend | 앱·서비스 DB 계정 비밀번호 설정하고 종료 | 한 번 | 없음 |

- 켜지는 순서: `db`(healthy) → `migrate` → `role-passwords` → `api`(healthy) → `web`·`agent-worker`
- 컨테이너 이름은 Compose 기본값 `noldaga-<서비스>-1` (같은 서비스를 여러 개 띄울 수 있게 이름을 고정하지 않음)
- 선택 기능은 profile로 켬: `redis`, `assistant`(agent-worker), `scheduled`(scheduler)
- 계속 켜지는 수: 기본 `web`·`api`·`db` + `scheduler` 4개, 에이전트·Redis까지 6개

## 3. 지금 저장소와의 차이 (전환 때 할 일)

| 항목 | 지금 (`infra/deployment/`) | 할 일 |
|---|---|---|
| 위치 | `infra/deployment/compose.yaml`, `backend.Dockerfile` | `docker/`로 옮김(git mv). 경로를 쓰는 `compose.aws.yaml`·`compose.aws.https.yaml`·`W64-STARTUP.md`·`W65-AWS-*.md`·`README.md`도 고침 |
| 화면 | 없음 | `docker/images/frontend/Dockerfile` + `web` 서비스 |
| api 설정 | 11개 빠짐 | `WEATHER_PROVIDER`, `TRANSIT_PROVIDER`, `SEOUL_SUBWAY_API_KEY`, `UTIC_ENABLED`, `UTIC_API_KEY`, `VISIT_FORECAST_PROVIDER`, `JWT_ISSUER`, `ROUTE_DEMO_SCENARIOS`, `OPENAI_API_KEY`, `WITHDRAWAL_LOG_PATH`, `CROWD_RECHECK_TOKEN`(api·agent-worker 같은 값) 추가 |
| 채팅 패키지 | `requirements.txt`만 설치(websockets가 우연히 딸려 들어옴) | `backend/api/requirements-realtime.txt` 설치 |
| 이미지 버전 | `noldaga-backend:local` 하나 | `VERSION` 시각 태그 + `latest` |
| 실행 | 긴 `docker compose` 명령 | `build.sh`·`start.sh`·`stop.sh`·`restart.sh` |
| 설정 파일 | 저장소 루트 `.env` | 그대로(팀 결정: `.env` 하나). 스크립트가 `--env-file`로 루트 `.env`를 읽음 |
| 사용량 기록 | 기본 이름 `route.json` 등 | 기존 서버 이름 `route_quota.json`·`crowd_quota.json`·`info_quota.json`과 맞춤 |

## 4. 사용법

```bash
cp .env.example .env                          # 처음 한 번, 값은 비공개로 받아 채움 (LF로 저장)
python3 infra/deployment/fill_env_secrets.py  # 빈 DB 비밀번호만 자동 채움 (처음 DB 만들기 전에만)
./docker/build.sh                             # 이미지 빌드
./docker/start.sh                             # 올리기
curl -fsS http://127.0.0.1:8000/api/v1/health # 확인: db ok, is_mock false
./docker/stop.sh                              # 내리기 (데이터 유지)
```
- 되돌리기: `BACKEND_VERSION=<이전 시각> FRONTEND_VERSION=<이전 시각> ./docker/start.sh` (이전 이미지가 남아 있어야 하니 너무 빨리 지우지 않음)
- 로그: `docker compose -p noldaga logs -f api`
- 장애 주입(오토힐링 시연): `docker compose -p noldaga exec agent-worker sh -c "kill 1"` → 자동 재시작 확인

## 5. 강사님 VM

| 항목 | 내용 |
|---|---|
| 서버 | 강사님 제공 VM (Ubuntu, 메모리 약 3.3GB + 스왑 4GB). **접속 정보는 비공개 채널로만** |
| 외부 포트 | SSH만. 화면·API는 SSH 터널(`ssh -N -L 3000:127.0.0.1:3000 …`)로 접속. 외부 공개가 필요하면 강사님께 요청 |
| 코드 기준 | `main` |
| 지금 | 학원 노트북 구성을 옮긴 스크립트 방식(`docker run`), 5분마다 GitHub 확인 |

**Compose 전환 순서**
1. VM에서 `main`을 받고 `.env` 준비 — 기존 DB 관리자 비밀번호(`POSTGRES_PASSWORD`)와 앱·서비스 계정 비밀번호는 **기존 값 그대로**
2. Compose가 **기존 DB 볼륨**을 쓰도록 연결(새 빈 볼륨으로 시작 금지)
3. 사용량 기록 파일(TMAP 하루 10회 등)을 Compose 볼륨으로 이어서 옮김
4. 기존 컨테이너·cron 정지(지우지 않음) → `build.sh` → `start.sh`
5. 확인: `migrate`가 32개 모두 "이미 적용", `/api/v1/health` 200(`db: ok`, `is_mock: false`), 축제 목록·상세, 화면, 채팅 연결
6. 문제가 있으면 `stop.sh` 후 기존 컨테이너를 다시 켬(같은 볼륨이라 데이터 그대로)

## 6. CI/CD (학원 자료 「CI/CD 따라가기」)

| 단계 | 방식 | 흐름 |
|---|---|---|
| 중간 발표까지 | **방식 A** (서버에서 빌드) | `main` push → GitHub Actions(시험) → SSH로 VM 접속 → `git pull` → `./docker/build.sh` → `./docker/start.sh` → `curl -f /api/v1/health` |
| 최종 (AWS) | **방식 B** (Actions에서 빌드) | Actions가 이미지 빌드 → 이미지 저장소(GHCR) → 서버는 `pull`·`up`만 |
| Secrets 준비 전 | 임시 | VM이 5분마다 `main`을 확인해 `build.sh` 성공 시 `start.sh` |

- PR = CI(시험만), `main` = CD(배포). `main` 보호 규칙으로 "CI 통과해야 병합"을 권장.
- 키는 두 금고: **배포용**(VM 주소·사용자·SSH 키)은 GitHub Secrets(팀장 권한), **실행용**(API 키·DB 비밀번호)은 서버 `.env`.
- CI 시험에서는 실제 LLM·TMAP을 부르지 않음.

## 7. 보안·운영 체크

- 외부에 8000·5432·6379·5555를 열지 않음 · `.env`는 Git 제외·권한 600 · 비밀값을 로그·이미지에 남기지 않음
- 오래된 이미지는 `docker image prune`로 정리하되, 되돌릴 이전 버전 몇 개는 남김
- DB는 배포를 되돌려도 롤백되지 않음 → 구조 변경은 "추가 먼저, 삭제는 나중에"
- 12/31 산출물 「배포 아키텍처 설계도」에는 「CI/CD 따라가기」 17장의 표(워크플로우·방식·Secrets·서버 경로·성공 기준·롤백 명령·열린 포트)를 채워 넣음
