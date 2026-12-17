# source env.sh: 부하 도구용 환경. 저장소 .env는 읽지 않도록 이 폴더에서 실행한다.
source "$(dirname "${BASH_SOURCE[0]}")/secrets.env"
export DB_HOST=127.0.0.1 DB_PORT=55432 DB_NAME=noldaga DB_USER_USERNAME=noldaga_app DB_USER_PASSWORD="$APPPW" \
  DB_SERVICE_USERNAME=noldaga_service DB_SERVICE_PASSWORD="$SVCPW" ROUTE_KEY_SECRET="$RKS" \
  REDIS_URL=redis://127.0.0.1:56379/0 ROUTE_METRICS_ENABLED=true ROUTE_DETECTION_P95_MS=3000 \
  ROUTE_PROVIDER=real ASSISTANT_PROVIDER=mock
