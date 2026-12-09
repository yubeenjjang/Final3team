#!/usr/bin/env bash
# 놀다가 DB 시험 실행기 — 운영과 같은 이미지(pgvector/pgvector:pg17)를 새로 띄워 DDL·시험·백업 시험·실행 계획을 순서대로 실행하고 지움
# 사용법: ./run_tests.sh  (결과는 화면과 results_YYYY-MM-DD.log에 남음)
set -euo pipefail
# Git Bash가 Docker 컨테이너 내부의 /tmp 경로를 Windows 경로로 바꾸지 않게 한다.
export MSYS_NO_PATHCONV=1
cd "$(dirname "$0")"
IMG=pgvector/pgvector:pg17
NAME=noldaga-dbtest-$$
LOG="results_$(date +%F).log"
PSQL=(docker exec -i "$NAME" psql -U postgres -d noldaga -v ON_ERROR_STOP=1 -X)
# 마이그레이션은 파일 단위 트랜잭션으로 실행한다. psql -1은 -f 또는 -c와 함께 쓴다.
# 시험 SQL(tests_*.sql)은 파일 안에서 BEGIN/ROLLBACK을 직접 쓰므로 -1 없이 실행
PSQL_TX=(docker exec -i "$NAME" psql -U postgres -d noldaga -1 -v ON_ERROR_STOP=1 -X -f -)
cleanup() { docker rm -f "$NAME" >/dev/null 2>&1 || true; }
trap cleanup EXIT

