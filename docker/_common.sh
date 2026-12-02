# docker/*.sh 가 함께 쓰는 설정 (직접 실행하지 않음)
DOCKER_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$DOCKER_DIR/.." && pwd)"
ENV_FILE="${ENV_FILE:-$REPO_ROOT/.env}"            # 설정은 저장소 맨 위 .env 하나 (다른 파일: ENV_FILE=경로)
COMPOSE_FILE="$DOCKER_DIR/compose/compose.yaml"
PROJECT=nol

# docker/compose/.env → 맨 위 .env 심볼릭 링크 (docker/compose에서 docker compose를 직접 실행해도 같은 설정을 읽게)
# 링크는 Git에 올리지 않고 스크립트가 만든다(Windows 등 심볼릭 링크를 못 만드는 환경에서 깨지지 않게).
ensure_env_link() {
  local link="$DOCKER_DIR/compose/.env" target="../../.env"
  if [[ -L "$link" ]]; then
    [[ "$(readlink "$link")" == "$target" ]] || ln -sfn "$target" "$link"
  elif [[ -e "$link" ]]; then
    echo "주의: $link 가 링크가 아닌 일반 파일입니다. 맨 위 .env 하나만 쓰도록 이 파일을 지우세요(스크립트는 지우지 않음)." >&2
  else
    ln -s "$target" "$link" 2>/dev/null || echo "주의: $link 심볼릭 링크를 만들지 못했습니다(스크립트는 맨 위 .env를 직접 읽으므로 동작에는 지장 없음)." >&2
  fi
}
ensure_env_link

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

# 설정값: 셸 환경변수 > .env > 기본값 (docker compose와 같은 우선순위)
setting() {
  local key="$1" default="${2:-}"
  if [[ -n "${!key:-}" ]]; then printf '%s' "${!key}"; else env_value "$key" "$default"; fi
}

# .env의 KEY 값을 바꾸거나(빈 줄) 없으면 끝에 추가. 값은 영문·숫자·-·_ 만 쓴다(sed에 안전).
set_env_value() {
  local key="$1" value="$2"
  if grep -qE "^(export[[:space:]]+)?${key}=" "$ENV_FILE"; then
    sed -i -E "s|^(export[[:space:]]+)?${key}=.*$|${key}=${value}|" "$ENV_FILE"
  else
    printf '%s=%s\n' "$key" "$value" >> "$ENV_FILE"
  fi
  chmod 600 "$ENV_FILE"
}

random_secret() {  # 43자, URL에 안전한 문자(영문·숫자·-·_) — fill_env_secrets.py의 token_urlsafe(32)와 같은 형식
  head -c 32 /dev/urandom | base64 | tr '+/' '-_' | tr -d '=\n'
}
