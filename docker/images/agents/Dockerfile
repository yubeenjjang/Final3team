# 놀다가 에이전트 워커 이미지 (nol-agents)
# - 빌드: 저장소 루트에서 ./docker/build.sh agents
# - 지금: 챗봇(A06) 작업을 PostgreSQL 큐에서 꺼내 Festival Agent를 실행하는 워커(api/jobs/assistant_worker.py).
#   워커가 api 코드(큐·스키마)와 agents 코드(Festival Agent)를 함께 쓰므로 backend/ 전체를 넣는다.
# - 나중: backend/agents/celery_app.py·tasks.py가 구현되면 compose.yaml의 command만 celery worker로 바꾼다.
#   에이전트를 여러 워커로 나누면 compose.yaml에 서비스를 더하고(nol-agent-<이름>) 같은 이미지를 쓴다.
# - 비밀값은 이미지에 넣지 않는다(실행할 때 환경변수로만).
FROM python:3.14-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app:/app/backend

WORKDIR /app

COPY backend/api/requirements.txt /tmp/requirements/api.txt
COPY backend/agents/requirements.txt /tmp/requirements/agents.txt
RUN pip install -r /tmp/requirements/api.txt -r /tmp/requirements/agents.txt \
 && rm -rf /tmp/requirements

COPY backend /app/backend

RUN useradd --create-home --uid 10001 --shell /usr/sbin/nologin noldaga
USER noldaga

WORKDIR /app/backend
ENV ASSISTANT_PROVIDER=db
CMD ["python", "-m", "api.jobs.assistant_worker"]