{
echo "# 놀다가 DB 시험 결과 — $(date '+%F %T %Z')"
docker run -d --name "$NAME" -e POSTGRES_PASSWORD=test -e POSTGRES_DB=noldaga "$IMG" >/dev/null
for i in $(seq 1 60); do docker exec "$NAME" pg_isready -U postgres -d noldaga >/dev/null 2>&1 && break; sleep 1; done
sleep 2
echo "## 환경"
"${PSQL[@]}" -tAc "SELECT version()"
echo "이미지: $IMG ($(docker image inspect "$IMG" --format '{{index .RepoDigests 0}}'))"

echo "## 1. 001 기본 DDL (001_schema_v0.3.1.sql = 04_DDL_v0.3.sql)"
"${PSQL_TX[@]}" -q < 001_schema_v0.3.1.sql
"${PSQL[@]}" -tAc "SELECT 'extensions: ' || string_agg(extname || ' ' || extversion, ', ') FROM pg_extension WHERE extname IN ('vector','pg_trgm')"
"${PSQL[@]}" -tAc "SELECT '001 뒤 테이블 ' || count(*) FROM pg_tables WHERE schemaname='public'"
"${PSQL[@]}" -tAc "SELECT '001 뒤 외래키 ' || count(*) FROM pg_constraint c JOIN pg_namespace n ON n.oid=c.connamespace WHERE n.nspname='public' AND contype='f'"

echo "## 2. 002 마이그레이션 적용 → 되돌리기 → 다시 적용"
"${PSQL_TX[@]}" -q < 002_assistant_runs.sql
"${PSQL_TX[@]}" -q < 002_assistant_runs_down.sql
"${PSQL[@]}" -tAc "SELECT '되돌린 뒤 assistant_runs 있음? ' || (to_regclass('public.assistant_runs') IS NOT NULL)"
"${PSQL_TX[@]}" -q < 002_assistant_runs.sql
echo "## 2-1. 003 마이그레이션(축제 이미지 칸) 적용 → 되돌리기 → 다시 적용"
"${PSQL_TX[@]}" -q < 003_festival_images.sql
"${PSQL_TX[@]}" -q < 003_festival_images_down.sql
"${PSQL[@]}" -tAc "SELECT '되돌린 뒤 thumbnail_url 있음? ' || EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='festivals' AND column_name='thumbnail_url')"
"${PSQL_TX[@]}" -q < 003_festival_images.sql
echo "## 2-2. 004 마이그레이션(핫한 축제·개인정보) 적용 → 되돌리기 → 다시 적용"
"${PSQL_TX[@]}" -q < 004_trends_and_privacy.sql
"${PSQL_TX[@]}" -q < 004_trends_and_privacy_down.sql
"${PSQL[@]}" -tAc "SELECT '되돌린 뒤 festival_trends 있음? ' || (to_regclass('public.festival_trends') IS NOT NULL)"
"${PSQL_TX[@]}" -q < 004_trends_and_privacy.sql
echo "## 2-3. 005 마이그레이션(추천·친구) 적용 → 되돌리기 → 다시 적용"
"${PSQL_TX[@]}" -q < 005_recommend_and_friends.sql
"${PSQL_TX[@]}" -q < 005_recommend_and_friends_down.sql
"${PSQL[@]}" -tAc "SELECT '되돌린 뒤 friendships 있음? ' || (to_regclass('public.friendships') IS NOT NULL)"
"${PSQL_TX[@]}" -q < 005_recommend_and_friends.sql
echo "## 2-4. 006 마이그레이션(방문 코스·공지 이력) 적용 → 되돌리기 → 다시 적용"
"${PSQL_TX[@]}" -q < 006_visit_course_and_notices.sql
"${PSQL_TX[@]}" -q < 006_visit_course_and_notices_down.sql
"${PSQL[@]}" -tAc "SELECT '되돌린 뒤 notice_events 있음? ' || (to_regclass('public.notice_events') IS NOT NULL)"
"${PSQL_TX[@]}" -q < 006_visit_course_and_notices.sql
echo "## 2-5. 007 마이그레이션(동행·채팅·알림·신고) 적용 → 되돌리기 → 다시 적용"
"${PSQL_TX[@]}" -q < 007_companion_chat_notifications.sql
"${PSQL_TX[@]}" -q < 007_companion_chat_notifications_down.sql
"${PSQL[@]}" -tAc "SELECT '되돌린 뒤 chat_messages 있음? ' || (to_regclass('public.chat_messages') IS NOT NULL)"
"${PSQL_TX[@]}" -q < 007_companion_chat_notifications.sql
"${PSQL[@]}" -tAc "SELECT '007까지 적용 뒤 테이블 ' || count(*) || ', RLS 켜진 테이블 ' || count(*) FILTER (WHERE rowsecurity) FROM pg_tables WHERE schemaname='public'"
echo "## 2-6. 008 마이그레이션(교차 검토 반영) 적용 → 되돌리기 → 다시 적용"
"${PSQL_TX[@]}" -q < 008_review_fixes.sql
"${PSQL_TX[@]}" -q < 008_review_fixes_down.sql
"${PSQL[@]}" -tAc "SELECT '되돌린 뒤 companion_posts.hidden_at 있음? ' || EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='companion_posts' AND column_name='hidden_at')"
"${PSQL_TX[@]}" -q < 008_review_fixes.sql
"${PSQL[@]}" -tAc "SELECT '008까지 적용 뒤 테이블 ' || count(*) || ', RLS 켜진 테이블 ' || count(*) FILTER (WHERE rowsecurity) FROM pg_tables WHERE schemaname='public'"
"${PSQL[@]}" -tAc "SELECT '008 뒤 외래키 ' || count(*) FROM pg_constraint c JOIN pg_namespace n ON n.oid=c.connamespace WHERE n.nspname='public' AND contype='f'"
echo "## 2-7. 009 마이그레이션(기능 상세 시나리오) 적용 → 되돌리기 → 다시 적용"
"${PSQL_TX[@]}" -q < 009_scenario_v1.sql
"${PSQL_TX[@]}" -q < 009_scenario_v1_down.sql
"${PSQL[@]}" -tAc "SELECT '되돌린 뒤 route_requests.origin_type 있음? ' || EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='route_requests' AND column_name='origin_type')"
"${PSQL_TX[@]}" -q < 009_scenario_v1.sql
"${PSQL[@]}" -tAc "SELECT '009까지 적용 뒤 테이블 ' || count(*) || ', RLS 켜진 테이블 ' || count(*) FILTER (WHERE rowsecurity) FROM pg_tables WHERE schemaname='public'"

echo "## 3. 시험 SQL (tests_v0.3.2.sql)"
"${PSQL[@]}" < tests_v0.3.2.sql 2>&1 | sed -n 's/^.*NOTICE:  //p; /ALL SQL TESTS PASSED/p'

echo "## 4. 010 공개 원본 권한 적용·되돌리기·재적용"
# 010에는 자체 BEGIN/COMMIT이 있고, 011은 -1로 적용한다.
"${PSQL[@]}" -q -f - < 010_festival_sources_public.sql
"${PSQL[@]}" -q -v applied=true -v reapplied=false -f - < tests_010_festival_sources_public.sql
"${PSQL[@]}" -q -f - < 010_festival_sources_public_down.sql
"${PSQL[@]}" -q -v applied=false -v reapplied=false -f - < tests_010_festival_sources_public.sql
"${PSQL[@]}" -q -f - < 010_festival_sources_public.sql
"${PSQL[@]}" -q -v applied=true -v reapplied=true -f - < tests_010_festival_sources_public.sql

echo "## 4-1. 기존 귀가 데이터 → 011 적용·되돌리기·재적용"
"${PSQL_TX[@]}" -q -v seed=true -v applied=false < tests_011_route_access_token.sql
"${PSQL[@]}" -t -f - < precheck_011_route_access_token.sql
"${PSQL_TX[@]}" -q < 011_route_access_token.sql
"${PSQL[@]}" -q -v seed=false -v applied=true -f - < tests_011_route_access_token.sql
"${PSQL_TX[@]}" -q < 011_route_access_token_down.sql
"${PSQL[@]}" -q -v seed=false -v applied=false -f - < tests_011_route_access_token.sql
"${PSQL_TX[@]}" -q < 011_route_access_token.sql
"${PSQL[@]}" -q -v seed=false -v applied=true -f - < tests_011_route_access_token.sql

echo "## 5. 012·013 적용·되돌리기·재적용 및 T25 7일 백업 복원 검증"
"${PSQL[@]}" -q -v seed=true -v applied=false -v restored=false -f - < tests_012_route_backup_evidence.sql
"${PSQL_TX[@]}" -q < 012_route_backup_evidence.sql
"${PSQL[@]}" -q -v seed=false -v applied=true -v restored=false -f - < tests_012_route_backup_evidence.sql
"${PSQL_TX[@]}" -q < 012_route_backup_evidence_down.sql
"${PSQL[@]}" -q -v seed=false -v applied=false -v restored=false -f - < tests_012_route_backup_evidence.sql
"${PSQL_TX[@]}" -q < 012_route_backup_evidence.sql
"${PSQL[@]}" -q -v seed=false -v applied=true -v restored=false -f - < tests_012_route_backup_evidence.sql

"${PSQL[@]}" -q -v seed=true -v applied=false -v restored=false -f - < tests_013_route_purge_evidence.sql
"${PSQL_TX[@]}" -q < 013_route_purge_evidence.sql
"${PSQL[@]}" -q -v seed=false -v applied=true -v restored=false -f - < tests_013_route_purge_evidence.sql
"${PSQL_TX[@]}" -q < 013_route_purge_evidence_down.sql
"${PSQL[@]}" -q -v seed=false -v applied=false -v restored=false -f - < tests_013_route_purge_evidence.sql
"${PSQL_TX[@]}" -q < 013_route_purge_evidence.sql
"${PSQL[@]}" -q -v seed=false -v applied=true -v restored=false -f - < tests_013_route_purge_evidence.sql

echo "## 5-1. 014 축제 분류·공개 RLS 적용·되돌리기·재적용"
"${PSQL_TX[@]}" -q < 014_tourapi_festival_class.sql
"${PSQL[@]}" -q -v applied=true -f - < tests_014_tourapi_festival_class.sql
"${PSQL_TX[@]}" -q < 014_tourapi_festival_class_down.sql
"${PSQL[@]}" -q -v applied=false -f - < tests_014_tourapi_festival_class.sql
"${PSQL_TX[@]}" -q < 014_tourapi_festival_class.sql
"${PSQL[@]}" -q -v applied=true -f - < tests_014_tourapi_festival_class.sql

echo "## 5-2. 015 친구 신청 UNIQUE 사전 검사·적용·되돌리기·재적용"
"${PSQL[@]}" -f - < precheck_015_friendships_request_unique.sql
if duplicate_check=$(
  cat tests_015_friendships_request_unique.sql \
    precheck_015_friendships_request_unique.sql 015_friendships_request_unique.sql |
    "${PSQL[@]}" -qAt -v applied=false -v probe_duplicate=true -f - 2>&1
); then
  echo "T015d FAIL: 중복된 신청 ID가 있는 상태에서 015 적용이 성공했습니다"
  exit 1
fi
if ! grep -qx '1' <<< "$duplicate_check" ||
   ! grep -Fq '015: 중복된 friendships.request_id가 있어 적용을 중단합니다' <<< "$duplicate_check"; then
  printf 'T015d FAIL: 사전 검사 또는 중복 적용 차단 실패\n%s\n' "$duplicate_check"
  exit 1
fi
echo "T015d PASS: 사전 검사에서 중복 1건 발견 및 적용 중단"
"${PSQL_TX[@]}" -q < 015_friendships_request_unique.sql
"${PSQL[@]}" -q -v applied=true -v probe_duplicate=false -f - < tests_015_friendships_request_unique.sql
"${PSQL_TX[@]}" -q < 015_friendships_request_unique_down.sql
"${PSQL[@]}" -q -v applied=false -v probe_duplicate=false -f - < tests_015_friendships_request_unique.sql
"${PSQL_TX[@]}" -q < 015_friendships_request_unique.sql
"${PSQL[@]}" -q -v applied=true -v probe_duplicate=false -f - < tests_015_friendships_request_unique.sql

echo "## 5-3. 016 1:1 방 부분 UNIQUE 사전 검사·적용·되돌리기·재적용"
"${PSQL[@]}" -f - < precheck_016_direct_room_key_partial_unique.sql
"${PSQL_TX[@]}" -q < 016_direct_room_key_partial_unique.sql
"${PSQL[@]}" -q -v applied=true -v probe_down=false -f - < tests_016_direct_room_key_partial_unique.sql
if duplicate_check=$(
  cat tests_016_direct_room_key_partial_unique.sql \
    precheck_016_direct_room_key_partial_unique.sql 016_direct_room_key_partial_unique_down.sql |
    "${PSQL[@]}" -qAt -v applied=true -v probe_down=true -f - 2>&1
); then
  echo "T016e FAIL: 중복 키가 있는 상태에서 전역 UNIQUE가 복원되었습니다"
  exit 1
fi
if ! grep -Fqx '0|1' <<< "$duplicate_check" ||
   ! grep -Fq 'could not create unique index "chat_rooms_direct_key_key"' <<< "$duplicate_check"; then
  printf 'T016e FAIL: 사전 검사 또는 되돌리기 차단 실패\n%s\n' "$duplicate_check"
  exit 1
fi
echo "T016e PASS: 사전 검사에서 되돌리기 충돌 1건 발견 및 되돌리기 차단"
"${PSQL_TX[@]}" -q < 016_direct_room_key_partial_unique_down.sql
"${PSQL[@]}" -q -v applied=false -v probe_down=false -f - < tests_016_direct_room_key_partial_unique.sql
"${PSQL_TX[@]}" -q < 016_direct_room_key_partial_unique.sql
"${PSQL[@]}" -q -v applied=true -v probe_down=false -f - < tests_016_direct_room_key_partial_unique.sql

echo "## 5-4. 017 축제 증가율·신호 적용·되돌리기·재적용"
"${PSQL_TX[@]}" -q < 017_festival_trends_signal.sql
"${PSQL[@]}" -q -v applied=true -v probe_down=false -f - < tests_017_festival_trends_signal.sql
if trend_down_check=$(
  cat tests_017_festival_trends_signal.sql 017_festival_trends_signal_down.sql |
    "${PSQL[@]}" -q -v applied=true -v probe_down=true -f - 2>&1
); then
  echo "T017e FAIL: 004 제약에 맞지 않는 행이 있는데 되돌리기가 성공했습니다"
  exit 1
fi
if ! grep -Eq 'ERROR:.*festival_trends_check1' <<< "$trend_down_check"; then
  printf 'T017e FAIL: 예상과 다른 되돌리기 오류\n%s\n' "$trend_down_check"
  exit 1
fi
echo "T017e PASS: 004 제약에 맞지 않는 행이 있으면 되돌리기 차단"
"${PSQL_TX[@]}" -q < 017_festival_trends_signal_down.sql
"${PSQL[@]}" -q -v applied=false -v probe_down=false -f - < tests_017_festival_trends_signal.sql
"${PSQL_TX[@]}" -q < 017_festival_trends_signal.sql
"${PSQL[@]}" -q -v applied=true -v probe_down=false -f - < tests_017_festival_trends_signal.sql

echo "## 5-5. 018 축제 공개·좌표 출처 적용·되돌리기·재적용"
"${PSQL[@]}" -q -v seed=true -v applied=false -f - < tests_018_festival_publication.sql
"${PSQL_TX[@]}" -q < 018_festival_publication.sql
"${PSQL[@]}" -q -v seed=false -v applied=true -f - < tests_018_festival_publication.sql
"${PSQL_TX[@]}" -q < 018_festival_publication_down.sql
"${PSQL[@]}" -q -v seed=false -v applied=false -f - < tests_018_festival_publication.sql
"${PSQL_TX[@]}" -q < 018_festival_publication.sql
"${PSQL[@]}" -q -v seed=false -v applied=true -f - < tests_018_festival_publication.sql

echo "## 5-6. 019_admin-review 축제 검토 사유 이관·되돌리기·재적용"
"${PSQL[@]}" -q -v seed=true -v applied=false -f - < tests_019_admin-review.sql
"${PSQL_TX[@]}" -q < 019_admin-review.sql
"${PSQL[@]}" -q -v seed=false -v applied=true -f - < tests_019_admin-review.sql
if review_down_check=$(
  {
    echo "UPDATE public.festival_review_queue SET approval_status = 'rejected' WHERE festival_id = 'fst_T19004';"
    cat 019_admin-review_down.sql
  } | "${PSQL_TX[@]}" -q 2>&1
); then
  echo "T019d FAIL: 새 사유로 처리한 결정이 있는데 되돌리기가 성공했습니다"
  exit 1
fi
if ! grep -q '019_admin-review: 새 사유로 처리된 검토 이력' <<< "$review_down_check"; then
  printf 'T019d FAIL: 예상과 다른 되돌리기 오류\n%s\n' "$review_down_check"
  exit 1
fi
echo "T019d PASS: 새 사유로 처리한 결정이 있으면 되돌리기 차단"
"${PSQL_TX[@]}" -q < 019_admin-review_down.sql
"${PSQL[@]}" -q -v seed=false -v applied=false -f - < tests_019_admin-review.sql
"${PSQL_TX[@]}" -q < 019_admin-review.sql
"${PSQL[@]}" -q -v seed=false -v applied=true -f - < tests_019_admin-review.sql
echo "## 5-7. 020 동행 수동 마감·보존 RLS 적용·되돌리기·재적용"
"${PSQL_TX[@]}" -q < 020_companions.sql
"${PSQL[@]}" -q -v applied=true -f - < tests_020_companions.sql
"${PSQL_TX[@]}" -q < 020_companions_down.sql
"${PSQL[@]}" -q -v applied=false -f - < tests_020_companions.sql
"${PSQL_TX[@]}" -q < 020_companions.sql
"${PSQL[@]}" -q -v applied=true -f - < tests_020_companions.sql
echo "## 5-8. 021_chat 채팅 차단·이력 RLS 적용·되돌리기·재적용"
"${PSQL_TX[@]}" -q < 021_chat.sql
"${PSQL[@]}" -q -f - < tests_021_chat.sql
"${PSQL_TX[@]}" -q < 021_chat_down.sql
"${PSQL[@]}" -q -v applied=false -f - < tests_021_chat.sql
"${PSQL_TX[@]}" -q < 021_chat.sql
"${PSQL[@]}" -q -f - < tests_021_chat.sql

echo "## 5-9. 022_notify 신고 처리 메모·조회 인덱스 적용·되돌리기·재적용"
"${PSQL_TX[@]}" -q < 022_notify.sql
"${PSQL[@]}" -q -v applied=true -f - < tests_022_notify.sql
"${PSQL_TX[@]}" -q < 022_notify_down.sql
"${PSQL[@]}" -q -v applied=false -f - < tests_022_notify.sql
"${PSQL_TX[@]}" -q < 022_notify.sql
"${PSQL[@]}" -q -v applied=true -f - < tests_022_notify.sql
echo "## 5-10. 023_notice 공식 공지 통제 버전 적용·되돌리기·재적용"
"${PSQL_TX[@]}" -q < 023_notice.sql
"${PSQL[@]}" -q -f - < tests_023_notice.sql
"${PSQL_TX[@]}" -q < 023_notice_down.sql
"${PSQL_TX[@]}" -q < 023_notice.sql
"${PSQL[@]}" -q -f - < tests_023_notice.sql
echo "## 5-11. 024_admin-festivals 관리자 등록·변경 이력 적용·되돌리기·재적용"
"${PSQL_TX[@]}" -q < 024_admin-festivals.sql
"${PSQL[@]}" -q -v applied=true -f - < tests_024_admin-festivals.sql
if admin_festivals_down_check=$(
  {
    echo "INSERT INTO public.festivals (festival_id, title, region_code) VALUES ('fst_T22002', '축제', 'SEOUL');"
    echo "INSERT INTO public.festival_change_history (festival_id, field, actor, changed_at, reason, actor_user_id) VALUES ('fst_T22002', 'title', 'admin', now(), '보존', '22220000-0000-0000-0000-000000000001');"
    cat 024_admin-festivals_down.sql
  } | "${PSQL_TX[@]}" -q 2>&1
); then
  echo "T022d FAIL: 운영 감사 이력이 있는데 되돌리기가 성공했습니다"
  exit 1
fi
if ! grep -Fq '024_admin-festivals: 등록·수정 감사 이력이 있습니다' <<< "$admin_festivals_down_check"; then
  printf 'T022d FAIL: 예상과 다른 되돌리기 오류\n%s\n' "$admin_festivals_down_check"
  exit 1
fi
echo "T022d PASS: 관리자 감사 이력이 있으면 되돌리기 차단"
"${PSQL_TX[@]}" -q < 024_admin-festivals_down.sql
"${PSQL[@]}" -q -v applied=false -f - < tests_024_admin-festivals.sql
"${PSQL_TX[@]}" -q < 024_admin-festivals.sql
"${PSQL[@]}" -q -v applied=true -f - < tests_024_admin-festivals.sql
echo "## 5-12. 025_assistant 작업 큐·보존 적용·되돌리기·재적용"
"${PSQL_TX[@]}" -q < 025_assistant.sql
"${PSQL[@]}" -q -v applied=true -f - < tests_025_assistant.sql
"${PSQL_TX[@]}" -q < 025_assistant_down.sql
"${PSQL[@]}" -q -v applied=false -f - < tests_025_assistant.sql
"${PSQL_TX[@]}" -q < 025_assistant.sql
"${PSQL[@]}" -q -v applied=true -f - < tests_025_assistant.sql
echo "## 5-13. 026_jobs 정기 작업 회차·경로 요청 보존 적용·되돌리기·재적용"
"${PSQL_TX[@]}" -q < 026_jobs.sql
"${PSQL[@]}" -q -v applied=true -f - < tests_026_jobs.sql
"${PSQL_TX[@]}" -q < 026_jobs_down.sql
"${PSQL[@]}" -q -v applied=false -f - < tests_026_jobs.sql
"${PSQL_TX[@]}" -q < 026_jobs.sql
"${PSQL[@]}" -q -v applied=true -f - < tests_026_jobs.sql

echo "## 5-14. 027_src2 서울시 문화행사 이미지 근거·권한 적용·되돌리기·재적용"
"${PSQL_TX[@]}" -q < 027_src2.sql
"${PSQL[@]}" -q -v applied=true -f - < tests_027_src2.sql
"${PSQL_TX[@]}" -q < 027_src2_down.sql
"${PSQL[@]}" -q -v applied=false -f - < tests_027_src2.sql
"${PSQL_TX[@]}" -q < 027_src2.sql
"${PSQL[@]}" -q -v applied=true -f - < tests_027_src2.sql

echo "## 5-15. 028_review-fix 경로 캐시 메타 보존 적용·되돌리기·재적용"
"${PSQL_TX[@]}" -q < 028_review-fix.sql
"${PSQL[@]}" -q -v applied=true -f - < tests_028_review-fix.sql
"${PSQL_TX[@]}" -q < 028_review-fix_down.sql
"${PSQL[@]}" -q -v applied=false -f - < tests_028_review-fix.sql
"${PSQL_TX[@]}" -q < 028_review-fix.sql
"${PSQL[@]}" -q -v applied=true -f - < tests_028_review-fix.sql

echo "## 5-16. 029_rag-review RAG 공식 문서 승인 이력 적용·되돌리기·재적용"
"${PSQL_TX[@]}" -q < 029_rag-review.sql
"${PSQL[@]}" -q -v applied=true -f - < tests_029_rag-review.sql
"${PSQL_TX[@]}" -q < 029_rag-review_down.sql
"${PSQL[@]}" -q -v applied=false -f - < tests_029_rag-review.sql
"${PSQL_TX[@]}" -q < 029_rag-review.sql
"${PSQL[@]}" -q -v applied=true -f - < tests_029_rag-review.sql

echo "## 5-17. 030_five_types 맞춤 추천 5유형 원문·태그 사전 검사·적용·되돌리기·재적용"
# tests_v0.3.2.sql이 남긴 옛 태그 줄(photo_spot·relaxed)이 있으면 적용이 중단되는지 먼저 확인한다.
if legacy_tags_check=$("${PSQL_TX[@]}" -q < 030_five_types.sql 2>&1); then
  echo "T030p FAIL: 옛 tag 값이 남아 있는데 030 적용이 성공했습니다"
  exit 1
fi
if ! grep -Fq '030_five_types: 옛 tag 값이 남아 있어 적용을 중단합니다' <<< "$legacy_tags_check"; then
  printf 'T030p FAIL: 예상과 다른 사전 검사 오류\n%s\n' "$legacy_tags_check"
  exit 1
fi
echo "T030p PASS: 옛 tag 값이 있으면 030 적용 차단"
"${PSQL[@]}" -q -c "DELETE FROM public.festival_tags WHERE festival_id = 'fst_000001' AND rule_id IN ('kw_photo_v1', 'kw_relaxed_v1');"
"${PSQL_TX[@]}" -q < 030_five_types.sql
"${PSQL[@]}" -q -v applied=true -f - < tests_030_five_types.sql
"${PSQL_TX[@]}" -q < 030_five_types_down.sql
"${PSQL[@]}" -q -v applied=false -f - < tests_030_five_types.sql
"${PSQL_TX[@]}" -q < 030_five_types.sql
"${PSQL[@]}" -q -v applied=true -f - < tests_030_five_types.sql

echo "## 5-18. 033_rag_document_provenance RAG 근거·재확인 기한 적용·되돌리기 중단·되돌리기·재적용"
"${PSQL_TX[@]}" -q < 033_rag_document_provenance.sql
"${PSQL[@]}" -q -v applied=true -f - < tests_033_rag_document_provenance.sql
# 근거·재확인 값이 든 문서가 있으면 되돌리기가 중단되고 값이 남는지 확인한다.
"${PSQL[@]}" -q -c "INSERT INTO public.rag_documents (document_id, title, category, source_url, collected_at, checksum, doc_key)
  VALUES ('00000000-0000-0000-0000-00000000e033', '되돌리기 시험', 'faq', 'https://example.test/p033', now(), 'p033', 'p033-guide');"
if provenance_down=$("${PSQL_TX[@]}" -q < 033_rag_document_provenance_down.sql 2>&1); then
  echo "T033p FAIL: 근거 값이 있는데 033 되돌리기가 성공했습니다"
  exit 1
fi
if ! grep -Fq '033_rag_document_provenance: 보존해야 하는 RAG 문서 정보가 있습니다' <<< "$provenance_down"; then
  printf 'T033p FAIL: 예상과 다른 되돌리기 오류\n%s\n' "$provenance_down"
  exit 1
fi
if [ "$("${PSQL[@]}" -tAc "SELECT count(*) FROM public.rag_documents WHERE doc_key = 'p033-guide'")" != "1" ]; then
  echo "T033p FAIL: 되돌리기 중단 뒤 근거 값이 남지 않았습니다"
  exit 1
fi
echo "T033p PASS: 근거 값이 있으면 033 되돌리기 중단, 값 유지"
"${PSQL[@]}" -q -c "DELETE FROM public.rag_documents WHERE document_id = '00000000-0000-0000-0000-00000000e033';"
"${PSQL_TX[@]}" -q < 033_rag_document_provenance_down.sql
"${PSQL[@]}" -q -v applied=false -f - < tests_033_rag_document_provenance.sql
"${PSQL_TX[@]}" -q < 033_rag_document_provenance.sql
"${PSQL[@]}" -q -v applied=true -f - < tests_033_rag_document_provenance.sql

archive=/tmp/noldaga_long_term.dump
restore_db=noldaga_backup_restore
tr -d '\r' < backup_long_term.sh | docker exec -i "$NAME" bash -s -- -U postgres -d noldaga --file="$archive"
docker exec "$NAME" createdb -U postgres -T template0 "$restore_db"
docker exec "$NAME" pg_restore -U postgres -d "$restore_db" --single-transaction "$archive"
docker exec -i "$NAME" psql -U postgres -d "$restore_db" -v ON_ERROR_STOP=1 -X -q \
  -v seed=false -v applied=false -v restored=true -f - < tests_012_route_backup_evidence.sql
docker exec -i "$NAME" psql -U postgres -d "$restore_db" -v ON_ERROR_STOP=1 -X -q \
  -v seed=false -v applied=false -v restored=true -f - < tests_013_route_purge_evidence.sql
"${PSQL[@]}" < tests_v0.3.2_after_backup.sql 2>&1 | sed -n 's/^.*NOTICE:  //p; /PASSED/p'

echo "## 6. 실행 계획 (explain_v0.3.2.sql)"
"${PSQL[@]}" -q < explain_v0.3.2.sql 2>&1 | grep -E '^--- |Scan|Rows Removed|Execution Time|Planning Time|Buffers' | sed 's/^ *//'

echo "## 끝 — 시험용 컨테이너는 지움 (AWS 서버 실행 아님)"
} 2>&1 | tee "$LOG"
