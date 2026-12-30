# docker/ — 놀다가 전체 서비스 Docker 구성

> 팀원이 처음 실행하는 방법(Docker 설치부터 문제 해결까지)은 [`Docs/RUN-LOCAL.md`](../Docs/RUN-LOCAL.md)를 보세요.

모든 이미지·컨테이너 이름은 `nol-*`로 시작합니다(Compose 프로젝트 이름 `nol`).
설정은 **저장소 맨 위 `.env` 하나**를 씁니다([환경설정 가이드](../Docs/3team/환경설정_가이드.md)). `docker/compose/.env`는 맨 위 `.env`를 가리키는 심볼릭 링크로, `docker/*.sh`를 실행하면 자동으로 만들어집니다(Git 제외). 그래서 `cd docker/compose && docker compose ps`처럼 직접 실행해도 같은 설정을 읽습니다.

```
docker/
├─ images/
│  ├─ backend/   Dockerfile, VERSION   → nol-backend  (api·migrate·role-passwords·scheduler)
│  ├─ agents/    Dockerfile, VERSION   → nol-agents   (에이전트 워커)
│  └─ frontend/  Dockerfile, VERSION   → nol-frontend (Next.js 화면)
├─ build.sh     모든 이미지 빌드 (일부만: ./docker/build.sh backend frontend)
├─ start.sh     docker compose up -d (DB가 비어 있으면 backup/의 최신 백업으로 먼저 복원)
├─ stop.sh      docker compose down   (볼륨은 남김, -v 막아 둠)
├─ restart.sh   stop → start
├─ compose/compose.yaml
└─ backup/     DB 백업. 시험용 db-backup-YYMMDD-hhmm-test.sql만 Git에 있음(개인정보 제거) · 실제 데이터 백업은 Git 제외
```

- `VERSION` = 마지막으로 **빌드에 성공한** 시각 `YYMMDD-hhmm`(한국 시각). 이미지에는 `nol-<이름>:<VERSION>`과 `:latest`를 함께 붙입니다. 빌드할 때마다 바뀌므로 Git에는 올리지 않습니다(`docker/.gitignore`).

## 처음 실행 (Ubuntu / WSL, 저장소 루트에서)

이미지 빌드에는 Bash 4 이상과 `flock`이 필요합니다. macOS에서 Homebrew를 사용한다면 아래 명령으로 설치하고, 실행할 터미널의 PATH에 추가한 뒤 `./docker/build.sh` 또는 `./docker/start.sh`를 실행하세요.

```bash
brew install bash flock
export PATH="$(brew --prefix)/bin:$PATH"
bash --version
```

