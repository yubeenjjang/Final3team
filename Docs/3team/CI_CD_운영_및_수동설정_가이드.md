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

### 2.2 Environment Secrets & Variables 등록

| 구분 | 이름 | 설정 위치 | 설명 |
|---|---|---|---|
| Secret | `AWS_SSH_KEY` | Environment `production` | 배포 전용 SSH 개인키 (권한 최소화 계정 권장) |
| Secret | `AWS_SSH_HOST` | Environment `production` | EC2 호스트/IP (문서·코드에 기재 금지) |
| Secret | `AWS_SSH_USER` | Environment `production` | EC2 SSH 접속 사용자 |
| Secret | `AWS_SSH_PORT` | Environment `production` | SSH 포트 (미설정 시 `22`, 비표준 포트 권장) |
| Secret | `AWS_SSH_KNOWN_HOSTS` | Environment `production` | 사전 검증된 EC2 호스트 공개키(`ssh-keyscan -p <PORT> -H <HOST>` 결과를 1회 검증 후 등록) |
| Variable | `DEPLOY_ALLOWED_ACTORS` | Repository 또는 `production` | 허용 배포자 목록(기본값 `yubeenjjang`) |
| Variable | `DEPLOY_DIR` | Repository 또는 `production` | 서버 앱 경로(기본값 `/srv/noldaga/app`) |

---

## 3. 안전한 AWS 연결 방안 (SSH 22번 전체 공개 금지)

- **절대 금지**: AWS Security Group에서 TCP `22` 포트를 `0.0.0.0/0`으로 개방하지 않는다.
- **호스트 키 검증**: `cd.yml`은 런타임 `ssh-keyscan`(TOFU)을 제거하고 `AWS_SSH_KNOWN_HOSTS` 고정 검증(`StrictHostKeyChecking=yes`)만 사용한다.
- **권장 연결 아키텍처 (우선순위)**:
  1. **Self-hosted Runner (EC2/VPC 내부) 또는 Tailscale/VPN**: 외부 SSH 포트 자체를 닫고 내부 네트워크에서만 배포 실행.
  2. **AWS SSM Session Manager (GitHub OIDC IAM Role)**: 인바운드 SSH 포트 없이 AWS API로 배포 명령 실행.
  3. **임시 `/32` SG 규칙(현재 SSH 방식 유지 시)**: GitHub OIDC IAM Role로 배포 직전 현재 러너의 단일 `/32` IP만 허용하고 `if: always()` 단계에서 즉시 회수.

---

## 4. DB·Redis·RAG 보존 및 마이그레이션·롤백 안전성

- `docker/deploy.sh`는 `docker compose down -v` 및 볼륨 삭제 명령을 절대 실행하지 않는다.
- `nol-db`(PostgreSQL + pgvector RAG 임베딩), `nol-redis`, `nol-state`는 갱신 대상에서 제외(`--no-deps`)되어 데이터와 캐시가 유지된다.
- `Docs/Step 2/db/` 변경이 감지되면 `skip_db_backup=true`여도 강제로 `pg_dumpall` 사전 백업(`docker/backup/pre-deploy-*.sql`, `umask 077`)을 생성한다.
- DB 마이그레이션(`migrate`)과 역할 비밀번호 설정(`role-passwords`)은 `compose run --rm --no-deps`로 동기 실행되어 실패 시 즉시 배포를 중단한다.
- 헬스체크(`nol-api` `/api/v1/health`의 `status=ok`, `db=ok`, `redis=ok` 및 대상 서비스 컨테이너 실행 상태) 실패 시 이전 `SHA`, `VERSION` 파일, 이전 이미지 태그로 자동 롤백하고 재검증한다.
- 주의: DB 스키마 마이그레이션 자체는 자동 롤백되지 않으므로, 모든 SQL 변경은 "추가 먼저, 삭제는 나중에(expand-and-contract)" 원칙을 따른다.
