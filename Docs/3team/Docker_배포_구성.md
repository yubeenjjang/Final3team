# 놀다가 Docker 배포 구성

> 기준: `main` `645f656` (2026-12-02) · 작성: 권오현 · 담당 폴더: `infra/`·`docker/` = 신유빈(주)·한태경(부)
> 근거: 강사님 지시 `docker/` 폴더 구조(12/2) · 학원 자료 「API 서버 + 백그라운드 워커」 20~23장 · 「CI/CD 따라가기」 · 기존 Compose 초안 `infra/deployment/compose.yaml`(한태경 11/24) · 12/2 집 PC 시험
> 상태: **`docker/` 구성 완료(12/2, 집 PC 시험 통과) · 강사님 VM 전환은 아직.** 사용법은 [`docker/README.md`](../../docker/README.md)

## 1. 구조 (강사님 지시)

```
docker/                          # 모든 이미지·컨테이너 이름은 nol-* 로 시작 (Compose 프로젝트 nol)
├─ images/
│  ├─ backend/   Dockerfile, VERSION   # nol-backend: api·migrate·role-passwords·scheduler가 같이 쓰는 이미지
│  ├─ agents/    Dockerfile, VERSION   # nol-agents: 에이전트 워커 (필요하면 여러 워커로 나눔)
│  └─ frontend/  Dockerfile, VERSION   # nol-frontend: Next.js 화면
├─ build.sh                      # 모든 이미지 빌드 (인자로 일부만: ./docker/build.sh backend)
├─ start.sh                      # docker compose up -d
├─ stop.sh                       # docker compose down   ※ -v는 막아 둠(DB 볼륨 삭제)
├─ restart.sh                    # stop → start
└─ compose/
   └─ compose.yaml               # 서비스 정의
```

| 스크립트 | 하는 일 |
|---|---|
| `build.sh` | 저장소 루트를 빌드 컨텍스트로 `docker build -f docker/images/<이름>/Dockerfile -t nol-<이름>:<시각> -t nol-<이름>:latest .` → **성공했을 때만** `VERSION`에 시각(한국 시각 `YYMMDD-hhmm`) 기록. 화면 이미지는 맨 위 `.env`의 `NEXT_PUBLIC_*`을 빌드 값으로 넘김. `VERSION`은 빌드마다 바뀌므로 Git 제외(`docker/.gitignore`) |
| `start.sh` | 이미지가 있는지 확인 후 `docker compose -p nol --env-file <저장소>/.env -f docker/compose/compose.yaml up -d` (Compose는 빌드하지 않고 만들어진 이미지를 씀, `.env`가 CRLF면 멈춤) |
| `stop.sh` | `down` (DB 데이터는 볼륨에 남음, `-v`를 주면 거부) |
| `restart.sh` | `stop.sh` → `start.sh` |

**왜 이렇게 나누나**: 빌드가 실패해도 돌고 있는 서비스는 그대로이고, 이미지가 시각별로 남아 **이전 버전으로 바로 되돌릴 수 있습니다**(`BACKEND_VERSION=261202-1550 ./docker/start.sh`).

## 2. 컨테이너

| 컨테이너 | 이미지 | 하는 일 | 계속 켜짐 | 포트(호스트) |
|---|---|---|---|---|
| `nol-web` | nol-frontend | 화면. `/api/v1/*`(채팅 WebSocket 포함)를 `http://api:8000`으로 넘김 | ✅ | `127.0.0.1:3000` |
| `nol-api` | nol-backend | FastAPI, 채팅 WebSocket, Agent 작업 접수·SSE | ✅ | `127.0.0.1:8000` |
| `nol-agent-worker` | nol-agents | Agent 작업 실행. 지금은 PostgreSQL 큐 워커(`api.jobs.assistant_worker`, API가 `ASSISTANT_PROVIDER=db`일 때 일함) → Celery 구현 시 `command`만 교체 | ✅ | 없음 |
| `nol-redis` | redis:7-alpine | 큐·이벤트·캐시 (API health가 함께 확인) | ✅ | 없음 |
| `nol-db` | pgvector/pgvector:pg17 | PostgreSQL + pgvector, 데이터는 볼륨 `nol-db` | ✅ | `127.0.0.1:5432` |
| `nol-scheduler` | nol-backend | 정기 수집·정리(1시간 반복) | ✅ | 없음 |
| `nol-migrate` | nol-backend | 켤 때 새 SQL만 적용하고 종료 | 한 번 | 없음 |
| `nol-role-passwords` | nol-backend | 앱·서비스 DB 계정 비밀번호 설정하고 종료 | 한 번 | 없음 |

