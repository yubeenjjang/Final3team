# 놀다가(NOLDAGA) CI/CD 운영 및 GitHub 수동 설정 가이드

> 기준: `8877822` 보완분 · 대상 파일: `.github/workflows/ci.yml`, `.github/workflows/cd.yml`, `.github/CODEOWNERS`, `docker/deploy.sh`
> 이 문서는 저장소 코드만으로 강제할 수 없는 **GitHub 웹 UI 수동 설정 절차**와 **운영 보안 원칙**을 정리한다.

---

## 1. CI / PR 보호 규칙 (GitHub 수동 설정)

### 1.1 저장소 기본 병합 설정
- **Settings → General → Pull Requests**
  - `Allow auto-merge`: **체크(활성화)** → 팀장 승인 + 필수 CI 4종 통과 시 자동 병합.
  - `Automatically delete head branches`: 팀 정책에 따라 선택(개인 장기 브랜치 유지 시 해제 권장).

### 1.2 `main` 브랜치 Rulesets (2개 분리 구성 — 팀장 본인 PR 예외와 우회 방지 양립)

GitHub는 PR 작성자의 자기 승인을 금지한다. 클래식 Branch Protection에서 관리자 우회를 허용하면 팀장이 CI까지 우회할 위험이 생기므로, **Repository Rulesets 2개**로 분리한다.

- **Ruleset 1: `main-strict-ci-no-bypass` (예외 없음)**
  - Target branch: `main` (Default branch)
  - Enforcement status: `Active`
  - **Bypass list: 비워 둠(NONE)** — 팀장 포함 누구도 `main` 직접 push 및 CI 우회 불가.
  - Rules:
    - `Restrict deletions` ✅
    - `Block force pushes` ✅
    - `Require a pull request before merging` ✅ (`Required approvals: 0`, 실제 승인은 Ruleset 2에서 강제)
    - `Require status checks to pass` ✅
      - `Require branches to be up to date before merging` ✅
      - 필수 검사 4종 등록: `backend`, `frontend`, `compose`, `backend-db`

- **Ruleset 2: `main-review-gate` (팀장 본인 PR만 승인 예외)**
  - Target branch: `main`
  - Enforcement status: `Active`
  - **Bypass list**: Repository Admin(팀장 `@yubeenjjang`) — **Only for pull requests**
  - Rules:
    - `Require a pull request before merging` ✅
      - `Required approvals`: `1`
      - `Dismiss stale pull request approvals when new commits are pushed` ✅
      - `Require review from Code Owners` ✅ (`.github/CODEOWNERS`의 `* @yubeenjjang` 적용)

> **동작 결과**:
> - 모든 팀원 PR: CI 4종 통과 + `@yubeenjjang` 승인 후 자동 병합(Auto-merge).
> - 팀장 본인 PR: `main` 직접 push 불가, CI 4종 통과 필수(Ruleset 1), 자기 승인 불가 제약만 Ruleset 2 예외로 해소.
> - `main` 병합 직후: `ci.yml`의 `push: branches: [main]`이 자동 실행되어 최종 CI 이력을 생성(`cancel-in-progress: false`).

---

## 2. CD / `production` Environment 수동 설정

### 2.1 이중 승인 제거 및 Secrets 보호
- **Settings → Environments → `production`**
  - `Required reviewers`: **설정하지 않음(해제)**
    - 이유: 팀장이 `workflow_dispatch`를 수동 실행한 뒤 다시 승인 버튼을 누르는 이중 승인(또는 `Prevent self-review` 충돌)을 제거한다.
  - `Deployment branches and tags`: **Selected branches → `main`만 허용**
    - 이유: 피처 브랜치에서 `cd.yml`을 변조해 `production` Secrets를 탈취하는 경로를 원천 차단한다.
  - **다중 방어선**: `cd.yml`은 `gate` 잡(Secrets 미접근)에서 `github.ref == refs/heads/main`, `github.actor`/`github.triggering_actor` 팀장 일치, `target_sha == 최신 origin/main`, CI 4종(`backend`, `frontend`, `compose`, `backend-db`) 성공을 모두 확인한 뒤에만 `deploy` 잡(`environment: production`)으로 진입한다.

### 2.2 Environment Secrets & Variables 등록 (AWS SSM + GitHub OIDC)

