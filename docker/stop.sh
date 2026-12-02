#!/usr/bin/env bash
# 도커 컴포즈 서비스 종료. 컨테이너·네트워크만 지우고 DB·사용량 기록 볼륨은 남긴다.
# ※ 'down -v'는 DB 볼륨까지 지우므로 이 스크립트는 절대 쓰지 않는다.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/_common.sh"
need_env
for arg in "$@"; do
  case "$arg" in -v|--volumes) echo "stop.sh에서 -v(볼륨 삭제)는 쓸 수 없습니다." >&2; exit 1;; esac
done
compose down "$@"