- 켜지는 순서: `db`·`redis`(healthy) → `migrate` → `role-passwords` → `api`(healthy) → `web`·`agent-worker`, `scheduler`
- 컨테이너 이름은 `container_name`으로 고정(`docker logs nol-api`). 에이전트를 나누면 서비스를 복사해 `nol-agent-<이름>`으로 더함.
- 기본으로 6개가 계속 켜짐(web·api·agent-worker·redis·db·scheduler) + 준비 작업 2개.
- 바깥 포트는 `.env`의 `NOL_DB_PORT`·`NOL_API_PORT`·`NOL_WEB_PORT`로 바꿈. `.env`의 `DB_HOST`·`DB_PORT`·`REDIS_URL`은 "내 컴퓨터에서 직접 실행"용이라 컨테이너에서는 `db`·`redis` 주소로 고정.
- 볼륨: `nol-db`(DB), `nol-state`(`route_quota.json`·`crowd_quota.json`·`info_quota.json`·`withdrawals.jsonl` — 기존 서버와 같은 파일 이름). 이름은 `NOL_DB_VOLUME`·`NOL_STATE_VOLUME`으로 바꿀 수 있음(기존 볼륨 이어 쓰기).

## 3. 예전 초안(`infra/deployment/`)과 달라진 점

| 항목 | 예전 (`infra/deployment/`) | 지금 (`docker/`) |
|---|---|---|
| 위치 | `infra/deployment/compose.yaml`, `backend.Dockerfile` | `docker/` 새로 구성. **infra는 그대로 둠**(AWS 계획·W64/W65 문서가 참조, 담당 신유빈·한태경). `nol-backend`는 `infra/deployment/set_role_passwords.py`를 그대로 가져다 씀 |
| 화면 | 없음 | `nol-frontend` 이미지 + `nol-web` |
| 에이전트 워커 | 백엔드 이미지, 선택 프로필 | 별도 `nol-agents` 이미지, 기본으로 켜짐 |
| Redis·scheduler | 선택 프로필 | 기본으로 켜짐, API에 `REDIS_URL` 연결 |
| api 설정 | 11개 빠짐 | `WEATHER_PROVIDER`, `TRANSIT_PROVIDER`, `SEOUL_SUBWAY_API_KEY`, `UTIC_ENABLED`, `UTIC_API_KEY`, `VISIT_FORECAST_PROVIDER`, `JWT_ISSUER`, `ROUTE_DEMO_SCENARIOS`, `OPENAI_API_KEY`, `WITHDRAWAL_LOG_PATH`, `CROWD_RECHECK_TOKEN` + `NOTICES_PROVIDER`·`BUS_CROWD_PROVIDER`·`OPENAI_MODEL`·`ASSISTANT_*` 추가 |
| 채팅 패키지 | `requirements.txt`만 설치 | `requirements-realtime.txt` 설치 |
| 이미지 이름·버전 | `noldaga-backend:local` 하나 | `nol-<이름>:<시각>` + `latest` |
| 실행 | 긴 `docker compose` 명령 | `build.sh`·`start.sh`·`stop.sh`·`restart.sh` |
| 사용량 기록 | `route.json` 등 | 서버와 같은 `route_quota.json`·`crowd_quota.json`·`info_quota.json` |

## 4. 사용법

