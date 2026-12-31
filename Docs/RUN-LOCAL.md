# 놀다가 로컬 실행 가이드 (Docker, Ubuntu / WSL)

> 대상: 팀원 누구나 · 환경: **Ubuntu 리눅스**(Windows는 WSL2 Ubuntu) · 작성 2026-12-02 권오현
> 결과: 내 컴퓨터에서 **화면·API·DB·Redis·에이전트 워커·정기 작업** 전체가 Docker로 뜹니다.
> 자세한 구조는 [`docker/README.md`](../docker/README.md), 설정 변수는 [환경설정 가이드](3team/환경설정_가이드.md)를 봅니다.

## 한눈에 보기

```bash
git clone https://github.com/yubeenjjang/Final3team.git ~/Final3team   # 1. 받기 (WSL 홈 아래!)
cd ~/Final3team
cp .env.example .env                                                   # 2. 설정 파일
./docker/start.sh                                                      # 3. 실행 — 끝 (시험용 팀 데이터 자동 복원)
```

브라우저에서 **http://localhost:3000** 을 엽니다. 처음 한 번은 이미지를 만드느라 몇 분 걸립니다.

---

## 0. 준비 (처음 한 번)

### 0-1. Windows라면 WSL2 Ubuntu

PowerShell(관리자)에서 실행하고 재부팅합니다. 이미 Ubuntu가 있으면 넘어갑니다.

```powershell
wsl --install -d Ubuntu
```

이후 모든 명령은 **Ubuntu 터미널**에서 실행합니다.

> ⚠ 저장소는 반드시 **WSL 홈(`~/`) 아래**에 받습니다. `/mnt/c/...`(Windows 드라이브)에 Windows용 Git으로 받으면 줄바꿈이 CRLF로 바뀌어 스크립트가 `$'\r': command not found`로 실패하고, 속도도 매우 느립니다.

### 0-2. Docker 설치 (Ubuntu 안)

Docker 공식 저장소로 설치합니다(집 PC Ubuntu 26.04에서 이 방식으로 동작 확인).

```bash
sudo apt-get update
sudo apt-get install -y ca-certificates curl git
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "${UBUNTU_CODENAME:-$VERSION_CODENAME}") stable" \
  | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null
sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo usermod -aG docker $USER     # sudo 없이 docker 쓰기
```

**터미널을 닫았다가 다시 열고** 확인합니다.

```bash
docker run --rm hello-world       # "Hello from Docker!" 가 나오면 성공
docker compose version            # Docker Compose version v2 이상
docker buildx version             # 있어야 함 (이미지 빌드에 사용)
```

- Docker Desktop(Windows)의 **WSL 연동**을 켜서 써도 됩니다. 이 경우 위 설치는 건너뜁니다.
- `Cannot connect to the Docker daemon` 이 나오면: `sudo service docker start` (WSL에서 systemd가 꺼져 있는 경우)

### 0-3. 메모리 (Windows만)

화면 이미지를 만들 때 메모리를 꽤 씁니다. WSL 메모리가 4GB 미만이면 `C:\Users\<내 계정>\.wslconfig` 에 아래를 넣고 PowerShell에서 `wsl --shutdown` 후 Ubuntu를 다시 엽니다.

```ini
[wsl2]
memory=6GB
```

---

## 1. 저장소 받기

```bash
cd ~
git clone https://github.com/yubeenjjang/Final3team.git
cd Final3team
git switch main          # 팀 통합본
```

이미 받아 두었다면 `git pull` 로 최신 `main`을 받습니다.

## 2. 설정 파일 `.env` 만들기

```bash
cp .env.example .env
```

- **이것만으로 실행됩니다.** DB 비밀번호 3개와 `JWT_SECRET`은 비어 있으면 처음 `start.sh` 때 무작위 값으로 자동으로 채워집니다(내 컴퓨터 DB 전용이라 사람마다 달라도 됨).
- 설정은 **저장소 맨 위 `.env` 하나**만 씁니다. `docker/compose/.env`는 이 파일을 가리키는 링크로 스크립트가 자동으로 만듭니다.
- `.env`는 **Git에 올라가지 않습니다.** 채널·문서·커밋에 값을 쓰지 마세요.
- 편집기로 열어 고칠 때는 **LF 줄바꿈**으로 저장합니다(VS Code 오른쪽 아래 `CRLF` → `LF`). CRLF면 `start.sh`가 멈추고 알려 줍니다.

