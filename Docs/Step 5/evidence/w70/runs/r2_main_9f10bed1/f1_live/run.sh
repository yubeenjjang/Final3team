m=$1; port=$2; rp=$3; flag=$4; D=~/tmp/w70/f1live; P=$(openssl rand -hex 12); c=w70f1-$m
trap 'kill $W 2>/dev/null; docker rm -f $c $c-redis >/dev/null 2>&1' EXIT
docker run -d --name $c --tmpfs /var/lib/postgresql/data -e POSTGRES_PASSWORD=$P -e POSTGRES_DB=noldaga -p 127.0.0.1:$port:5432 pgvector/pgvector:pg17 >/dev/null
docker run -d --name $c-redis -p 127.0.0.1:$rp:6379 redis:7-alpine >/dev/null
until docker exec $c psql -U postgres -h 127.0.0.1 -d noldaga -c 'select 1' >/dev/null 2>&1; do sleep 1; done
cd ~/tmp/w70/fin || exit 1
export ROUTE_PROVIDER=mock ASSISTANT_PROVIDER=mock DB_MIGRATION_DSN=postgresql://postgres:$P@127.0.0.1:$port/noldaga DB_HOST=127.0.0.1 DB_PORT=$port DB_NAME=noldaga DB_USER_USERNAME=noldaga_app DB_USER_PASSWORD=$P DB_SERVICE_USERNAME=noldaga_service DB_SERVICE_PASSWORD=$P REDIS_URL=redis://127.0.0.1:$rp/0 PYTHONPATH=$PWD/backend:$PWD
unset OPENAI_API_KEY; U="uv run -q --python 3.14 --with-requirements backend/api/requirements-realtime.txt --with-requirements backend/requirements-dev.txt python"
$U -m backend.shared.db.migrate > $D/$m.mig 2>&1 && $U infra/deployment/set_role_passwords.py >> $D/$m.mig 2>&1 || { tail -3 $D/$m.mig; exit 1; }
APP_ENV=local HEALING_JUDGE_MODE=mock HEALING_TRIAL_F1_ENABLED=$flag HEALING_WORKER_POLL_S=2 $U -c 'import os,sys; from api.jobs.healing_worker import main; main()' > $D/$m.worker 2>&1 & W=$!
APP_ENV=prod HEALING_TRIAL_F1_ENABLED=true $U $D/trial.py $m > $D/$m.out 2>&1
pkill -P $W 2>/dev/null
