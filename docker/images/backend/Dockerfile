# 놀다가 백엔드 API 이미지 (nol-backend)
# - 빌드: 저장소 루트에서 ./docker/build.sh backend
#   (직접: docker build -f docker/images/backend/Dockerfile -t nol-backend .)
# - 하나의 이미지로 api(uvicorn)·migrate·role-passwords·scheduler를 실행한다. 실행 명령은 compose.yaml에서 고른다.
# - 바탕: infra/deployment/backend.Dockerfile(한태경 11/24) + 채팅 WebSocket 패키지(requirements-realtime.txt)
# - 비밀값(비밀번호·키)은 이미지에 넣지 않는다: ENV·ARG·COPY 금지. 실행할 때 환경변수로만 받는다(SEC-07).
FROM python:3.14-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    # API는 api.*, 공통 코드는 shared.*·backend.* 로 불러온다(backend/tests/conftest.py와 같은 경로).
    PYTHONPATH=/app:/app/backend

WORKDIR /app

# 의존성만 먼저 설치해 코드가 바뀌어도 이 층을 다시 쓰게 한다.
# requirements-realtime.txt는 requirements.txt를 포함하고 채팅 WebSocket(websockets)을 더한다.
COPY backend/api/requirements.txt backend/api/requirements-realtime.txt /tmp/requirements/
COPY backend/agents/requirements.txt /tmp/requirements/agents.txt
RUN pip install -r /tmp/requirements/requirements-realtime.txt -r /tmp/requirements/agents.txt \
 && rm -rf /tmp/requirements

# 앱 코드와 마이그레이션 SQL (migrate.py가 저장소 기준 Docs/Step 2/db를 읽는다)
COPY backend /app/backend
COPY ["Docs/Step 2/db", "/app/Docs/Step 2/db"]
COPY infra/deployment/set_role_passwords.py /app/infra/deployment/set_role_passwords.py

# root가 아닌 계정으로 실행. /var/lib/noldaga = 사용량 기록·탈퇴 기록(볼륨 nol-state)
RUN useradd --create-home --uid 10001 --shell /usr/sbin/nologin noldaga \
 && install -d -o noldaga -g noldaga -m 700 /var/lib/noldaga
USER noldaga

WORKDIR /app/backend
EXPOSE 8000

# /api/v1/health: DB·Redis가 설정돼 있으면 둘 다 확인하고, 하나라도 안 되면 503(→ unhealthy)
HEALTHCHECK --interval=10s --timeout=3s --start-period=15s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=2)"]

CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]
