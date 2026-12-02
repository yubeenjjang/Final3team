#!/usr/bin/env bash
# 재시작: stop → start (새로 빌드한 이미지를 반영할 때도 사용)
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
"$DIR/stop.sh"
"$DIR/start.sh" "$@"
