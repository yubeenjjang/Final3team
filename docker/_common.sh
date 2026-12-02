# docker/*.sh 가 함께 쓰는 설정 (직접 실행하지 않음)
DOCKER_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$DOCKER_DIR/.." && pwd)"
ENV_FILE="${ENV_FILE:-$REPO_ROOT/.env}"            # 설정은 저장소 맨 위 .env 하나 (다른 파일: ENV_FILE=경로)
COMPOSE_FILE="$DOCKER_DIR/compose/compose.yaml"
PROJECT=nol

need_env() {
  if [[ ! -f "$ENV_FILE" ]]; then
    echo "설정 파일이 없습니다: $ENV_FILE  (cp .env.example .env 후 값을 채우세요)" >&2
    exit 1
  fi
  if grep -q $'\r' "$ENV_FILE"; then
    echo "$ENV_FILE 이 CRLF(Windows) 줄바꿈입니다. LF로 저장하세요 (값 끝에 \\r이 붙어 깨짐)." >&2
    exit 1
  fi
}

compose() {
  docker compose -p "$PROJECT" --env-file "$ENV_FILE" -f "$COMPOSE_FILE" "$@"
}

# .env에서 값 하나 읽기 (파일을 실행하지 않고 KEY=VALUE 줄만 읽음). 없으면 두 번째 인자(기본값)
env_value() {
  local key="$1" default="${2:-}" line value=""
  if [[ -f "$ENV_FILE" ]]; then
    while IFS= read -r line || [[ -n "$line" ]]; do
      line="${line%$'\r'}"
      [[ "$line" =~ ^(export[[:space:]]+)?${key}=(.*)$ ]] || continue
      value="${BASH_REMATCH[2]}"
      value="${value%\"}"; value="${value#\"}"; value="${value%\'}"; value="${value#\'}"
    done < "$ENV_FILE"
  fi
  printf '%s' "${value:-$default}"
}