### API 키를 넣으면 실제 데이터로 바뀌는 기능

키가 비어 있으면 해당 기능만 **모의 데이터**로 동작합니다. 실제 데이터가 필요하면 키 값을 팀 비공개 경로(DM)로 받아 `.env`에 채웁니다.

| 기능 | `.env` 이름 | 키 없이 |
|---|---|---|
| 축제 검색·상세, 회원가입·로그인, 기본 추천, 동행·친구·채팅 | (키 불필요, DB 사용) | ✅ 실제 동작 |
| 날씨·방문 예측·버스 혼잡 | `DATA_GO_KR_SERVICE_KEY` + 각 `*_PROVIDER=real` | 모의 |
| 서울 인파·도로·교통 돌발(TOPIS) | `SEOUL_OPEN_API_KEY` + `CROWD_PROVIDER=real` 등 | 모의 (UTIC는 허용 IP 제약으로 `UTIC_ENABLED=false` 기본) |
| 지하철 도착 | `SEOUL_SUBWAY_API_KEY` | 모의 |
| 주변 시설·귀가 2차 | `KAKAO_REST_API_KEY` (`ROUTE_KAKAO_LOCAL_DAILY_LIMIT` 로컬 1,000 / 운영 10,000) | 모의 |
| 지도 표시 | `NEXT_PUBLIC_KAKAO_JS_KEY` | 카카오 지도 대신 OpenStreetMap 지도 |
| 귀가 경로(TMAP) | `TMAP_APP_KEY` + `ROUTE_PROVIDER=real` | 모의 (**팀 전체 하루 10회**, 운영 1회 제한 — 로컬은 `mock` 유지) |
| AI 챗봇 (기본 / Supervisor / RAG) | `OPENAI_API_KEY` + `ASSISTANT_PROVIDER=db`(워커 큐) 또는 `openai` | 모의 답변 (비용 발생 — 필요할 때만) |

- **Supervisor·RAG·MCP 활성화 조건**: `ASSISTANT_PROVIDER=db`와 `OPENAI_API_KEY`가 필요하며, Supervisor는 `ASSISTANT_SUPERVISOR_ENABLED=true`, RAG는 `ASSISTANT_RAG_ENABLED=true`·`ASSISTANT_RAG_EMBEDDING_VERSION`·`ASSISTANT_RAG_MAX_DISTANCE=0.35`와 함께 DB에 승인된 RAG 문서·임베딩(`rag_documents`·`rag_chunks`)이 적재되어 있어야 동작합니다. MCP는 현재 운영·로컬 모두 비활성화 상태입니다.
- `NEXT_PUBLIC_*`(지도 키 등)를 바꾸면 화면을 다시 빌드해야 합니다: `./docker/build.sh frontend && ./docker/restart.sh`
- 카카오 지도 키는 **카카오 콘솔에 등록된 주소**에서만 동작합니다. 로컬은 `http://localhost:3000` 으로 접속하세요.

## 3. 팀 데이터 (시험용 백업 — 따로 할 일 없음)

저장소에 **개인정보를 지운 시험용 백업** `docker/backup/db-backup-YYMMDD-hhmm-test.sql(.gz)`이 들어 있습니다. 처음 실행할 때 DB가 비어 있으면 이 파일로 **자동 복원**합니다.

