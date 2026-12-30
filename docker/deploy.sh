#!/usr/bin/env bash
# Production deployment script for AWS EC2 (invoked by .github/workflows/cd.yml).
# Preserves nol-db (PostgreSQL + pgvector RAG), nol-redis, nol-state, and server-only files.
# Never runs `docker compose down -v`.
set -euo pipefail

if (( $# < 4 )); then
  echo "Usage: $0 <deploy_dir> <full_sha> <services:all|backend|frontend|agents> <skip_db_backup:true|false>" >&2
  exit 2
fi

DEPLOY_DIR="$1"
FULL_SHA="$2"
SERVICES="$3"
SKIP_DB_BACKUP="$4"

case "${SERVICES}" in
  all|backend|frontend|agents) ;;
  *)
    echo "::error::Invalid services value: ${SERVICES}" >&2
    exit 2
    ;;
esac

if [[ ! "${FULL_SHA}" =~ ^[0-9a-fA-F]{40}$ ]]; then
  echo "::error::FULL_SHA must be a 40-char hex commit SHA: ${FULL_SHA}" >&2
  exit 2
fi

SUDO_BIN="${NOL_SUDO-sudo}"
DOCKER_BIN="${NOL_DOCKER_BIN:-docker}"
LOCK_FILE="${NOL_DEPLOY_LOCK_FILE:-/tmp/nol-prod-deploy.lock}"
HEALTH_RETRIES="${NOL_HEALTH_RETRIES:-15}"
HEALTH_INTERVAL="${NOL_HEALTH_INTERVAL:-2}"
# 복수 오버레이 지원 (콜론·쉼표·공백 구분). 기존 단일 NOL_COMPOSE_EXTRA_FILE도 호환 유지.
DEFAULT_COMPOSE_EXTRA_FILES="docker/compose/compose.aws.yaml:docker/compose/compose.worker-trial.yaml:docker/compose/compose.host-metrics.yaml"
if [[ -n "${NOL_COMPOSE_EXTRA_FILES+x}" ]]; then
  COMPOSE_EXTRA_FILES="${NOL_COMPOSE_EXTRA_FILES}"
elif [[ -n "${NOL_COMPOSE_EXTRA_FILE+x}" ]]; then
  COMPOSE_EXTRA_FILES="${NOL_COMPOSE_EXTRA_FILE}"
else
  COMPOSE_EXTRA_FILES="${DEFAULT_COMPOSE_EXTRA_FILES}"
fi
COMPOSE_FILE_ARGS=()

run_priv() {
  if [[ -n "${SUDO_BIN}" ]]; then
    "${SUDO_BIN}" "$@"
  else
    "$@"
  fi
}

resolve_compose_files() {
  COMPOSE_FILE_ARGS=(-f docker/compose/compose.yaml)
  if [[ ! -f "docker/compose/compose.yaml" ]]; then
    echo "::error::Required base Compose file not found: docker/compose/compose.yaml" >&2
    return 1
  fi
  local raw="${COMPOSE_EXTRA_FILES//,/ }"
  raw="${raw//:/ }"
  local file
  for file in ${raw}; do
    if [[ ! -f "${file}" ]]; then
      echo "::error::Required Compose overlay not found: ${file}" >&2
      return 1
    fi
    COMPOSE_FILE_ARGS+=(-f "${file}")
  done
}

compose_cmd() {
  run_priv env NOL_RESTORE=0 "${DOCKER_BIN}" compose -p nol --env-file .env \
    "${COMPOSE_FILE_ARGS[@]}" "$@"
}

# 0. 호스트 레벨 배포 중복 방지
exec 9>"${LOCK_FILE}"
if ! flock -n 9; then
  echo "::error::Another deployment is already running (lock: ${LOCK_FILE})." >&2
  exit 1
fi

cd "${DEPLOY_DIR}"

