#!/usr/bin/env bash
# 도커 컴포즈 서비스 시작 (이미지는 미리 ./docker/build.sh 로 만들어 둔다)
#   ./docker/start.sh                 전체
#   ./docker/start.sh api web         일부만
#   BACKEND_VERSION=261202-1530 ./docker/start.sh   이전 버전으로 되돌리기 (AGENTS_VERSION·FRONTEND_VERSION도 같음)
#
# DB가 비어 있으면(DB가 없거나 표가 하나도 없으면) docker/backup/db-backup-*.sql 중 가장 최근 파일로 복원한 뒤 시작한다.
#   - "가장 최근" = 파일 이름의 시각(db-backup-YYMMDD-hhmm.sql)이 가장 늦은 것
#   - 다른 파일로:  RESTORE_FILE=docker/backup/db-backup-261202-1605.sql ./docker/start.sh
#   - 복원 안 함:   NOL_RESTORE=0 ./docker/start.sh   (빈 DB로 시작 → migrate가 001~부터 표를 만듦)
#   - DB에 표가 하나라도 있으면 절대 복원하지 않는다(기존 데이터 보호).
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/_common.sh"
need_env

for name in backend agents frontend; do
  var="$(echo "$name" | tr a-z A-Z)_VERSION"
  tag="${!var:-latest}"
  if ! docker image inspect "nol-$name:$tag" >/dev/null 2>&1; then
    echo "이미지 nol-$name:$tag 이 없습니다. 먼저 ./docker/build.sh $name" >&2
    exit 1
  fi
done

# ── 1) DB만 먼저 올리고 준비될 때까지 기다림 ───────────────────────────
compose up -d db
echo "DB 준비 기다리는 중..."
# 처음 만드는 볼륨이면 공식 이미지가 초기화용 임시 서버를 먼저 띄운다(TCP 없음).
# 그래서 컨테이너 안에서 TCP(127.0.0.1)로 확인해야 진짜 서버가 뜬 뒤를 잡을 수 있다.
for _ in $(seq 1 90); do
  docker exec nol-db pg_isready -q -h 127.0.0.1 -U postgres 2>/dev/null && break
  sleep 2
done
docker exec nol-db pg_isready -q -h 127.0.0.1 -U postgres || { echo "DB가 3분 안에 준비되지 않았습니다: docker logs nol-db" >&2; exit 1; }

psql_admin() { docker exec -i -e PGOPTIONS='-c client_min_messages=warning' nol-db psql -X -q -At -U postgres "$@"; }

# ── 2) DB가 비어 있으면 최신 백업으로 복원 ─────────────────────────────
DB_NAME_VALUE="$(env_value DB_NAME noldaga)"
db_table_count() {
  if [[ "$(psql_admin -d postgres -c "select count(*) from pg_database where datname = '$DB_NAME_VALUE'")" == 0 ]]; then
    echo 0
  else
    psql_admin -d "$DB_NAME_VALUE" -c "select count(*) from information_schema.tables where table_schema not in ('pg_catalog','information_schema')"
  fi
}

tables="$(db_table_count)"
if [[ "$tables" != 0 ]]; then
  echo "DB '$DB_NAME_VALUE'에 표 ${tables}개 → 기존 데이터로 시작 (복원 안 함)"
elif [[ "${NOL_RESTORE:-1}" == 0 ]]; then
  echo "DB가 비어 있지만 NOL_RESTORE=0 → 복원 없이 시작"
else
  backup="${RESTORE_FILE:-}"
  if [[ -z "$backup" ]]; then
    backup="$(ls -1 "$DOCKER_DIR"/backup/db-backup-*.sql 2>/dev/null | sort | tail -n 1 || true)"
  fi
  if [[ -z "$backup" ]]; then
    echo "DB가 비어 있고 docker/backup/db-backup-*.sql 이 없음 → 빈 DB로 시작 (migrate가 표를 만듦)"
  else
    [[ -f "$backup" ]] || { echo "백업 파일이 없습니다: $backup" >&2; exit 1; }
    echo "DB가 비어 있음 → 백업으로 복원: $(basename "$backup") ($(du -h "$backup" | cut -f1))"
    # 백업(pg_dumpall)의 관리자 계정(postgres) 줄은 빼고 넣는다:
    #   지금 접속한 계정은 지울 수 없고, 비밀번호를 백업 값으로 바꾸면 .env의 POSTGRES_PASSWORD와 달라져 migrate가 실패한다.
    sed -E '/^DROP ROLE IF EXISTS postgres;$/d; /^CREATE ROLE postgres;$/d; /^ALTER ROLE postgres WITH /d' "$backup" \
      | psql_admin -d postgres -v ON_ERROR_STOP=1 >/dev/null
    tables="$(db_table_count)"
    if [[ "$tables" == 0 ]]; then
      echo "복원했지만 DB '$DB_NAME_VALUE'에 표가 없습니다. 백업 안의 DB 이름과 .env의 DB_NAME이 같은지 확인하세요." >&2
      exit 1
    fi
    echo "복원 완료: DB '$DB_NAME_VALUE' 표 ${tables}개 (계정 비밀번호는 이어서 role-passwords가 .env 값으로 맞춤)"
  fi
fi

# ── 3) 나머지 서비스 시작 (migrate → role-passwords → api → web·agent-worker, scheduler) ──
compose up -d "$@"
compose ps
