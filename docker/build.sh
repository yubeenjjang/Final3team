#!/usr/bin/env bash
# 모든 도커 이미지 빌드:  ./docker/build.sh              (backend agents frontend)
# 일부만:                ./docker/build.sh backend frontend
# 이미지 이름: nol-<이름>:<VERSION> + nol-<이름>:latest  (VERSION = 빌드 시각 YYMMDD-hhmm, 한국 시각)
# 빌드에 성공한 이미지만 docker/images/<이름>/VERSION 에 시각을 기록한다.
# 빌드만 하고 돌고 있는 서비스는 건드리지 않는다 → 반영은 ./docker/start.sh (또는 restart.sh)
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/_common.sh"

ALL=(backend agents frontend)
TARGETS=("$@")
[[ ${#TARGETS[@]} -eq 0 ]] && TARGETS=("${ALL[@]}")
VERSION="$(TZ=Asia/Seoul date +%y%m%d-%H%M)"

# 화면 이미지에 굳힐 NEXT_PUBLIC_* 값을 .env에서 읽는다(파일을 실행하지 않고 KEY=VALUE 줄만 읽음).
frontend_args() {
  [[ -f "$ENV_FILE" ]] || return 0
  local line key value
  while IFS= read -r line || [[ -n "$line" ]]; do
    line="${line%$'\r'}"
    [[ "$line" =~ ^(export[[:space:]]+)?(NEXT_PUBLIC_[A-Z0-9_]+)=(.*)$ ]] || continue
    key="${BASH_REMATCH[2]}"; value="${BASH_REMATCH[3]}"
    value="${value%\"}"; value="${value#\"}"; value="${value%\'}"; value="${value#\'}"
    [[ -n "$value" ]] || continue   # 빈 값은 넘기지 않음 → Dockerfile 기본값(예: NEXT_PUBLIC_API_BASE=/api/v1) 사용
    printf -- '--build-arg\n%s=%s\n' "$key" "$value"
  done < "$ENV_FILE"
}

cd "$REPO_ROOT"
for name in "${TARGETS[@]}"; do
  dockerfile="docker/images/$name/Dockerfile"
  if [[ ! -f "$dockerfile" ]]; then
    echo "알 수 없는 이미지: $name  (가능: ${ALL[*]})" >&2
    exit 1
  fi
  args=()
  if [[ "$name" == frontend ]]; then
    mapfile -t args < <(frontend_args)
  fi
  echo "▶ nol-$name:$VERSION 빌드"
  docker build -f "$dockerfile" -t "nol-$name:$VERSION" -t "nol-$name:latest" "${args[@]}" .
  echo "$VERSION" > "docker/images/$name/VERSION"
  echo "✔ nol-$name:$VERSION (latest)"
done
