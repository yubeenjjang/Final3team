#!/bin/bash
# 사용: ./trial.sh 이름 [부하 도구 옵션...]  — 기록을 비우고 한 번 실행한 뒤 서버 창·사건을 출력
set -e; cd "$(dirname "$0")"; name=$1; shift
docker exec w51-db psql -U postgres -d noldaga -qc "truncate route_query_metrics, incident_logs cascade" >/dev/null 2>&1
docker exec w51-redis redis-cli flushall >/dev/null
source env.sh
R=/Users/htk/orca/Final3team
PYTHONPATH=$R/backend uv run -q --python 3.14 --with-requirements $R/backend/api/requirements-realtime.txt --with-requirements $R/backend/requirements-dev.txt \
  python -m tests.load.w106_route_fault_probe --store db --server-wait-s 20 --output runs/$name.json "$@" 2>&1 | grep -v Warning | tail -4
docker exec w51-db psql -U postgres -d noldaga -Atc "select coalesce(json_agg(m order by window_at),'[]') from route_query_metrics m" > runs/$name.server.json
docker exec w51-db psql -U postgres -d noldaga -Atc "select coalesce(json_agg(i),'[]') from incident_logs i" > runs/$name.incidents.json
docker exec w51-db psql -U postgres -d noldaga -Atc "select to_char(window_at,'HH24:MI:SS'), offered_requests, valid_completed_count, round(p95_ms), left(coalesce(incident_id,''),8) from route_query_metrics order by window_at; select 'incidents', count(*), min(detected_at) from incident_logs;"