Compose 기본 bind 디렉터리인 `output/`은 Git의 `.gitkeep`으로 준비됩니다. 원본이 필요한 기능과 사용자 지정 경로는 [혼잡 기능 원본 데이터 준비](../Docs/RUN-LOCAL.md#8-혼잡-기능-원본-데이터-준비)를 참고하세요.

시연 환경에서는 `NOL_SDOT_CSV_DIR`, `NOL_SDOT_LOCATION_DIR`, `NOL_ROAD_SOURCE_DIR`로 기존 호스트 디렉터리를 연결합니다. API는 이 원본을 읽기 전용으로 마운트합니다. `NOL_DB_VOLUME`과 `NOL_STATE_VOLUME`은 기존 DB와 호출 기록을 유지하는 데 사용합니다. 기동 전 `docker compose --env-file .env -f docker/compose/compose.yaml config --quiet`로 설정을 검사하고, DB 볼륨이 존재하는지 확인하세요.

```bash
# 준비: WSL 홈(~/)에 저장소를 받고(/mnt/c 아래 X — CRLF 문제), Docker(Engine+compose 또는 Desktop WSL 연동) 설치
cp .env.example .env            # 설정 파일 만들기 (LF 줄바꿈). API 키는 실제 데이터가 필요할 때 DM으로 받아 채움
# 팀 데이터: 저장소의 시험용 백업(docker/backup/*-test.sql)으로 자동 복원 — 따로 할 일 없음
./docker/start.sh               # 끝. 처음 한 번은 몇 분 걸림
# 화면: http://localhost:3000   상태: curl -s http://127.0.0.1:8000/api/v1/health → "db":"ok","redis":"ok"
./docker/stop.sh                # 내리기 (데이터 유지)
```

`start.sh`가 처음 실행 때 알아서 하는 일:
1. `.env`의 `POSTGRES_PASSWORD`·`DB_USER_PASSWORD`·`DB_SERVICE_PASSWORD`·`JWT_SECRET`이 비어 있으면 **무작위 값으로 채움**(값은 출력 안 함, 권한 600). 각자 컴퓨터의 docker DB용이라 사람마다 달라도 됨. 이미 값이 있으면 그대로 둠(공용 DB를 쓰는 사람은 팀 값을 넣어 두면 됨).
   - DB 볼륨이 이미 있는데 `POSTGRES_PASSWORD`만 비어 있으면 새로 만들지 않고 멈춤(기존 DB에 접속할 수 없게 되므로).
2. 이미지(`nol-backend`·`nol-agents`·`nol-frontend` `latest`)가 없으면 **`build.sh`로 빌드**.
3. DB가 비어 있으면 `docker/backup/`의 **최신 백업으로 복원**(아래 절). 백업이 없으면 빈 DB로 시작(표는 migrate가 만들고 축제·회원은 0건).

API 키(TMAP·카카오·서울시·공공데이터·OpenAI 등)가 비어 있으면 그 기능만 모의 데이터로 동작합니다. 축제 검색·상세·회원가입·로그인은 DB만으로 동작합니다(`.env.example` 기본 `FESTIVAL_DATA=db`·`AUTH_PROVIDER=db`).

| 하고 싶은 것 | 명령 |
|---|---|
| 코드 바꾼 뒤 반영 | `./docker/build.sh` → `./docker/restart.sh` |
| 이전 버전으로 되돌리기 | `BACKEND_VERSION=261202-1550 FRONTEND_VERSION=261202-1550 ./docker/start.sh` (`docker images 'nol-*'`로 남은 버전 확인) |
| 로그 보기 | `docker logs -f nol-api` |
| 상태 보기 | `docker ps --filter name=nol-` |
| 다른 설정 파일 쓰기 | `ENV_FILE=/경로/.env ./docker/start.sh` |

## 선택 구성 · Auto-Healing 및 F-1 격리 시험

기본 `./docker/start.sh`에는 Auto-Healing 워커(`healing` 프로필)와 F-1 격리 환경이 포함되지 않습니다.

```bash
# Auto-Healing 워커 기동
docker compose -p nol --env-file .env -f docker/compose/compose.yaml \
  --profile healing up -d healing-worker

# F-1 격리 시험 환경 기동 (APP_ENV=prod + 제어 URL·토큰 HEALING_WORKER_TRIAL_URL/TOKEN, HEALING_TRIAL_DB_* 필요)
docker compose -p nol --env-file .env \
  -f docker/compose/compose.yaml -f docker/compose/compose.worker-trial.yaml \
  up -d
```

## 선택 구성 · 서버 리소스 모니터링

기본 구성에 `compose.host-metrics.yaml`을 겹쳐 사용한다. Docker가 실행되는 Linux 호스트의 CPU와 메모리만 조회하며, Windows 전체나 개별 컨테이너의 사용량은 포함하지 않는다. Node Exporter의 CPU·meminfo 수집기만 활성화하고, Prometheus에는 CPU 시간과 전체·가용 메모리만 저장한다.

```bash
# 로컬 WSL의 저장소 루트에서 실행. 기존 DB·Redis를 사용하는 경우
./docker/build.sh backend frontend
HOST_METRICS_SOURCE=wsl \
BACKEND_VERSION="$(cat docker/images/backend/VERSION)" \
FRONTEND_VERSION="$(cat docker/images/frontend/VERSION)" \
docker compose -p nol --env-file .env \
  -f docker/compose/compose.yaml -f docker/compose/compose.host-metrics.yaml \
  up -d --no-deps node-exporter prometheus api web
```

관리자 대시보드에서 수집 상태를 확인한다. CPU 사용률은 전체 코어의 최근 1분 유휴 시간 비율을 기준으로 하므로 최초 값이 나오기까지 수집 간격 몇 회가 필요하다. 기본 보관은 2일 또는 보관 블록 128MB 중 먼저 도달한 조건을 적용하며, WAL과 활성 데이터까지 포함한 볼륨의 엄격한 용량 상한은 아니다. 두 수집기 모두 호스트 포트를 게시하지 않는다.

AWS 적용은 배포 담당자 승인 뒤 진행한다. 실제 운영에서 사용하는 Compose 파일과 이 오버레이의 서비스·네트워크가 호환되는지 확인하고, `HOST_METRICS_SOURCE=aws`로 명시한다. AWS 호스트의 읽기 전용 `/proc`을 수집하며 Prometheus 데이터 볼륨과 디스크 여유를 확인한다. 보안 그룹이나 리버스 프록시에 9090·9100을 게시하지 않는다. 기존 서비스와 함께 기동한 뒤 관리자 화면에서 출처가 AWS 서버 전체로 표시되는지 확인한다.

## DB 백업·자동 복원

`start.sh`는 DB를 먼저 올린 뒤 **DB가 비어 있으면**(DB가 없거나 표가 0개) `docker/backup/db-backup-*.sql` 중 **파일 이름 시각이 가장 늦은 것**으로 복원하고 나머지 서비스를 시작합니다. 표가 하나라도 있으면 복원하지 않습니다(기존 데이터 보호).

```bash
# 백업 만들기 (DB 전체 + 계정, 권한 600)
mkdir -p docker/backup && (umask 077; docker exec nol-db pg_dumpall -U postgres --clean --if-exists \
  > docker/backup/db-backup-$(TZ=Asia/Seoul date +%y%m%d-%H%M).sql)

RESTORE_FILE=docker/backup/db-backup-261202-1605.sql ./docker/start.sh   # 특정 파일로 복원
NOL_RESTORE=0 ./docker/start.sh                                         # 비어 있어도 복원 안 함(빈 DB → migrate가 표 생성)
```
- 복원할 때 백업 안의 관리자 계정(`postgres`) 줄은 뺍니다 → 관리자 비밀번호는 `.env`의 `POSTGRES_PASSWORD` 그대로. 앱·서비스 계정 비밀번호는 이어서 `nol-role-passwords`가 `.env` 값으로 맞춥니다.
- 백업 안의 DB 이름이 `.env`의 `DB_NAME`(기본 `noldaga`)과 같아야 합니다.
- 실제 데이터 백업에는 회원·채팅과 계정 비밀번호 해시가 들어 있습니다. **Git에 올리지 않고**(`docker/.gitignore`), 팀원에게는 비공개 경로로만 전달합니다.
- Git에 올리는 것은 **시험용 백업 `db-backup-YYMMDD-hhmm-test.sql(.gz)`**(이름 끝 `-test`)뿐입니다. 최신 시험용 백업 `db-backup-261230-1625-test.sql.gz`(약 2.8 MB)는 DB041 완료 스냅샷으로 축제 897건·시설 20,313건·5유형 태그 4,790건·팀 자체 승인 RAG 5문서/85청크·시험 계정 3개 및 최소 시험 활동(친구·1:1/단체 채팅·동행·찜)을 포함하며 `./docker/start.sh`가 자동으로 최신 파일을 선택해 복원합니다. 혼잡 원본 데이터 패키지는 GitHub Release `data-v2026.12.30-r2`을 참고하세요(`Docs/RUN-LOCAL.md` 8절). 만드는 법: 실제 백업을 따로 띄운 DB에 복원 → 회원 관련 표(users·profiles·chat_*·companion_*·friend*·favorites·notifications·reports·route_requests·route_results 등)를 비움 → API로 시험 계정(`test1~3@example.com`)과 친구·채팅·동행을 만듦 → `refresh_tokens` 삭제 → `pg_dumpall`에서 `ALTER ROLE ... PASSWORD` 값 제거 → 원래 이메일·닉네임·채팅 문장이 남지 않았는지 검사 → 새 DB에 복원해 로그인 확인.
- 이미 데이터가 있는 DB를 백업으로 되돌리려면 자동 복원이 아니라 직접 해야 합니다(되돌릴 수 없는 작업이라 스크립트가 하지 않음).

## 컨테이너

| 컨테이너 | 이미지 | 하는 일 | 바깥 포트 |
|---|---|---|---|
| `nol-db` | pgvector/pgvector:pg17 | PostgreSQL + pgvector, 데이터는 볼륨 `nol-db` | `127.0.0.1:5432` |
| `nol-redis` | redis:7-alpine | 진행 이벤트·캐시 | 없음 |
| `nol-migrate` | nol-backend | 켤 때 새 SQL만 적용하고 종료 | 없음 |
| `nol-role-passwords` | nol-backend | 앱·서비스 DB 계정 비밀번호 설정하고 종료 | 없음 |
| `nol-api` | nol-backend | FastAPI, 채팅 WebSocket | `127.0.0.1:8000` |
| `nol-web` | nol-frontend | 화면. `/api/v1/*`를 `http://api:8000`으로 넘김 | `127.0.0.1:3000` |
| `nol-agent-worker` | nol-agents | PostgreSQL 챗봇 작업 처리. API에서 DB 큐를 사용하도록 설정하면 작업이 접수됩니다. | 없음 |
| `nol-healing-worker` | nol-agents | Auto-Healing 작업 처리, `healing` 프로필 | 없음 |
| `nol-scheduler` | nol-backend | 매시 정기 작업(수집·정리) | 없음 |

- 켜지는 순서: `db`·`redis` → `migrate` → `role-passwords` → `api`(healthy) → `web`·`agent-worker`, `scheduler`
- 바깥 포트가 겹치면 `.env`에 `NOL_DB_PORT`·`NOL_API_PORT`·`NOL_WEB_PORT`로 바꿉니다. `.env`의 `DB_HOST`·`DB_PORT`·`REDIS_URL`은 "내 컴퓨터에서 직접 실행"용이라 컨테이너에서는 쓰지 않습니다.
- 사용량·탈퇴 기록은 볼륨 `nol-state`(`/var/lib/noldaga/route_quota.json`·`crowd_quota.json`·`info_quota.json`·`withdrawals.jsonl`).
- 기존 DB를 이어 쓰려면 `.env`에 `NOL_DB_VOLUME=<기존 볼륨 이름>` (새 빈 DB로 시작하지 않게). 같은 볼륨을 다른 DB 컨테이너가 쓰는 중이면 먼저 그 컨테이너를 멈춥니다.

## 에이전트 워커와 정기 작업

`agent-worker`는 `python -m api.jobs.assistant_worker`로 PostgreSQL 작업 큐를 처리합니다. `scheduler`는 `api.jobs.scheduler`를 1시간 간격으로 실행합니다. RAG는 기본값이 꺼져 있고 MCP는 Festival 실행기 선택 설정으로 사용합니다. [백엔드 README](../backend/README.md)에서 실행 경로를 확인할 수 있습니다.

기동 확인은 [로컬 실행 가이드](../Docs/RUN-LOCAL.md), Compose 검사 조건은 [CI 워크플로](../.github/workflows/ci.yml), AWS 배포 절차는 [배포 가이드](../infra/deployment/README.md)를 참고하세요.

## 지키는 원칙

- 비밀값은 이미지에 넣지 않음(실행할 때 환경변수로만). 예외: `NEXT_PUBLIC_*`는 원래 브라우저에 공개되는 값이라 화면 빌드에 들어감.
- 서비스마다 필요한 값만 넘김. api·워커에는 DB 관리자 비밀번호를 주지 않음.
- 포트는 `127.0.0.1`에만. 컨테이너는 root가 아닌 계정(uid 10001 / node).
- `docker compose down -v`·`docker volume rm nol-db` 금지 — DB가 지워집니다.

AWS 오버레이와 계정 설정 스크립트는 [배포 구성](../infra/deployment/README.md)에 정리되어 있습니다.

## AWS 관리자 Auto-Healing 시험 구성

`docker/compose/compose.worker-trial.yaml`을 운영에서 사용 중인 Compose 목록에 마지막으로 추가합니다.
운영 API는 `APP_ENV=prod`에서 내부 제어 API를 사용합니다.
제어 API, 전용 워커, 전용 PostgreSQL과 Redis에는 호스트 포트를 열지 않습니다.
전용 워커는 도커 내부 네트워크에서 모의 공급원과 시험 데이터만 사용합니다.

권한을 제한한 런타임 환경 파일에 `HEALING_WORKER_TRIAL_TOKEN`,
`HEALING_TRIAL_DB_ADMIN_PASSWORD`, `HEALING_TRIAL_DB_USER_PASSWORD`,
`HEALING_TRIAL_DB_SERVICE_PASSWORD`에 각각 생성한 값을 설정합니다.
DB 관리자 비밀번호는 마이그레이션 DSN에도 들어가므로 URL 안전 문자로 생성합니다.
시험 DB 경로로만 마이그레이션하는 서비스와 계정 초기화 서비스가 먼저 완료돼야 합니다.

새 백엔드 이미지와 프론트엔드 이미지를 준비한 후, 적용 전 기존 Compose 파일들과 이 오버레이를
함께 전달해 `config --quiet`로 확인합니다.
시험 서비스를 시작하고 API와 프론트에 새 이미지를 적용하면, 워커가 준비 상태를 보고한 뒤 관리자
Auto-Healing 탭에서 시험을 시작할 수 있습니다. 운영 작업의 대기열과 사건 및 시험 기록은 각각의
데이터베이스와 Redis에 저장됩니다.

- `HEALING_TRIAL_F1_ENABLED=false`는 그대로 유지합니다(`APP_ENV=prod`에서 `HEALING_WORKER_TRIAL_URL`·`HEALING_WORKER_TRIAL_TOKEN`이 설정되면 별도 시험 제어 API 경로만 사용).
- **일반 CD(`docker/deploy.sh`) 이후 재연결**: `docker/deploy.sh`는 기본 운영 Compose(`compose.yaml` + `COMPOSE_EXTRA_FILE`)만으로 `api`를 재생성하므로, 일반 CD 실행 후에는 `nol-api`의 `worker-trial` 네트워크 연결과 `HEALING_WORKER_TRIAL_*` 환경변수가 해제될 수 있습니다. 시험 환경을 다시 연결하려면 AWS 서버에서 아래처럼 오버레이를 포함해 `api`와 시험 스택을 재적용합니다.
  ```bash
  docker compose -p nol --env-file .env \
    -f docker/compose/compose.yaml \
    -f infra/deployment/compose.aws.yaml \
    -f docker/compose/compose.worker-trial.yaml \
    up -d --no-deps --force-recreate api worker-trial-control worker-trial
  ```
