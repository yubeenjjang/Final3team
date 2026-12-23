#!/usr/bin/env bash
# 모든 도커 이미지 빌드:  ./docker/build.sh              (backend agents frontend)
# 일부만:                ./docker/build.sh backend frontend
# 이미지 이름: nol-<이름>:<VERSION> + nol-<이름>:latest  (한국 시각, 같은 분에 재빌드하면 접미사 추가)
# 빌드에 성공한 이미지만 docker/images/<이름>/VERSION 에 시각을 기록한다.
# 빌드 성공 후 최신·직전 버전과 컨테이너가 참조하는 버전을 보관한다.
# 빌드만 하고 돌고 있는 서비스는 건드리지 않는다 → 반영은 ./docker/start.sh (또는 restart.sh)
if (( BASH_VERSINFO[0] < 4 )); then
  echo "Bash 4 이상이 필요합니다. macOS에서는 brew install bash flock 후 Homebrew bin을 PATH 앞에 추가하세요." >&2
  exit 1
fi
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/_common.sh"

# 같은 체크아웃에서 빌드와 태그 정리가 겹치지 않게 한다.
if ! command -v flock >/dev/null; then
  echo "flock이 필요합니다. macOS에서는 brew install flock으로 설치하세요." >&2
  exit 1
fi
exec 9< "${BASH_SOURCE[0]}"
flock 9

ALL=(backend agents frontend)
if (( $# == 0 )); then
  TARGETS=("${ALL[@]}")
else
  TARGETS=("$@")
fi
VERSION="$(TZ=Asia/Seoul date +%y%m%d-%H%M)"

prune_old_versions() {
  local repository="$1" current="$2" rows containers used="" tag image rollback=""
  rows="$(docker image ls --no-trunc --format '{{.Tag}} {{.ID}}' "$repository" | LC_ALL=C sort -r)" || return 1
  containers="$(docker ps --all --quiet)" || return 1
  if [[ -n "$containers" ]]; then
    used="$(xargs docker container inspect --format '{{.Image}}' <<< "$containers")" || return 1
  fi

  while read -r tag image; do
    [[ "$tag" =~ ^[0-9]{6}-[0-9]{4}(-[0-9]{3})?$ && "$tag" != "$current" ]] || continue
    if [[ -z "$rollback" ]]; then
      rollback="$tag"
      continue
    fi
    grep -Fxq -- "$image" <<< "$used" && continue
    docker image rm --no-prune "$repository:$tag" || return 1
  done <<< "$rows"
}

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
  repository="nol-$name"
  version="$VERSION"
  suffix=0
  while docker image inspect "$repository:$version" >/dev/null 2>&1; do
    suffix=$((suffix + 1))
    printf -v version '%s-%03d' "$VERSION" "$suffix"
  done
  echo "▶ $repository:$version 빌드"
  docker build -f "$dockerfile" -t "$repository:$version" -t "$repository:latest" ${args[@]+"${args[@]}"} .
  echo "$version" > "docker/images/$name/VERSION"
  echo "✔ $repository:$version (latest)"
  prune_old_versions "$repository" "$version" ||
    echo "주의: $repository 이전 이미지 정리를 완료하지 못했습니다." >&2
done
