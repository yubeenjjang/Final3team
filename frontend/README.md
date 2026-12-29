# Frontend

놀다가의 사용자 화면과 관리자 화면을 만드는 폴더입니다.

| 폴더 | 역할 |
| --- | --- |
| `config/` | ESLint·Vitest·Playwright 설정 및 OpenAPI 스키마 사본(`openapi.json`) |
| `public/` | 로고, 이미지, 아이콘 등 정적 파일 |
| `src/app/` | 화면 주소와 각 화면의 진입점 |
| `src/features/festivals/` | 축제 지도·검색·상세·현장 정보·추천 |
| `src/features/routes/` | 축제 가는 길, 귀가 경로, 조회 상태 |
| `src/features/accounts/` | 회원가입·로그인, 프로필, 관심 축제 |
| `src/features/community/` | 동행, 친구, 사용자 간 채팅, 앱 내 알림 |
| `src/features/assistant/` | AI 챗봇과 참고 출처 표시 |
| `src/features/admin/` | 축제 데이터 관리와 장애·복구 시연 화면 |
| `src/components/` | 여러 기능에서 함께 쓰는 화면 요소 |
| `src/lib/` | 공통 API 요청과 실시간 연결 등 공통 도구 |

`app/`은 화면의 위치를 정하고, 실제 화면 기능은 `features/`에 작성합니다.
프론트 코드는 Next.js(App Router), TypeScript, Tailwind CSS로 작성합니다.

## 실행 명령

모든 프론트엔드 명령은 `frontend/` 폴더에서 실행합니다(Node 26, npm 기준).

### 1. 환경변수 준비

설정은 **저장소 맨 위 `.env` 하나**에 둡니다(팀 결정 12/2, 이름 목록은 맨 위 `.env.example`의 "화면" 절). 화면 개발 서버는 그 값을 넘겨 실행합니다: `set -a; source ../.env; set +a; npm run dev`

- `NEXT_PUBLIC_API_BASE`: 보통 비움 → 같은 주소의 `/api/v1` 프록시 사용(`API_PROXY_TARGET`, 기본 `http://127.0.0.1:8000`)
- `NEXT_PUBLIC_KAKAO_JS_KEY`: 카카오 지도 JavaScript 키(비워 두면 OpenStreetMap 지도 표시)
- `NEXT_PUBLIC_SHOW_MOCK_TOOLS`: `1`이면 개발용 모의 시나리오 도구 표시
- `NEXT_PUBLIC_USE_MOCK_FESTIVALS`: `1`이면 개발 서버에서 디자인 확인용 로컬 축제 데이터 사용

### 2. API와 개발 서버 실행

API와 DB가 필요한 흐름은 [로컬 실행 가이드](../Docs/RUN-LOCAL.md)를 따릅니다. API만 직접 실행할 때는 [백엔드 실행 명령](../backend/README.md)을 사용합니다. Docker의 웹 컨테이너가 포트 3000을 쓰고 있으면 개발 서버에 다른 포트를 지정합니다.

```bash
cd frontend
npm ci
set -a; source ../.env; set +a
npm run dev
```

기본 개발 주소는 `http://localhost:3000`입니다.

### 시연용 프로덕션 서버

개발 서버의 중복 렌더링과 파일 재컴파일 영향을 피하려면 백엔드가 준비된 뒤 프론트엔드를
프로덕션 모드로 실행합니다. 먼저 `http://localhost:8000/api/v1/health`가 200인지 확인한 후
다음 명령을 실행하세요.

```sh
cd frontend
npm run demo
```

귀가 화면의 모의 시나리오 선택기는 `NEXT_PUBLIC_SHOW_MOCK_TOOLS=1`일 때만 표시됩니다.
일반 시연에서는 저장소 루트 `.env`의 `NEXT_PUBLIC_SHOW_MOCK_TOOLS`를 `0`으로 유지하세요.

### 3. API 타입 생성·확인·빌드 명령

```sh
npm run gen:api      # config/openapi.json → src/lib/api/schema.d.ts 생성
npm run typecheck    # TypeScript 타입 검사 (tsc --noEmit)
npm run lint         # ESLint 검사 (config/eslint.config.mjs)
npm test             # 단위 시험 (vitest run --config config/vitest.config.ts)
npm run build        # 프로덕션 빌드
npm run e2e          # 흐름 시험 (Playwright, config/playwright.config.ts). F9 챗봇은 백엔드에 REDIS_URL 필요
```

타입 검사, 단위 시험, 빌드는 아래 명령으로 한 번에 확인합니다.

```sh
npm run typecheck && npm test && npm run build
```

`npm run lint`는 별도로 실행합니다. CI의 프론트엔드 검사 항목은 [CI 워크플로](../.github/workflows/ci.yml)에서 확인합니다.