| 들어 있는 것 | 내용 |
|---|---|
| 스키마·마이그레이션 | **DB041 완료 스냅샷**(`db-backup-261230-1625-test.sql.gz`, 약 2.8 MB, SHA-256 `5a0becd32283b0068829d44dbca5db98d4920788a19b3a2a592f9adce78bfcfe`). `./docker/start.sh`가 자동 선택해 복원함 (회귀용 DB032 SHA-256 `32d7f8855154f5827725e95a3768e293aa9ac9ba365e7081ff7158f93afd4628`) |
| 공공 데이터·추천 | 축제 897건(DB 전체; 공개 API 조회 기준 884건 — `review_status='approved'` 및 `published_at IS NOT NULL` 조건에 해당하지 않는 미승인·비공개 13건 제외), 주변 시설 20,313건, 최신 5유형·추천 태그(`festival_tags`) 4,790건, 축제 원문·출처·변경 기록 |
| 팀 자체 RAG 데이터 | 팀 자체 작성 승인 RAG 문서 5건·청크 85건(임베딩 85/85 포함, `approved_by=NULL`) |
| 시험 계정 3개 | `test1@example.com`·`test2@example.com`·`test3@example.com` / 비밀번호 `Noldaga2026!` / 닉네임 시험사용자1~3 |
| 시험 활동 | 친구(1↔2, 1↔3), 1:1 채팅(1↔2), 시험용 동행 모집글(1 작성·3 참여)과 단체 채팅, 찜 2개 |
| 빠진 것 | 실제 회원·관리자·프로필·채팅·동행·친구·알림·신고·귀가 요청·TMAP 응답·운영 로그, `festival_trends`(0건), 재배포 제한 외부 RAG 문서 |

- 실제 회원 데이터가 든 백업(`db-backup-YYMMDD-hhmm.sql`, `-test` 없음)은 **Git에 올리지 않습니다**. 꼭 필요하면 오현에게 비공개로 받아 `docker/backup/`에 넣고 `RESTORE_FILE=docker/backup/<파일> ./docker/start.sh`로 지정합니다. 이 파일은 다른 곳에 올리거나 공유하지 마세요.
- 자동 복원은 파일 이름의 시각이 가장 늦은 백업을 고릅니다. 시험용 백업이 더 새것이면 시험용으로 복원됩니다.
- 시험 계정으로 로그인한 직후에는 유형 선호가 아직 저장돼 있지 않아 맞춤 추천(`/api/v1/festivals/recommended`)이 기본 fallback(`all_festivals`)으로 동작합니다. 화면에서 유형을 선택하면 맞춤 추천이 반영됩니다.

## 4. 실행

```bash
./docker/start.sh
```

처음 실행 때 자동으로 하는 일:
1. `.env`의 빈 비밀값(DB 비밀번호 3개·`JWT_SECRET`)을 무작위로 채움
2. 이미지 3개(`nol-backend`·`nol-agents`·`nol-frontend`)가 없으면 빌드 (몇 분)
3. DB가 비어 있으면 `docker/backup/`의 최신 백업으로 복원
4. 서비스 시작: `db`·`redis` → `migrate` → `role-passwords` → `api` → `web`·`agent-worker`, `scheduler`

마지막에 아래처럼 6개가 보이면 성공입니다(`migrate`·`role-passwords`는 준비만 하고 끝나므로 목록에 없어도 정상).

```
nol-agent-worker   Up
nol-api            Up (healthy)    127.0.0.1:8000->8000/tcp
nol-db             Up (healthy)    127.0.0.1:5432->5432/tcp
nol-redis          Up (healthy)
nol-scheduler      Up
nol-web            Up (healthy)    127.0.0.1:3000->3000/tcp
```

### 선택 구성 별도 실행 (Auto-Healing · F-1 격리 시험 · 호스트 리소스 모니터링)

기본 `./docker/start.sh`에는 아래 선택 구성이 포함되지 않으므로 필요할 때 별도로 기동합니다.
(로컬 기본 실행에서는 `APP_ENV=local`이므로 `nol-scheduler`의 외부 수집 작업 3종이 자동 비활성화됩니다. `SCHEDULER_EXTERNAL_JOBS_ENABLED=true`로 명시한 경우에만 외부 수집이 실행됩니다.)

