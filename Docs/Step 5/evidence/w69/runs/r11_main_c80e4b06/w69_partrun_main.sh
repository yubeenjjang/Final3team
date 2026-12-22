#!/bin/zsh
set -e
OUT=$1
docker rm -f w69-testdb >/dev/null 2>&1 || true
source ~/tmp/w128/w69db.secrets
docker run -d --name w69-testdb --tmpfs /var/lib/postgresql/data -e POSTGRES_PASSWORD="$PW" -e POSTGRES_DB=noldaga -p 127.0.0.1:15436:5432 pgvector/pgvector:pg17 >/dev/null
for i in $(seq 1 40); do docker exec w69-testdb pg_isready -U postgres -d noldaga -q && break; sleep 1; done; sleep 3
cd ~/tmp/w128/wt
DB_MIGRATION_DSN="postgresql://postgres:${PW}@127.0.0.1:15436/noldaga" uv run -q --python 3.14 --with-requirements backend/api/requirements.txt python -m backend.shared.db.migrate > $OUT.migrate 2>&1
docker exec -i w69-testdb psql -U postgres -d noldaga -q -v ON_ERROR_STOP=1 <<SQL
ALTER ROLE noldaga_app PASSWORD '$AP';
ALTER ROLE noldaga_service PASSWORD '$SP';
SQL
export TEST_DB_URL="postgresql+psycopg://noldaga_service:${SP}@127.0.0.1:15436/noldaga" TEST_DB_APP_URL="postgresql+psycopg://noldaga_app:${AP}@127.0.0.1:15436/noldaga" TEST_DB_MIGRATION_URL="postgresql+psycopg://postgres:${PW}@127.0.0.1:15436/noldaga"
unset PW AP SP
set +e
uv run -q --python 3.14 --with-requirements backend/api/requirements.txt --with-requirements backend/requirements-dev.txt python -m pytest ${=TESTS} -q -p no:cacheprovider -W ignore -rs --junitxml=$OUT.xml > $OUT.out 2>&1
echo "exit $?" >> $OUT.out
