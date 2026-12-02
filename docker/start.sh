#!/usr/bin/env bash
# 도커 컴포즈 서비스 시작 (이미지는 미리 ./docker/build.sh 로 만들어 둔다)
#   ./docker/start.sh                 전체
#   ./docker/start.sh api web         일부만
#   BACKEND_VERSION=261202-1530 ./docker/start.sh   이전 버전으로 되돌리기 (AGENTS_VERSION·FRONTEND_VERSION도 같음)
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/_common.sh"
need_env

for name in backend agents frontend; do
  var="$(echo "$name" | tr a-z A-Z)_VERSION"
  tag="${!var:-latest}"
  if ! docker image inspect "nol-$name:$tag" >/dev/null 2>&1; then
    echo "이미지 nol-$name:$tag 이 없습니다. 먼저 ./docker/build.sh $name" >&2
    exit 1
  fi
done

compose up -d "$@"
compose ps