```bash
cp .env.example .env                          # 처음 한 번, 값은 비공개로 받아 채움 (LF로 저장)
python3 infra/deployment/fill_env_secrets.py  # 빈 DB 비밀번호만 자동 채움 (처음 DB 만들기 전에만)
./docker/build.sh                             # 이미지 빌드
./docker/start.sh                             # 올리기
curl -fsS http://127.0.0.1:8000/api/v1/health # 확인: status ok, db ok, redis ok
./docker/stop.sh                              # 내리기 (데이터 유지)
```
- 되돌리기: `BACKEND_VERSION=<이전 시각> AGENTS_VERSION=<이전 시각> FRONTEND_VERSION=<이전 시각> ./docker/start.sh` (이전 이미지가 남아 있어야 하니 너무 빨리 지우지 않음)
- 로그: `docker logs -f nol-api`
- 장애 주입(오토힐링 시연): `docker exec nol-agent-worker python -c "import os; os.kill(1, 15)"` → 워커가 비정상 종료되고 `restart: unless-stopped`로 자동 재시작(`docker inspect -f '{{.RestartCount}}' nol-agent-worker`가 1 증가). `docker kill`/`docker stop`은 "직접 멈춤"으로 보고 다시 켜지 않음

**12/2 집 PC 시험 결과**(빈 DB 볼륨, 귀가·챗봇은 모의): 빌드 3개 41초(backend·agents 363MB, frontend 992MB) → `start.sh` 17초에 8개 모두 정상(마이그레이션 001~032 적용, 계정 설정, api·web·db·redis healthy) → `/api/v1/health` `status ok·db ok·redis ok` → 화면 `/`·`/festivals`·`/me`·`/recommendations`·화면 경유 API 200, 화면 경유 채팅 WebSocket 101 → scheduler 정기 작업 `status=ok` → `restart.sh` 후 마이그레이션 32개 모두 "건너뜀" → `stop.sh -v` 거부 확인 → 워커 장애 주입 후 자동 재시작(RestartCount 1) → `stop.sh` 2초(워커·scheduler에 `init: true`) → 이미지 기록에 `.env` 비밀값 0건.

## 5. 강사님 VM

| 항목 | 내용 |
|---|---|
| 서버 | 강사님 제공 VM (Ubuntu, 메모리 약 3.3GB + 스왑 4GB). **접속 정보는 비공개 채널로만** |
| 외부 포트 | SSH만. 화면·API는 SSH 터널(`ssh -N -L 3000:127.0.0.1:3000 …`)로 접속. 외부 공개가 필요하면 강사님께 요청 |
| 코드 기준 | `main` |
| 지금 | 학원 노트북 구성을 옮긴 스크립트 방식(`docker run`, 컨테이너 `noldaga-*`), 5분마다 GitHub 확인 |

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

## 8. PR #96 운영 반영 및 외부 API 한계 (2026-12-29)

- **PR #96 (`ec14a149`) 배포 결과**: UTIC 비재시도 오류(`resultCode=03` 허용 IP 미등록, `02` 인증키 오류)에 600초 쿨다운(`UTIC_NON_RETRYABLE_COOLDOWN_S=600`)과 `asyncio.Lock` 동시성 제어를 적용하고, 관리자 API 연동 상태(`/admin/operations/api-status`)에 `config_state`·`call_availability`·`error_summary`·`cooldown_until` 구분을 반영했다.
- **UTIC AWS 운영 상태·한계**: AWS 환경은 UTIC 허용 IP 미등록(`03`)으로 인해 `UTIC_ENABLED=false` 비활성화 상태를 유지한다. 쿨다운 상태와 스냅샷은 API 프로세스 메모리에 보관되므로 컨테이너 재시작 시 초기화되며, 다중 워커 구성 시 워커별 독립 보관·호출 배수 한계가 있다.
- **별도 개선 과제 (서울시 버스 fan-out)**: `real_festival_info.py`의 `_seoul_bus()`는 정류장당 `getStationByUid` 1회 후 매칭된 모든 노선($N$개)에 `getArrInfoByRouteAll`을 병렬 호출한다(화면 기본 `limit=3` 기준 최대 `3×(1+N)`회, API 기본 `limit=10` 기준 최대 `10×(1+N)`회, 일일 한도 각 1,000회). 추후 노선 수 상한 또는 지연 조회로 별도 개선한다.