# 1. 배포 전 상태 및 이전 이미지 태그 기록 (롤백용)
PREV_SHA="$(git rev-parse HEAD)"
PREV_BACKEND="$(cat docker/images/backend/VERSION 2>/dev/null || echo latest)"
PREV_AGENTS="$(cat docker/images/agents/VERSION 2>/dev/null || echo latest)"
PREV_FRONTEND="$(cat docker/images/frontend/VERSION 2>/dev/null || echo latest)"
HEALING_WAS_RUNNING=0
if run_priv "${DOCKER_BIN}" ps --filter "name=^/nol-healing-worker$" --filter "status=running" --format '{{.Names}}' | grep -qx 'nol-healing-worker'; then
  HEALING_WAS_RUNNING=1
fi

echo "Pre-deploy state: sha=${PREV_SHA:0:7} backend=${PREV_BACKEND} agents=${PREV_AGENTS} frontend=${PREV_FRONTEND} healing=${HEALING_WAS_RUNNING}"
run_priv "${DOCKER_BIN}" ps --filter name=nol- --format "table {{.Names}}\t{{.Image}}\t{{.Status}}" || true

# 2. 대상 SHA가 여전히 최신 origin/main인지 재검증 후 체크아웃 (gate 이후 main 변경 차단)
git fetch origin main
REMOTE_MAIN_SHA="$(git rev-parse "origin/main^{commit}")"
if [[ "${FULL_SHA}" != "${REMOTE_MAIN_SHA}" ]]; then
  echo "::error::origin/main changed after gate (${FULL_SHA} != ${REMOTE_MAIN_SHA}). Aborting deploy." >&2
  exit 1
fi
DB_CHANGED="$(git diff --name-only HEAD "${FULL_SHA}" -- "Docs/Step 2/db/" || true)"

CHECKED_OUT=0
BUILT=0
SERVICES_UPDATED=0
DEPLOY_SUCCEEDED=0

rollback_on_failure() {
  local rc=$?
  trap - ERR
  if [[ "${DEPLOY_SUCCEEDED}" -eq 1 ]]; then
    return 0
  fi
  echo "::error::Deploy failed (exit=${rc}). Rolling back state (sha=${PREV_SHA:0:7}, backend=${PREV_BACKEND}, agents=${PREV_AGENTS}, frontend=${PREV_FRONTEND})..." >&2
  if [[ "${CHECKED_OUT}" -eq 1 ]]; then
    git checkout --detach "${PREV_SHA}" || true
  fi
  if [[ "${BUILT}" -eq 1 ]]; then
    [[ "${PREV_BACKEND}" != "latest" ]] && printf '%s\n' "${PREV_BACKEND}" > docker/images/backend/VERSION || true
    [[ "${PREV_AGENTS}" != "latest" ]] && printf '%s\n' "${PREV_AGENTS}" > docker/images/agents/VERSION || true
    [[ "${PREV_FRONTEND}" != "latest" ]] && printf '%s\n' "${PREV_FRONTEND}" > docker/images/frontend/VERSION || true
  fi
  if [[ "${SERVICES_UPDATED}" -eq 1 ]]; then
    update_services "${SERVICES}" \
      "BACKEND_VERSION=${PREV_BACKEND}" \
      "AGENTS_VERSION=${PREV_AGENTS}" \
      "FRONTEND_VERSION=${PREV_FRONTEND}" || true
    if check_health; then
      echo "Rollback completed and health check recovered at ${PREV_SHA:0:7}." >&2
    else
      echo "::error::Rollback completed but health check still failing. Manual intervention required." >&2
    fi
  fi
  exit 1
}

trap 'rollback_on_failure' ERR

git checkout --detach "${FULL_SHA}"
CHECKED_OUT=1
resolve_compose_files
echo "Resolved Compose files: ${COMPOSE_FILE_ARGS[*]}"

# 3. DB 마이그레이션 변경 시 강제 사전 백업 및 유효성 검증 (DB·Redis·RAG 볼륨 보존, down -v 금지)
if [[ -n "${DB_CHANGED}" || "${SKIP_DB_BACKUP}" != "true" ]]; then
  mkdir -p docker/backup
  BACKUP_FILE="docker/backup/pre-deploy-$(TZ=Asia/Seoul date +%y%m%d-%H%M%S).sql"
  if ! (umask 077; run_priv "${DOCKER_BIN}" exec nol-db pg_dumpall -U postgres --clean --if-exists > "${BACKUP_FILE}") || [[ ! -s "${BACKUP_FILE}" ]]; then
    rm -f "${BACKUP_FILE}"
    echo "::error::Pre-deploy DB backup failed or produced an empty file: ${BACKUP_FILE}" >&2
    exit 1
  fi
  echo "Backup created: ${BACKUP_FILE} ($(wc -c < "${BACKUP_FILE}") bytes)"
