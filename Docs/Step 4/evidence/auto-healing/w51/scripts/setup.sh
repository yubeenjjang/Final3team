#!/bin/bash
# W51 B0 일회용 DB·Redis 준비. 비밀번호는 이 폴더 secrets.env(600)에만, 끝나면 teardown.sh로 지움.
set -euo pipefail
cd "$(dirname "$0")"
R=/Users/htk/orca/Final3team
if [ ! -f secrets.env ]; then
  umask 077
  { echo "PGPW=$(openssl rand -hex 16)"; echo "APPPW=$(openssl rand -hex 16)"; echo "SVCPW=$(openssl rand -hex 16)"; echo "RKS=$(openssl rand -hex 32)"; } > secrets.env
fi
source secrets.env
docker run -d --rm --name w51-db -e POSTGRES_PASSWORD="$PGPW" -e POSTGRES_DB=noldaga -p 127.0.0.1:55432:5432 pgvector/pgvector:pg17 >/dev/null
docker run -d --rm --name w51-redis -p 127.0.0.1:56379:6379 redis:7-alpine redis-server --save "" --appendonly no >/dev/null
for i in $(seq 1 30); do docker exec w51-db pg_isready -U postgres -d noldaga -q && break; sleep 1; done
export DB_MIGRATION_DSN="postgresql://postgres:$PGPW@127.0.0.1:55432/noldaga" DB_USER_USERNAME=noldaga_app DB_USER_PASSWORD="$APPPW" DB_SERVICE_USERNAME=noldaga_service DB_SERVICE_PASSWORD="$SVCPW"
UV="uv run -q --python 3.14 --with-requirements $R/backend/api/requirements-realtime.txt --with python-dotenv --with psycopg[binary]"
PYTHONPATH=$R $UV python -m backend.shared.db.migrate 2>&1 | tail -3
PYTHONPATH=$R $UV python $R/infra/deployment/set_role_passwords.py
