# 귀갓길 혼잡 적음 v2 — STEP 12-1 로컬 실행 환경 검증 결과

- 기준: 2026-12-02, `backup/yubeen-crowd-map`, HEAD `4abdd6aac45d27ba716449bf2563c499062a6a06`.
- 현재 worktree `C:/final_project_3team`. 기존 수정·미추적 파일은 모두 보존했다. commit·push·merge, 서비스 코드·DB 스키마 변경은 하지 않았다.

## 실행 결과

| 항목 | 결과 |
|---|---|
| 백엔드 | 기존 `127.0.0.1:8000` 서버가 응답. `/api/v1/health` HTTP 200 |
| 프론트엔드 | 기존 `localhost:3000` 서버가 응답. `/routes/return` HTTP 200 |
| 프론트엔드→백엔드 | `localhost:3000/api/v1/health` HTTP 200. Next.js 프록시 경유 확인 |
| 축제 목록 | `GET /api/v1/festivals` HTTP 200, 6건 |
| 축제 상세 | 목록의 첫 ID로 `GET /api/v1/festivals/{id}` HTTP 200 |
| 귀갓길 화면 | `http://localhost:3000/routes/return` 진입 가능. 입력 전 길찾기 요청은 발생하지 않음 |

서버는 이번 작업에서 새로 기동한 것이 아니라 이미 실행 중이었다. 기존 프로세스를 유지했다. 브라우저에서 직접 눈으로 확인하는 UI 조작은 수행하지 않았으며, 위 화면 진입은 HTTP 응답 확인 결과다. `routeId` 없는 화면 진입은 축제 상세를 자동 조회하고, 축제 선택창을 열면 목록을 조회한다. 이 경로에서는 길찾기·혼잡 외부 API 호출이 없다. `routeId`가 있는 링크는 A05 조회를 자동 실행하므로 이번 점검에서 열지 않았다.

## 환경 및 연결

| 항목 | 결과 |
|---|---|
| Docker/WSL | CLI와 Compose는 설치됨. 현재 세션에서 Docker 엔진 파이프 접근 거부. WSL 목록도 정상 응답하지 않아 Linux 실행 불가 |
| Python | 3.12.7, `uv` 사용 가능. 현재 Python에서 FastAPI·Uvicorn·psycopg·redis·pytest import 가능. `backend/.venv` 없음 |
| Node.js | 24.22.3, `frontend/node_modules`와 Next.js 패키지 존재. npm 버전은 확인하지 못함 |
| 팀 공용 DB | `.env`의 DB 호스트·포트에 TCP 연결 성공. 축제 목록·상세 API 응답으로 애플리케이션 조회 확인. DB 쓰기·마이그레이션 없음 |
| Redis | `.env`에 `REDIS_URL` 없음. 로컬 6379 포트 닫힘. 기존 서버 내부 연결 여부는 확인 불가 |
| 인증키 | `.env`에 카카오 지도 JS 키·서울시 API 키·카카오 REST 키가 설정됨. 값은 출력하지 않음. 실제 인증 성공 여부는 미검증 |
| 공급자 설정 | `ROUTE_PROVIDER=real`, `CROWD_PROVIDER=real`, `ASSISTANT_PROVIDER=openai`. 실제 길찾기·혼잡 요청을 보내면 외부 호출 가능 |
| 주소/CORS | 프론트엔드 API 프록시가 정상 응답. 백엔드 CORS 허용 origin에 `http://localhost:3000` 포함 |
| 포트 | 3000·8000은 기존 서버가 점유하며 HTTP 응답. 6379 닫힘. Docker 엔진 접근 불가로 컨테이너 상태 확인 불가 |

## 접속·실행·종료

- 접속: `http://localhost:3000/routes/return` (일반 화면). 축제 목록은 `http://localhost:3000`, API health는 `http://localhost:8000/api/v1/health`.
- 기존 가이드의 전체 서비스 실행: WSL Ubuntu에서 저장소 루트의 `./docker/start.sh`. 현재 세션에서는 Docker 엔진 접근이 거부되어 실행하지 않았다.
- 기존 가이드의 종료: WSL Ubuntu에서 `./docker/stop.sh`. 현재 실행 중인 서버의 소유·기동 명령은 확인되지 않아 종료하지 않았다. 임의로 해당 명령을 실행하면 기존 세션 서비스가 중단될 수 있다.
- 직접 개발 서버 명령은 저장소 `AGENTS.md` 8절의 백엔드 `uv run ... uvicorn ... --port 8000 --env-file ../.env`, 프론트엔드 `cd frontend` 후 환경 변수 로드 및 `npm run dev`를 따른다. 현재 포트가 점유되어 있어 중복 기동하지 않았다.

## 제한 및 다음 조치

- 실제 외부 길찾기 API 호출: **0회**. 실제 혼잡 API 호출: **0회**. 이번 점검은 health·축제 조회·화면 HTTP 진입만 수행했다.
- 현재 `.env`가 실제 공급자 모드이므로 브라우저에서 경로 검색 버튼을 누르는 STEP 12-2 통합 검증은 사용자 승인 후 진행해야 한다. 카카오맵·서울시 API 인증 성공 여부도 그때 확인한다.
- Linux 실제 `fcntl` 잠금·회귀 테스트: WSL/Docker 접근 문제로 미해결. 로컬 사이트 진입과 별도 검증 항목.
- 격리 PostgreSQL 별도 프로세스 A05 재조회: 격리 DB가 준비되지 않았고 공용 DB에 테스트 데이터를 쓰지 않기로 했으므로 미실행. 별도 검증 항목.
- Google Fonts 다운로드 실패로 중단된 프로덕션 빌드: 개발 서버 진입에는 필요하지 않아 재시도하지 않음. 별도 검증 항목.
- 전체 프론트엔드 테스트의 간헐 실패: 기존 STEP 11 결과를 유지. 이번 단계에서 전체 테스트를 재실행하지 않음. 별도 검증 항목.

**STEP 12-2 준비 상태:** 로컬 화면·API·축제 조회 경로는 사용 가능하다. 실제 카카오맵·서울시 혼잡 API 통합 검증은 미승인 상태이므로 진행하지 않았다. Docker/WSL과 Redis 상태, Linux 및 격리 DB 검증은 후속 확인이 필요하다.