fi

# 4. 이미지 빌드
if [[ "${SERVICES}" == "all" ]]; then
  run_priv ./docker/build.sh
else
  run_priv ./docker/build.sh "${SERVICES}"
fi
BUILT=1

# 5. DB 마이그레이션 동기 실행 (실패 시 즉시 중단)
if [[ -n "${DB_CHANGED}" ]]; then
  echo "DB migration files changed; running migrate and role-passwords synchronously..."
  compose_cmd run --rm --no-deps migrate
  compose_cmd run --rm --no-deps role-passwords
fi

# 6. 변경 서비스별 Compose 갱신 (nol-db / nol-redis / nol-state 볼륨·컨테이너 유지)
update_services() {
  local svc_scope="$1"
  local extra_env=("${@:2}")
  local base=(run_priv env NOL_RESTORE=0 "${extra_env[@]}" "${DOCKER_BIN}" compose -p nol --env-file .env "${COMPOSE_FILE_ARGS[@]}")

  case "${svc_scope}" in
    all)
      "${base[@]}" up -d --no-deps --force-recreate api
      "${base[@]}" up -d --no-deps --force-recreate web agent-worker scheduler
      if [[ "${HEALING_WAS_RUNNING}" -eq 1 ]]; then
        "${base[@]}" --profile healing up -d --no-deps --force-recreate healing-worker
      fi
      ;;
    backend)
      "${base[@]}" up -d --no-deps --force-recreate api scheduler
      ;;
    frontend)
      "${base[@]}" up -d --no-deps --force-recreate web
      ;;
    agents)
      "${base[@]}" up -d --no-deps --force-recreate agent-worker
      if [[ "${HEALING_WAS_RUNNING}" -eq 1 ]]; then
        "${base[@]}" --profile healing up -d --no-deps --force-recreate healing-worker
      fi
      ;;
  esac
}

SERVICES_UPDATED=1
update_services "${SERVICES}"

# 7. 배포 후 헬스체크
check_health() {
  if ! run_priv "${DOCKER_BIN}" exec nol-api python -c 'import json, urllib.request; d=json.loads(urllib.request.urlopen("http://127.0.0.1:8000/api/v1/health", timeout=3).read().decode()); assert d.get("status")=="ok" and d.get("db")=="ok" and d.get("redis")=="ok"' >/dev/null 2>&1; then
    return 1
  fi
  if [[ "${SERVICES}" == "all" || "${SERVICES}" == "frontend" ]]; then
    if ! run_priv "${DOCKER_BIN}" ps --filter "name=^/nol-web$" --filter "status=running" --format '{{.Names}}' | grep -qx 'nol-web'; then
      return 1
    fi
  fi
  if [[ "${SERVICES}" == "all" || "${SERVICES}" == "agents" ]]; then
    if ! run_priv "${DOCKER_BIN}" ps --filter "name=^/nol-agent-worker$" --filter "status=running" --format '{{.Names}}' | grep -qx 'nol-agent-worker'; then
      return 1
    fi
  fi
  return 0
}

HEALTH_OK=0
for _ in $(seq 1 "${HEALTH_RETRIES}"); do
  if check_health; then
    HEALTH_OK=1
    break
  fi
  sleep "${HEALTH_INTERVAL}"
done

if [[ "${HEALTH_OK}" -ne 1 ]]; then
  echo "::error::Health check failed after ${HEALTH_RETRIES} attempts." >&2
  rollback_on_failure
fi

DEPLOY_SUCCEEDED=1
trap - ERR
echo "Deploy succeeded at SHA ${FULL_SHA}"
run_priv "${DOCKER_BIN}" ps --filter name=nol- --format "table {{.Names}}\t{{.Image}}\t{{.Status}}" || true