| 구분 | 이름 | 설정 위치 | 설명 |
|---|---|---|---|
| Secret | `AWS_DEPLOY_ROLE_ARN` | Environment `production` | GitHub OIDC 신뢰 정책이 연결된 배포 전용 IAM Role ARN |
| Secret | `AWS_EC2_INSTANCE_ID` | Environment `production` | 운영 EC2 인스턴스 ID (`i-...`, 문서·코드 기재 금지) |
| Variable | `AWS_REGION` | Repository 또는 `production` | AWS 리전 (기본값 `ap-northeast-2`) |
| Variable | `DEPLOY_ALLOWED_ACTORS` | **Repository Variable** (필수) | 허용 배포자 목록 (기본값 `yubeenjjang`). `gate` 잡은 `environment: production` 진입 전에 실행되므로 커스터마이징 시 반드시 Repository Variable에 등록 |
| Variable | `DEPLOY_DIR` | Repository 또는 `production` | 서버 앱 경로 (기본값 `/srv/noldaga/app`) |

> 정적 SSH 개인키(`AWS_SSH_KEY`), SSH 호스트·포트, `known_hosts`는 사용하지 않는다.

---

## 3. AWS SSM + GitHub OIDC 수동 설정 절차 (SSH 22번 완전 제거)

- **절대 금지**: AWS Security Group에서 TCP `22` 포트를 `0.0.0.0/0`으로 개방하지 않는다. SSM 방식에서는 인바운드 SSH 포트 자체가 불필요하다.
- **1단계 — AWS IAM OIDC IdP 등록 (계정당 1회)**:
  - Provider URL: `https://token.actions.githubusercontent.com`
  - Audience: `sts.amazonaws.com`
- **2단계 — 배포 전용 IAM Role 생성**:
  - 신뢰 정책: [`infra/deployment/iam/github-oidc-trust-policy.json`](../../infra/deployment/iam/github-oidc-trust-policy.json) (`<AWS_ACCOUNT_ID>` 치환, `sub`를 `repo:yubeenjjang/Final3team:environment:production`으로 고정).
  - 권한 정책(최소 권한): [`infra/deployment/iam/github-ssm-deploy-policy.json`](../../infra/deployment/iam/github-ssm-deploy-policy.json) (`<AWS_REGION>`, `<AWS_ACCOUNT_ID>`, `<AWS_EC2_INSTANCE_ID>` 치환 — 해당 EC2 인스턴스와 `AWS-RunShellScript` 문서에만 `ssm:SendCommand` 허용).
  - 생성된 Role ARN을 GitHub `production` Environment Secret `AWS_DEPLOY_ROLE_ARN`에 등록.
- **3단계 — 운영 EC2 인스턴스 준비**:
  - EC2 인스턴스 프로파일에 AWS 관리형 정책 `AmazonSSMManagedInstanceCore` 연결.
  - `amazon-ssm-agent` 실행 확인 및 아웃바운드 HTTPS(443) 또는 SSM VPC Endpoint 통신 가능 상태 확인.
- **실행 흐름**:
  - `cd.yml` `deploy` 잡이 `id-token: write` 권한으로 OIDC 임시 자격 증명 발급 → `docker/ssm_deploy.sh`가 `docker/deploy.sh`를 `AWS-RunShellScript`로 전달 → 상태 폴링(`Pending`/`InProgress` → `Success`)·타임아웃(`900s`)·원격 STDOUT/STDERR 출력·실패 시 비정상 종료(`exit 1`/`124`) 전파.

---

## 4. DB·Redis·RAG 보존 및 마이그레이션·롤백 안전성

- `docker/deploy.sh`는 `docker compose down -v` 및 볼륨 삭제 명령을 절대 실행하지 않는다.
- **운영 Compose 3종 오버레이 고정 (`NOL_COMPOSE_EXTRA_FILES`)**: `cd.yml` → `docker/ssm_deploy.sh` → `docker/deploy.sh`는 기본값으로 `docker/compose/compose.yaml` + `docker/compose/compose.aws.yaml` + `docker/compose/compose.worker-trial.yaml` 3종 오버레이를 명시적으로 유지한다(기존 단일 `NOL_COMPOSE_EXTRA_FILE` 호환). 정상 배포·부분 배포·마이그레이션·자동 롤백 모두 동일한 오버레이 배열(`COMPOSE_FILE_ARGS`)을 사용하며, 필수 오버레이 파일이 누락된 경우 즉시 배포를 중단한다.
- `nol-db`(PostgreSQL + pgvector RAG 임베딩), `nol-redis`, `nol-state`는 갱신 대상에서 제외(`--no-deps`)되어 데이터와 캐시가 유지된다.
- `Docs/Step 2/db/` 변경이 감지되면 `skip_db_backup=true`여도 강제로 `pg_dumpall` 사전 백업(`docker/backup/pre-deploy-*.sql`, `umask 077`)을 생성한다.
- DB 마이그레이션(`migrate`)과 역할 비밀번호 설정(`role-passwords`)은 `compose run --rm --no-deps`로 동기 실행되어 실패 시 즉시 배포를 중단한다.
- 헬스체크(`nol-api` `/api/v1/health`의 `status=ok`, `db=ok`, `redis=ok` 및 대상 서비스 컨테이너 실행 상태) 실패 시 이전 `SHA`, `VERSION` 파일, 이전 이미지 태그로 자동 롤백하고 재검증한다.
- 주의: DB 스키마 마이그레이션 자체는 자동 롤백되지 않으므로, 모든 SQL 변경은 "추가 먼저, 삭제는 나중에(expand-and-contract)" 원칙을 따른다.