```bash
# 1) Auto-Healing 워커 (healing 프로필)
docker compose -p nol --env-file .env -f docker/compose/compose.yaml \
  --profile healing up -d healing-worker

# 2) 로컬 모의 복구 시험 조건:
#    - DB041 시험 계정은 모두 일반 사용자(user)이므로 별도 관리자(admin) 계정이 필요합니다.
#      아래 명령으로 시험 계정을 admin으로 승격한 뒤 다시 로그인해 토큰을 재발급받으세요.
docker exec -it nol-db psql -U postgres -d noldaga \
  -c "UPDATE profiles SET role = 'admin' WHERE user_id = (SELECT user_id FROM users WHERE email = 'test1@example.com');"
#    - .env에 APP_ENV=local, HEALING_LAB_ENABLED=true, ROUTE_PROVIDER=mock (Compose 내부 DB_HOST=db) 설정 필요.

# 3) 운영 격리 F-1 제어 스택 (APP_ENV=prod + HEALING_WORKER_TRIAL_TOKEN, HEALING_TRIAL_DB_* 설정 시 활성화)
docker compose -p nol --env-file .env \
  -f docker/compose/compose.yaml -f docker/compose/compose.worker-trial.yaml \
  up -d

# 4) 호스트 리소스 모니터링 (Prometheus + Node Exporter, 자세한 내용은 docker/README.md)
HOST_METRICS_SOURCE=wsl docker compose -p nol --env-file .env \
  -f docker/compose/compose.yaml -f docker/compose/compose.host-metrics.yaml \
  up -d --no-deps node-exporter prometheus api web
```

### Docker 없이 모의 데이터로 잠깐 켜 보기

