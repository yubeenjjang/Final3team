#!/bin/zsh
# 시험 묶음 nolw128 이미지를 origin/main으로 다시 빌드하고 api·web·agent-worker·scheduler를 다시 띄운다.
L=~/tmp/w128/runs/live_e4868333.log
say() { echo "[$(date +%H:%M:%S)] $*" | tee -a $L; }
cd ~/tmp/w128/wt || exit 1
git reset -q --hard && git checkout -q --detach origin/main && say "작업 폴더 → $(git log -1 --format='%h %s' | cut -c1-60)"
for n in backend frontend agents; do
  docker tag nol-$n:w128 nol-$n:w128-before-e4868333 2>/dev/null
  say "이미지 빌드 시작: nol-$n"
  if docker build -q -f docker/images/$n/Dockerfile -t nol-$n:w128 . >> ~/tmp/w128/runs/build_e4868333.log 2>&1; then say "  완료: nol-$n"; else say "  실패: nol-$n (build_c80e4b06.log)"; exit 1; fi
done
cd ~/tmp/w128
say "마이그레이션 확인(새 SQL 없음 예상)"
docker compose --env-file w128.env -f compose.yaml up -d --no-deps migrate >/dev/null 2>&1; sleep 15
docker logs nolw128-migrate 2>&1 | tail -2 | while read l; do say "  $l"; done
docker compose --env-file w128.env -f compose.yaml up -d --no-deps api scheduler agent-worker web >/dev/null 2>&1
say "api·scheduler·agent-worker·web 재기동, 30초 대기"; sleep 30
docker ps --format '{{.Names}} {{.Status}}' | grep -E 'nolw128-(api|web|scheduler|agent-worker)' | while read l; do say "  $l"; done
say "실험 모드: $(docker exec nolw128-api env | grep ^HEALING_LAB_ENABLED)"
say "API 상태: $(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:18002/api/v1/health)  화면: $(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:13002/)"