---

## 5. 운영 Caddy 보안 구성·단일 파일 마운트 영구 해결 및 운영 점검

### 5.1 신규 서버 표준 Caddyfile ([docker/caddy/Caddyfile.example](../../docker/caddy/Caddyfile.example))
- **신규 서버 적용 절차**: `cp docker/caddy/Caddyfile.example docker/caddy/Caddyfile` 후 `.env`에 `SITE_ADDRESS=<운영 도메인>` 설정 (`compose.aws.yaml`의 `nol-caddy`가 해당 파일을 마운트해 사용).
- HTTP(`80`) → HTTPS(`443`) `308` 리다이렉트 및 `{uri}` 경로 보존.
- HTTPS 보안 헤더: `Strict-Transport-Security "max-age=31536000"`, `X-Content-Type-Options "nosniff"`, `X-Frame-Options "SAMEORIGIN"`, `Referrer-Policy "strict-origin-when-cross-origin"`.
- `/api/v1/*` → `api:8000` (`flush_interval -1` SSE 지원, `header_up X-Real-IP {remote_host}`, WebSocket 업그레이드 기본 지원), 그 외 → `web:3000`, `http://localhost` 로컬 접속 및 기존 주소 리다이렉트 템플릿 보존.

### 5.2 Caddy 단일 파일 bind mount 불일치 영구 해결 방안 (별도 유지보수 범위)
- **범위 분리**: 현재 운영 배포(`deploy.sh`·기존 `compose.aws.yaml`)에는 즉시 적용하지 않고, **별도 유지보수 창구**에서 전환한다.
- **원인**: `./caddy/Caddyfile:/etc/caddy/Caddyfile:ro`처럼 **단일 파일**을 bind mount하면, 호스트에서 `sed -i`/`mv`/에디터로 파일을 교체할 때 새 inode가 생성되어 실행 중인 `nol-caddy` 컨테이너는 이전 inode를 계속 읽게 된다(`caddy reload`가 변경을 보지 못함).
- **전환 방안**: 유지보수 시 `compose.aws.yaml`의 볼륨을 **디렉터리 마운트**(`../caddy:/etc/caddy:ro`)로 전환 후 `nol-caddy` 1회 재생성. 이후에는 호스트 원자적 교체 시에도 `caddy validate` → `caddy reload`로 무중단 반영된다.

### 5.3 운영 환경변수·시험 데이터·실제 기능 점검 절차 (읽기 전용)
1. **지정 환경변수 6종 확인** (비밀값 출력 금지):
   ```bash
   sudo docker exec nol-api printenv APP_ENV AUTH_PROVIDER ROUTE_PROVIDER ROUTE_TMAP_DAILY_LIMIT HEALING_LAB_ENABLED
   sudo docker exec nol-agent-worker printenv ASSISTANT_RAG_ENABLED
   ```
   - 기대값: `APP_ENV=prod`, `AUTH_PROVIDER=db`, `ROUTE_PROVIDER=real`, `ROUTE_TMAP_DAILY_LIMIT=0`, `HEALING_LAB_ENABLED=false`, `ASSISTANT_RAG_ENABLED=false`.
