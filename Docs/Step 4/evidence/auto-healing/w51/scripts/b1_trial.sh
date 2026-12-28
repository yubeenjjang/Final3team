#!/bin/bash
# 사용: ./b1_trial.sh 이름 b0|b1 [부하 도구 옵션...]
# yubeen 시험 커밋(YB_DIR) 코드 + tk 부하 도구로 1회 실행. b1이면 Auto-Healing 워커(규칙 판단 B1)를 같이 띄운다.
# setup.sh로 일회용 DB·Redis를 띄운 뒤, 같은 폴더의 env.sh를 읽는다. 결과는 runs/에 쌓인다.
set -e; cd "$(dirname "$0")"; name=$1; arm=$2; shift 2
docker exec w51-db psql -U postgres -d noldaga -qc "truncate route_query_metrics, incident_logs cascade" >/dev/null 2>&1
docker exec w51-redis redis-cli flushall >/dev/null
source env.sh
export APP_ENV=local ROUTE_PROVIDER=mock ASSISTANT_PROVIDER=mock HEALING_JUDGE_MODE= HEALING_DECISION_MODE=b1 \
  HEALING_R2_MAX_CONCURRENCY=4 ROUTE_QUEUE_MAX=50 HEALING_WORKER_ID=w51-worker
Y=${YB_DIR:-$HOME/tmp/w51/yb}  # yubeen 시험 커밋을 받아 둔 작업 폴더(git worktree)
UV="uv run -q --python 3.14 --with-requirements $Y/backend/api/requirements-realtime.txt --with-requirements $Y/backend/agents/requirements.txt --with-requirements $Y/backend/requirements-dev.txt"
wpid=
if [ "$arm" = b1 ]; then
  PYTHONPATH=$Y/backend $UV python -m api.jobs.healing_worker > runs/$name.worker.log 2>&1 &
  wpid=$!; sleep 8
fi
PYTHONPATH=$Y/backend $UV python -m tests.load.w106_route_fault_probe --store db --server-wait-s 20 --output runs/$name.json "$@" 2>&1 | grep -v Warning | tail -4
[ -n "$wpid" ] && sleep 30 && kill $wpid 2>/dev/null; wait 2>/dev/null
for t in route_query_metrics:m:window_at incident_logs:i:detected_at; do IFS=: read tb al ob <<< "$t"
  docker exec w51-db psql -U postgres -d noldaga -Atc "select coalesce(json_agg($al order by $ob),'[]') from $tb $al" > runs/$name.${tb}.json; done
for tb in incident_events recovery_plans recovery_attempts incident_outcomes; do
  docker exec w51-db psql -U postgres -d noldaga -Atc "select coalesce(json_agg(x),'[]') from $tb x" > runs/$name.$tb.json; done
docker exec w51-db psql -U postgres -d noldaga -Atc "select to_char(window_at,'HH24:MI:SS'), offered_requests, valid_completed_count, rejections, timeouts, round(p95_ms), round(internal_p95_ms), queue_depth_max, left(coalesce(incident_id,''),8) from route_query_metrics order by window_at; select 'incident', incident_id, status, detected_at, failure_domain from incident_logs; select 'event', from_status, to_status, actor, occurred_at from incident_events order by occurred_at; select 'plan', decided_by, action from recovery_plans; select 'attempt', action, action_enabled_at, action_disabled_at from recovery_attempts;"
