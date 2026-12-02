# 놀다가 화면 이미지 (nol-frontend, Next.js)
# - 빌드: 저장소 루트에서 ./docker/build.sh frontend
# - NEXT_PUBLIC_* 와 API_PROXY_TARGET은 next build 때 화면 코드·rewrites에 굳으므로 빌드 인자(build-arg)로 받는다.
#   build.sh가 맨 위 .env의 NEXT_PUBLIC_* 값을 넘긴다. 값을 바꾸면 다시 빌드해야 한다.
#   NEXT_PUBLIC_*는 브라우저에 공개되는 값이다. 비밀키를 이 이름으로 만들지 않는다.
# - /api/v1/* 요청은 컨테이너 안에서 http://api:8000 으로 넘긴다(같은 주소 → CORS 불필요, 채팅 WebSocket 포함).

# 1단계: 의존성 설치 + 빌드
FROM node:26-slim AS build
WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
ARG NEXT_PUBLIC_API_BASE=/api/v1
ARG NEXT_PUBLIC_KAKAO_JS_KEY=
ARG NEXT_PUBLIC_SHOW_MOCK_TOOLS=
ARG NEXT_PUBLIC_USE_MOCK_FESTIVALS=
ARG API_PROXY_TARGET=http://api:8000
ENV NEXT_PUBLIC_API_BASE=$NEXT_PUBLIC_API_BASE \
    NEXT_PUBLIC_KAKAO_JS_KEY=$NEXT_PUBLIC_KAKAO_JS_KEY \
    NEXT_PUBLIC_SHOW_MOCK_TOOLS=$NEXT_PUBLIC_SHOW_MOCK_TOOLS \
    NEXT_PUBLIC_USE_MOCK_FESTIVALS=$NEXT_PUBLIC_USE_MOCK_FESTIVALS \
    API_PROXY_TARGET=$API_PROXY_TARGET
RUN npx next build && npm prune --omit=dev

# 2단계: 실행에 필요한 것만
FROM node:26-slim
WORKDIR /app
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1
COPY --from=build --chown=node:node /app/package.json /app/next.config.ts ./
COPY --from=build --chown=node:node /app/node_modules ./node_modules
COPY --from=build --chown=node:node /app/.next ./.next
COPY --from=build --chown=node:node /app/public ./public
USER node
EXPOSE 3000
HEALTHCHECK --interval=15s --timeout=3s --start-period=20s --retries=3 \
  CMD ["node", "-e", "fetch('http://127.0.0.1:3000/').then(r=>process.exit(r.status<500?0:1)).catch(()=>process.exit(1))"]
CMD ["npx", "next", "start", "-H", "0.0.0.0", "-p", "3000"]