2. **동행·채팅 시험 데이터 식별 및 정리 방안**:
   - 1단계(읽기 전용 식별): `companion_posts` / `chat_rooms` / `users`에서 테스트 접두어(`test`, `qa`, `w117`, `smoke` 등) 및 비정상 대량 생성 행을 `SELECT`로만 식별.
   - 2단계(정리 시 필수 절차): 반드시 사전 `pg_dumpall` 백업 후, 대상 `post_id`/`room_id`를 명시한 트랜잭션(`BEGIN; ... ROLLBACK/COMMIT;`)으로만 정리(임의 전체 `TRUNCATE` 금지).
3. **카카오 실제 경로·AI 답변 시험 가능 상태 확인** (외부 API 호출 없이 설정 존재 여부만 확인):
   ```bash
   sudo docker exec nol-api python -c "import os; print({k: bool(os.getenv(k)) for k in ('KAKAO_REST_API_KEY','OPENAI_API_KEY')}); print({k: os.getenv(k) for k in ('ROUTE_PROVIDER','ROUTE_TMAP_DAILY_LIMIT','ASSISTANT_PROVIDER')})"
   ```

### 5.4 운영 보안·환경변수·TMAP 임시 한도 검증 기록 (2026-12-25)
- **운영 환경변수 6종 정상 유지 확인**: `APP_ENV=prod`, `AUTH_PROVIDER=db`, `ROUTE_PROVIDER=real`, `ROUTE_TMAP_DAILY_LIMIT=0`(저장소 기본 기준), `ASSISTANT_RAG_ENABLED=false`, `HEALING_LAB_ENABLED=false`.
- **태경님 보안 재검증 결과**:
  - HTTP→HTTPS `308` 리다이렉트 및 요청 URI 유지: **PASS**
  - 화면(`/`)·API(`/api/v1/*`)·오류 응답 HSTS(`Strict-Transport-Security: max-age=31536000`): **PASS**
  - 관리자·권한 차단(공개 서버 잠금): **PASS**
- **TMAP 일일 한도 임시 허용 및 복원 절차** *(임시 운영 설정이며 저장소 기본값은 `0` 유지)*:
  - **임시 허용 기록**: 실제 경로 시험을 위해 운영 서버 `.env`의 `ROUTE_TMAP_DAILY_LIMIT=10` 임시 적용 → `nol-api`만 재생성(`--no-deps --force-recreate api`) 및 `healthy` 확인.
  - **시험 종료 후 `0` 복원 절차**:
    ```bash
    # 운영 서버 .env에서 ROUTE_TMAP_DAILY_LIMIT=0 으로 복원 후 api만 재생성
    sudo NOL_RESTORE=0 docker compose -p nol --env-file .env \
      -f docker/compose/compose.yaml -f docker/compose/compose.aws.yaml \
      up -d --no-deps --force-recreate api
    sudo docker exec nol-api printenv ROUTE_TMAP_DAILY_LIMIT   # 기대값: 0
    ```

### 5.5 PR #96 배포 결과 및 UTIC·외부 API 운영 한계 (2026-12-29)
- **PR #96 (`ec14a149`) AWS 배포 반영**:
  - UTIC 비재시도 오류(`resultCode=03` 허용 IP 미등록, `02` 인증키 오류) 발생 시 **600초 쿨다운**(`UTIC_NON_RETRYABLE_COOLDOWN_S=600`) 및 `asyncio.Lock` 동시성 제어 적용.
  - 관리자 API 연동 상태(`/admin/operations/api-status`)에 `config_state`·`call_availability`·`error_summary`·`cooldown_until` 구분을 추가해 쿼터 소진·쿨다운·의도적 비활성화·배포 범위 제외(`visit_forecast`, `seoul_culture`)를 명확히 구분.
- **UTIC AWS 운영 상태 및 한계**:
  - AWS 환경은 허용 IP 미등록(`resultCode=03`) 제약으로 **`UTIC_ENABLED=false` 비활성화 상태를 유지**한다.
  - 쿨다운 및 스냅샷은 프로세스 메모리에 보관되므로 컨테이너 재시작 시 초기화되며, 다중 워커 구성 시 워커별 독립 보관·호출 배수 증가 한계가 있다.
- **별도 개선 과제 (서울시 버스 fan-out)**:
  - `real_festival_info.py`의 `_seoul_bus()`는 정류장당 `getStationByUid` 1회 후 매칭된 모든 노선($N$개)에 `getArrInfoByRouteAll`을 병렬 fan-out 호출한다(화면 기본 `limit=3` 기준 최대 `3×(1+N)`회, API 기본 `limit=10` 기준 최대 `10×(1+N)`회, 일일 한도 각 1,000회). 추후 별도 개선 과제로 처리한다.
