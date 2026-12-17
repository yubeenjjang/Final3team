set -e
cd "$(git rev-parse --show-toplevel)"
task_image=${HEALING_TEST_DB_IMAGE:-pgvector/pgvector:pg17}
task_container=nol-claim-review-$(date +%s)
docker run -d --name "$task_container" --tmpfs /var/lib/postgresql/data -e POSTGRES_HOST_AUTH_METHOD=trust "$task_image" >/dev/null
trap 'docker stop "$task_container" >/dev/null' EXIT
for attempt in $(seq 1 30); do docker exec "$task_container" pg_isready -U postgres >/dev/null 2>&1 && break; sleep 1; done
task_ip=$(docker inspect "$task_container" | python3 -c 'import json,sys; print(next(iter(json.load(sys.stdin)[0]["NetworkSettings"]["Networks"].values()))["IPAddress"])')
task_db=claim_review_$(date +%s)
docker exec "$task_container" createdb -U postgres "$task_db"
export TEST_DB_URL="postgresql+psycopg://postgres:example@$task_ip:5432/$task_db"
export TEST_DB_APP_URL="postgresql+psycopg://noldaga_app:example@$task_ip:5432/$task_db"
export PYTHONPATH=backend
/home/dy/.local/bin/uv run --no-project --with-requirements backend/api/requirements.txt python - <<'PY'
import os
from shared.db.migrate import apply_migrations
print('Applied migrations:',len(apply_migrations(os.environ['TEST_DB_URL'].replace('postgresql+psycopg://','postgresql://'))))
PY
/home/dy/.local/bin/uv run --no-project --with-requirements backend/api/requirements.txt --with-requirements backend/requirements-dev.txt python -m pytest backend/tests/api/test_healing_agent_claim.py backend/tests/api/test_healing_agent_backend.py backend/tests/agents/test_healing_worker_adapter.py -q --tb=short > /tmp/nol-claim-contract-result.txt 2>&1 || { cat /tmp/nol-claim-contract-result.txt; exit 1; }
cat /tmp/nol-claim-contract-result.txt