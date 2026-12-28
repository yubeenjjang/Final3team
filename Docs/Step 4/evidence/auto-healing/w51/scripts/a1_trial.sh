#!/bin/bash
# A1 시범 1회: 고유 경로 seed 4801, B1 본 실행(main_b1_unique_keys_4801)과 같은 부하. 약 17분. 모델 gpt-4o-mini(팀 .env.example), 시작 전 모델 사전 점검 1회.
# 사용: ./a1_trial.sh [이름]   (터미널에서 실행. OpenAI 키를 붙여넣는다. 키는 어디에도 저장하지 않는다)
# setup.sh로 일회용 DB·Redis를 띄운 뒤 실행. 워커는 a1_worker.py(모델 호출마다 모델·토큰 기록, 상한 30회)로 띄운다.
set -e; cd "$(dirname "$0")"; name=${1:-a1_pilot_unique_keys_4801}
read -r -s -p "OpenAI 키를 붙여넣고 Enter (화면에 안 보이는 게 정상): " k; echo
case "$k" in sk-*) ;; *) echo "키 형식이 아닙니다. 멈춥니다."; exit 1;; esac
export OPENAI_MODEL=gpt-4o-mini  # 팀 .env.example 값. 실제 배포 설정과 같게
echo "모델 사전 점검(1회, $OPENAI_MODEL)…"
OPENAI_API_KEY="$k" python3 -I - <<'PY' || { echo "사전 점검 실패. 부하를 시작하지 않습니다."; exit 1; }
import json, os, urllib.request, urllib.error
req = urllib.request.Request("https://api.openai.com/v1/responses", method="POST",
    data=json.dumps({"model": os.environ["OPENAI_MODEL"], "input": "ok", "max_output_tokens": 16, "store": False}).encode(),
    headers={"Authorization": "Bearer " + os.environ["OPENAI_API_KEY"], "Content-Type": "application/json"})
try:
    with urllib.request.urlopen(req, timeout=20) as r: b = json.load(r)
    print("사전 점검 통과:", b.get("model"), b.get("usage", {}).get("total_tokens"), "토큰")
except urllib.error.HTTPError as e:
    err = json.loads(e.read() or b"{}").get("error", {})
    print("사전 점검 HTTP", e.code, err.get("type"), err.get("code")); raise SystemExit(1)
PY
docker exec w51-db psql -U postgres -d noldaga -qc "truncate route_query_metrics, incident_logs cascade" >/dev/null 2>&1
docker exec w51-redis redis-cli flushall >/dev/null
source env.sh
export APP_ENV=local ROUTE_PROVIDER=mock ASSISTANT_PROVIDER=mock HEALING_DECISION_MODE=agent HEALING_JUDGE_MODE=llm \
  HEALING_R2_MAX_CONCURRENCY=4 ROUTE_QUEUE_MAX=50 HEALING_WORKER_ID=w51-worker A1_LEDGER=runs/$name.ledger.json A1_MAX_CALLS=30
Y=${YB_DIR:-$HOME/tmp/w51/yb}  # yubeen 시험 커밋을 받아 둔 작업 폴더(git worktree)
UV="uv run -q --python 3.14 --with-requirements $Y/backend/api/requirements-realtime.txt --with-requirements $Y/backend/agents/requirements.txt --with-requirements $Y/backend/requirements-dev.txt"
OPENAI_API_KEY="$k" PYTHONPATH=$Y/backend $UV python a1_worker.py > runs/$name.worker.log 2>&1 &
wpid=$!; unset k; sleep 8
kill -0 $wpid 2>/dev/null || { echo "워커가 시작하지 못했습니다: runs/$name.worker.log"; exit 1; }
echo "$(date '+%H:%M:%S') 부하 시작 (약 16분)"
PYTHONPATH=$Y/backend $UV python -m tests.load.w106_route_fault_probe --store db --server-wait-s 20 --output runs/$name.json \
  --fault internal_contention --fault-delay-s 0.5 --contention-capacity 4 --rps 8.8 --scenario unique_keys --seed 4801 \
  --phase-s 60 --fault-s 480 --after-action-s 420 2>&1 | grep -v Warning | tail -4
sleep 30; kill $wpid 2>/dev/null; wait 2>/dev/null || true
for t in route_query_metrics:m:window_at incident_logs:i:detected_at; do IFS=: read tb al ob <<< "$t"
  docker exec w51-db psql -U postgres -d noldaga -Atc "select coalesce(json_agg($al order by $ob),'[]') from $tb $al" > runs/$name.${tb}.json; done
for tb in incident_events recovery_plans recovery_attempts incident_outcomes; do
  docker exec w51-db psql -U postgres -d noldaga -Atc "select coalesce(json_agg(x),'[]') from $tb x" > runs/$name.$tb.json; done
python3 -c "import json;d=json.load(open('runs/$name.ledger.json'));c=d['calls'];print('모델 호출',len(c),'회, 모델',sorted({x.get('model') for x in c if x.get('model')}),', 오류',sum('error' in x for x in c),'회')"
echo "끝: runs/$name.*"