DB 없이 화면만 볼 때 씁니다. [uv](https://docs.astral.sh/uv/)와 Node.js 26이 필요하고, 축제는 모의 데이터로 나옵니다. `.env.example`은 DB를 쓰는 설정이라, 아래처럼 `FESTIVAL_DATA=mock AUTH_PROVIDER=mock`을 붙이지 않으면 API 상태가 503으로 나옵니다.

```bash
# 터미널 1: API
cd backend
FESTIVAL_DATA=mock AUTH_PROVIDER=mock uv run --python 3.14 --with-requirements api/requirements.txt uvicorn api.main:app --port 8000

# 터미널 2: 화면
cd frontend
npm ci
npm run dev
```

브라우저에서 http://localhost:3000 을 엽니다. 끌 때는 두 터미널에서 `Ctrl+C`를 누릅니다. Docker로 이미 켜 두었다면 포트가 겹치므로 `./docker/stop.sh`로 먼저 내립니다.

## 5. 확인

| 확인 | 방법 | 정상 |
|---|---|---|
| 화면 | 브라우저 http://localhost:3000 | 홈·축제 목록이 보임 |
| API 상태 | `curl -s http://127.0.0.1:8000/api/v1/health` | `"status":"ok","db":"ok","redis":"ok"` |
| API 문서 | http://localhost:8000/docs | Swagger 화면 |
| 축제 데이터 | `curl -s "http://127.0.0.1:8000/api/v1/festivals?page_size=1"` | `"total": 884` (DB 전체 897건 중 미승인·비공개 13건 제외), `"is_mock": false` |

## 6. 평소 사용

| 하고 싶은 것 | 명령 |
|---|---|
| 내리기 (데이터 유지) | `./docker/stop.sh` |
| 다시 올리기 | `./docker/start.sh` |
| 최신 `main` 받아서 반영 | `git pull` → `./docker/build.sh` → `./docker/restart.sh` |
| 내가 고친 코드 반영 | `./docker/build.sh` (또는 `./docker/build.sh backend` 처럼 일부만) → `./docker/restart.sh` |
| 로그 보기 | `docker logs -f nol-api` (화면: `nol-web`, DB: `nol-db`, 워커: `nol-agent-worker`) |
| 상태 보기 | `docker ps --filter name=nol-` |
| 이전 버전으로 되돌리기 | `docker images 'nol-*'` 로 버전 확인 → `BACKEND_VERSION=261202-1550 ./docker/start.sh` |
| DB에 직접 접속 | `docker exec -it nol-db psql -U postgres -d noldaga` |

- 이미지 이름: `nol-<이름>:<빌드 시각 YYMMDD-hhmm>` + `latest`. 빌드할 때마다 새 버전이 남습니다. 디스크가 부족하면 오래된 것만 `docker rmi nol-frontend:<버전>` 으로 지웁니다.
- 코드만 바꾸고 `build.sh` 없이 `restart.sh`만 하면 **예전 이미지 그대로** 뜹니다.

## 7. 문제 해결

| 증상 | 원인 → 해결 |
|---|---|
| `$'\r': command not found` | 저장소가 CRLF로 받아짐 → WSL 홈(`~/`)에 다시 `git clone` |
| `.env 이 CRLF(Windows) 줄바꿈입니다` | `.env`를 LF로 다시 저장 (`sed -i 's/\r$//' .env`) |
| `permission denied ... docker.sock` | docker 그룹 미적용 → 터미널 다시 열기 (그래도 안 되면 `newgrp docker`) |
| `Bind for ...:5432 failed: port is already allocated` (주소는 `0.0.0.0` 또는 `127.0.0.1`) | 내 컴퓨터에 다른 PostgreSQL이 5432 사용 → `.env`에 `NOL_DB_PORT=5433` (API·화면은 `NOL_API_PORT`·`NOL_WEB_PORT`) |
| `DB 볼륨 'nol-db'이 이미 있는데 .env의 POSTGRES_PASSWORD가 비어 있습니다` | `.env`를 새로 만들어 예전 비밀번호를 잃음 → 예전 `.env`의 값을 넣기. 예전 데이터가 필요 없으면 아래 "처음부터 다시" |
| `nol-api`가 `unhealthy` | `docker logs nol-api` 확인. DB 접속 오류면 `docker logs nol-role-passwords`·`nol-migrate` 확인 |
| 카카오 지도 대신 OpenStreetMap이 나옴 | `NEXT_PUBLIC_KAKAO_JS_KEY` 비어 있음, 또는 `localhost:3000`이 아닌 주소로 접속. 키를 넣었으면 `./docker/build.sh frontend && ./docker/restart.sh` |
| 축제가 0건 | 백업 없이 시작함(`docker/backup/`의 `-test.sql`이 없음) → `git pull`로 받은 뒤 아래 "처음부터 다시" |
| 빌드 중 멈추거나 `Killed` | WSL 메모리 부족 → 0-3 참고 |

### 처음부터 다시 (내 컴퓨터 DB를 지우고 백업으로 새로 시작)

> ⚠ **내 컴퓨터의 docker DB 데이터가 모두 지워집니다**(내가 가입시킨 시험 회원 등). 팀 공용 데이터는 백업 파일·공용 서버에 있으므로 영향이 없습니다.

```bash
./docker/stop.sh
docker volume rm nol-db           # DB 데이터 삭제 (되돌릴 수 없음)
./docker/start.sh                 # 빈 DB → docker/backup/의 최신 백업으로 자동 복원
```

`./docker/stop.sh`는 실수 방지를 위해 `-v`(볼륨 삭제)를 막아 두었습니다. `docker compose down -v`도 쓰지 마세요.

## 8. 혼잡 기능 원본 데이터 준비

빌드에는 Bash 4 이상과 `flock`이 필요합니다. macOS에서는 `brew install bash flock` 후 `export PATH="$(brew --prefix)/bin:$PATH"`를 실행하세요.

새 체크아웃의 `output/.gitkeep`이 기본 bind 경로를 보장합니다. 아래 자료는 해당 혼잡 근거에 필요하지만 기본 서비스 기동에는 필요하지 않습니다. 팀이 검수한 원본과 출처 목록을 담당자에게 받아 파일명을 유지해 배치하세요. 원본은 Git에 추가하지 않습니다.

| 자료 | 호스트 기본 경로 / 변경 변수 | 용도 |
|---|---|---|
| Step45 묶음, S-DoT 관측 CSV, 9호선 2026 혼잡도 XLSX | 기본 `output/` 바로 아래 / `NOL_SDOT_CSV_DIR` | 과거 시간대 비교와 보행 보조 근거. `ROUTE_STEP45_DATA_DIR` 기본값은 `/app/noldaga-data/open_data/step45` |
| S-DoT 센서 위치 XLSX | 기본 `output/seoul_sdot_sensor_locations_2025-11-13.xlsx` / `NOL_SDOT_LOCATION_DIR` | 센서 위치 매핑. `ROUTE_SDOT_LOCATIONS_FILE` 기본값은 `/app/noldaga-data/sdot_source/seoul_sdot_sensor_locations_2025-11-13.xlsx` |
| 서울 BIS 노선·정류장·링크·노드 CSV | 예: `output/road_source/` / `NOL_ROAD_SOURCE_DIR` | 버스 노선·승하차 시설 검증에 필요. `bus_routes.csv`, `bus_stops.csv`, `bus_route_links.csv`, `bus_route_nodes.csv`를 배치하고 `ROUTE_ROAD_SOURCE_DIR=/app/noldaga-data/road_source` 설정 |
| TOPIS 도로 링크·기점 수요 자료 | BIS 폴더의 `service_links.csv`, `service_link_vertices.csv`, `standard_links.csv`, Step45의 `250_ORGN_CT_*.zip` | 선택 참고 자료. TOPIS 자료 경로는 `ROUTE_TOPIS_ROAD_DATA_DIR`에 지정. 기본 혼잡 적음 판정에는 필요하지 않음 |
| 지하철 기본 탑승 혼잡도·방향 자료 | 이미지의 `backend/api/data/` | 기본 자료는 이미지에 포함. 별도 마운트 없이 사용하며 위 9호선 XLSX는 우선 자료로 사용 |

호스트 경로를 변경할 때는 디렉터리를 미리 만든 뒤 `.env`의 `NOL_*` 변수에 절대 경로를 적고 API 컨테이너 사용자(UID 10001)가 디렉터리를 탐색하고 파일을 읽을 수 있게 하세요. 예를 들어 기존 Step45 묶음을 `output/open_data/step45/`에 유지한다면 `NOL_SDOT_CSV_DIR`에 해당 폴더의 절대 경로를 적습니다. `ROUTE_*` 변수는 컨테이너 내부 경로입니다. DB 비밀번호 항목을 채운 뒤 `docker compose --env-file .env -f docker/compose/compose.yaml config --quiet`로 설정을 확인할 수 있습니다.

실시간 지역 혼잡 모드에는 CityData 공급원 설정과 `SEOUL_OPEN_API_KEY`가 필요합니다. CityData가 지연되면 API 쪽 3초 제한으로 관측을 얻지 못할 수 있습니다. `nol-api` 로그의 `nearby_diag`에서 `nearby_reason`을 확인하세요. 유효 관측 부족, 동일 관측 구역, 연결 검증 실패 등은 추천 보류 사유입니다. 위 과거 자료를 배치해도 실시간 관측을 대체하지 않습니다.

시연 프로필은 `ROUTE_PROVIDER=real`, `CROWD_PROVIDER=real`, `KAKAO_ACCESS_WALK_ENABLED=true`와 팀에서 발급한 카카오·서울시 키가 필요합니다. TMAP 없이 검증하려면 `ROUTE_TMAP_DAILY_LIMIT=0`으로 설정하세요. `ROUTE_KAKAO_DAILY_LIMIT`, `ROUTE_KAKAO_LOCAL_DAILY_LIMIT`, `ROUTE_KAKAO_WALK_DAILY_LIMIT`, `CROWD_SEOUL_DAILY_LIMIT`은 로컬 상한이며 공급사 계정 잔여량은 별도로 확인합니다. `NOL_STATE_VOLUME`을 유지하면 로컬 사용 기록을 이어 쓸 수 있습니다.

### 기본 로컬 실행 vs 전체 혼잡 기능 재현 조건

| 구분 | 필요한 준비 | 동작 범위 |
|---|---|---|
| **기본 로컬 실행** | `.env` 생성(`cp .env.example .env`) + `./docker/start.sh` | 축제 검색·상세, 회원/로그인, 추천(5유형), 동행·채팅, 기본 지하철 통계(이미지 내장), 모의 혼잡/경로 |
| **공개 데이터(`r3`) 추가** | 아래 `data-v2026.12.30-r3` 배치 + `NOL_SDOT_CSV_DIR` 설정 | 9호선 2020~2026 혼잡도 우선 참조, S-DoT 주간 유동인구 원본 적재, 버스 승하차(`OA-12913`) 참고 |
| **전체 혼잡 기능 재현** | 위 `r3` + 아래 **제외 자료(필수 항목)** 수동 배치 + 외부 API 키(`SEOUL_OPEN_API_KEY`, `KAKAO_REST_API_KEY` 등) 및 `ROUTE_PROVIDER=real`·`CROWD_PROVIDER=real` | 실시간 서울 인파·도로 소통, S-DoT 센서 위치 기반 보행 보조, BIS 버스 노선/승하차 시설 검증 |

### GitHub Release로 혼잡 원본 데이터 받기 (공개 재배포 허용분)

- **웹 다운로드**: [data-v2026.12.30-r3 릴리스](https://github.com/yubeenjjang/Final3team/releases/tag/data-v2026.12.30-r3)에서 `noldaga-data.tar.gz` (35 MB) 다운로드 (공식 URL·이용허락범위 제한 없음 입증 11개 원본 + 매니페스트 2개, 총 13개 파일: S-DoT 주간 CSV 5개 + 9호선 2020~2026 자료 5개 + 버스 승하차 `OA-12913` 1개 + 매니페스트 2개)
- **주의**: 이미 `~/work/noldaga-data` 폴더가 있다면 덮어쓰지 말고 먼저 백업하거나 다른 경로에 풀어 확인하세요.

```bash
# 1) 다운로드 (gh CLI 또는 curl 중 하나 선택)
gh release download data-v2026.12.30-r3 -R yubeenjjang/Final3team -p noldaga-data.tar.gz -D /tmp
# 또는:
# curl -fSL https://github.com/yubeenjjang/Final3team/releases/download/data-v2026.12.30-r3/noldaga-data.tar.gz -o /tmp/noldaga-data.tar.gz

# 2) 아카이브 SHA-256 검증
echo "2058838347cb1d585e07a2b6b263b899b38fd125746fde8ede11af17be50316f  /tmp/noldaga-data.tar.gz" | sha256sum -c -

# 3) 기존 폴더가 없을 때만 압축 해제 및 내부 체크섬(13개 + README/SOURCES) 확인
test ! -e ~/work/noldaga-data && mkdir -p ~/work && tar -xzf /tmp/noldaga-data.tar.gz -C ~/work
cd ~/work/noldaga-data && sha256sum -c SHA256SUMS
```

저장소 루트 `.env`에 아래 경로를 추가합니다(`<사용자>`를 본인 WSL 계정명으로 변경):

```env
NOL_SDOT_CSV_DIR=/home/<사용자>/work/noldaga-data/open_data/step45
```

- **제외 자료별 수동 확보·배치 안내** (권리 제한 또는 개별 변환 이력 미입증으로 공개 릴리스에서 제외):

| 제외 자료 | 필수/선택 (전체 혼잡 재현 기준) | 공식 다운로드 URL | 호스트 배치 경로 / `.env` 변수 | 수동 인계 방법 |
|---|---|---|---|---|
| S-DoT 센서 위치 XLSX (`seoul_sdot_sensor_locations_2025-11-13.xlsx`) | **필수** (S-DoT 보행 보조 매핑) | [서울 열린데이터광장 OA-22832](https://data.seoul.go.kr/dataList/OA-22832/S/1/datasetView.do) | `~/work/noldaga-data/sdot_source/` (`NOL_SDOT_LOCATION_DIR`) | 공식 페이지 직접 확보 또는 팀 비공개 인계 |
| 서울 BIS 6종 (`bus_routes`, `bus_stops`, `bus_route_links`, `bus_route_nodes`, `bus_route_stops`, `bus_route_coordinates`) | **필수** (버스 노선·승하차 시설 검증) | [서울시 버스운행정보](https://data.seoul.go.kr/dataList/19/literacyView.do) | `~/work/noldaga-data/road_source/` (`NOL_ROAD_SOURCE_DIR` + `ROUTE_ROAD_SOURCE_DIR=/app/noldaga-data/road_source`) | 공식 페이지 직접 확보 또는 팀 비공개 인계 |
| TOPIS 도로 링크 3종 (`service_links`, `service_link_vertices`, `standard_links`) | 선택 (도로 링크 참고) | [OA-15060](https://data.seoul.go.kr/dataList/OA-15060/F/1/datasetView.do), [OA-15061](https://data.seoul.go.kr/dataList/OA-15061/S/1/datasetView.do) | `~/work/noldaga-data/road_source/` (`ROUTE_TOPIS_ROAD_DATA_DIR`) | 공식 페이지 직접 확보 또는 팀 비공개 인계 |
| 서울 생활인구 `250_ORGN_CT_20261205~09.zip` (5개) | 선택 (행정동 기점 수요 참고) | [서울 열린데이터광장 OA-22850](https://data.seoul.go.kr/dataList/OA-22850/A/1/datasetView.do) | `~/work/noldaga-data/open_data/step45/` (`NOL_SDOT_CSV_DIR`) | 서울·KT 공동 권리·재배포 제한 — 공식 페이지에서 개별 직접 다운로드만 허용 |
| `OA22522_250930.csv`, `metro_passengers_20251231.csv`, `metro_*.csv` 3종 | 선택 (분석·교차검증용) | [OA-22522](https://data.seoul.go.kr/dataList/OA-22522/F/1/datasetView.do), [OA-12914](https://data.seoul.go.kr/dataList/OA-12914/S/1/datasetView.do) | `~/work/noldaga-data/open_data/` (및 `step42/`) | 공식 페이지 직접 확보 또는 팀 비공개 인계 |
| OSM 보행망 (`seoul-non-military.osm.pbf`, `osm_walk_seoul_v1.sqlite`) | 선택 (오프라인 보행망 분석) | [Geofabrik South Korea](https://download.geofabrik.de/asia/south-korea.html) ([ODbL 1.0](https://www.openstreetmap.org/copyright)) | `~/work/noldaga-data/open_data/` | 공식 미러에서 직접 다운로드 후 로컬 생성 |

### 컴퓨터 초기화 전 별도 보관 자료

- 개인/팀 외부 API 키 7종(`OPENAI_API_KEY`, `TMAP_APP_KEY`, `KAKAO_REST_API_KEY`, `NEXT_PUBLIC_KAKAO_JS_KEY`, `SEOUL_OPEN_API_KEY`, `SEOUL_SUBWAY_API_KEY`, `DATA_GO_KR_SERVICE_KEY`) 및 실제 운영 `.env`
- 공개 재배포 제한 자료: `250_ORGN_CT_20261205~09.zip` (`OA-22850`), 외부 저작권 제한 RAG 원본 문서

### 기존 DB041에서 귀갓길 혼잡 기능 실행

기존 시연 DB의 볼륨 이름을 `.env`의 `NOL_DB_VOLUME`에, 호출 기록을 유지할 볼륨을 `NOL_STATE_VOLUME`에 지정합니다. 기존 DB에는 공개 승인된 축제의 좌표가 필요합니다. 별도 데이터베이스 마이그레이션은 없으며, 기본 관측 구역·역 카탈로그와 지하철 기본 통계는 이미지에 들어 있습니다.

WSL은 Ubuntu 홈의 Linux 파일시스템에서 실행합니다. macOS에서 Docker Desktop이 공유하는 경로를 사용하고, Bash와 flock 설치 방법은 위 안내를 따릅니다. `NOL_RESTORE=0`은 자동 백업 복원만 끄므로 먼저 기존 볼륨을 확인합니다.

```bash
docker volume inspect <기존_DB_볼륨>
docker compose --env-file .env -f docker/compose/compose.yaml config --quiet
./docker/build.sh backend agents frontend
NOL_RESTORE=0 ./docker/start.sh
```

## 9. 지켜 주세요

- `.env`와 실제 회원 데이터 백업(`docker/backup/`의 `-test`가 아닌 파일)은 **절대 Git·채널·문서에 올리지 않습니다**(둘 다 Git 제외로 막혀 있음). Git에는 개인정보를 지운 `-test.sql`만 올라갑니다.
- TMAP(`ROUTE_PROVIDER=real`)·OpenAI(`ASSISTANT_PROVIDER=openai`)를 켤 때는 **팀에 먼저 알립니다**(하루 10회 한도·비용).
- 이 구성은 **각자 컴퓨터 전용 DB**를 씁니다. 여기서 만든 회원·채팅은 다른 사람·공용 서버에 보이지 않습니다.
- 포트는 내 컴퓨터(`127.0.0.1`)에만 열립니다. 외부에 열지 않습니다.
