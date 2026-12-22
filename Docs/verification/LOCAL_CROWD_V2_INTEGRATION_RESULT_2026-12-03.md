# 귀갓길 혼잡 적음 v2 보존·통합 및 WSL 로컬 실행 결과

## 작업 범위와 Git 결과

- 작업 브랜치: `backup/yubeen-crowd-map`만 사용. 시작 HEAD `4abdd6a`, 최신 `origin/main` `dc0c772`.
- 귀갓길 v2의 실제 코드·테스트 25개 파일을 SHA-256 대조 후 `C:\Users\Public\Documents\ESTsoft\CreatorTemp\noldaga-crowd-v2-backup-2026-12-03`에 백업했다. `.env`와 임시 산출물은 이 백업에 포함하지 않았다.
- 보존 커밋: `d9c4684 feat: preserve crowd-aware return route v2 implementation` (25개 파일, 2,451줄 추가·37줄 삭제).
- 통합 커밋: `1ecebb7 Merge origin/main into backup/yubeen-crowd-map`. 귀갓길 변경 파일과 main 변경 파일의 직접 충돌은 없었으며, 충돌 파일도 없었다. main 브랜치, 원격 브랜치, PR은 변경하지 않았다.
- 백엔드 전체 회귀에서 드러난 기존 후보 키 검사 1곳은 카카오 후보의 v2 `walk_m_scope` 필드를 반영했다.

## 줄바꿈과 로컬 파일

- Windows Git 전역 `core.autocrlf=true`, 저장소의 줄바꿈 속성 미지정, LF/CRLF 혼재가 대량 수정 표시의 원인이다. `git diff --ignore-cr-at-eol`로 실제 변경 13개 추적 파일을 확인했다. 귀갓길 신규 파일 12개를 합쳐 25개를 보존 커밋에 포함했다.
- `frontend/tsconfig.json`의 수정 표시는 줄바꿈 차이뿐이다. `git diff --ignore-cr-at-eol`에는 남은 코드 차이가 없다. 이 파일은 커밋에 포함하지 않았다. 전역 Git 설정은 바꾸지 않았다.
- 기존 미추적 보고서, `output/`, `.tmp/`, 로컬 호출 한도 파일은 선별 커밋에서 제외했다. `frontend/node_modules`는 WSL의 설치 디렉터리를 가리키는 로컬 링크다.

## WSL·DB 확인

- WSL Ubuntu에서 Python 3.12.3, `uv`, NVM의 Node 22.23.3, npm 10.9.9를 확인했다. 실제 테스트 실행에는 `uv`가 준비한 Python 3.14 환경을 사용했다.
- 기존 루트 `.env`의 DB 앱·서비스 비밀번호가 실행 중인 로컬 DB 컨테이너의 계정 설정과 달랐다. 기존 파일을 WSL 사용자 전용 위치에 백업한 뒤 **이 작업 경로의 로컬 `.env`만** 현재 로컬 컨테이너와 맞췄고 LF로 저장했다. 값은 이 문서에 기록하지 않았다.
- DB 읽기 전용 접속 성공. `public.festivals` 존재, 마이그레이션 32번까지 적용됨. API health는 `db=ok`로 200, 축제 목록은 `is_mock=false`·총 878건으로 응답했다. DB 초기화·마이그레이션·데이터 쓰기는 수행하지 않았다.
- 루트 `.env`의 `UTIC_ENABLED=true`는 API 기동 때 외부 갱신을 시작할 수 있으므로 최종 검증 실행에서는 `UTIC_ENABLED=false`를 환경변수로 덮었다. 첫 광범위 테스트 실행에는 UTIC 갱신 실패 로그가 있어 외부 요청 시도 여부와 전체 호출 수를 확인할 수 없다. 실제 귀갓길·TMAP·카카오·서울시 API 호출은 의도적으로 수행하지 않았다. 해당 공급원들의 호출 수는 테스트 명령 기준 0회이며, UTIC을 포함한 모든 외부 요청의 총합은 미계측이다.
- 프론트엔드 `.env.local`은 이전 임시 API 포트를 가리켜 프록시 오류가 났다. 실행 환경변수 `LOCAL_API_PROXY_TARGET`만 로컬 백엔드로 덮어 해결했다. 원본 설정 파일은 변경하지 않았다.

## 실행·검증 결과

- 귀갓길 v2 단위 테스트: 58 통과.
- 병합 후 귀갓길·기존 혼잡 지도 관련 회귀: 132 통과.
- 프론트엔드 귀갓길 테스트: 33 통과. 타입 검사 및 변경 파일 ESLint 통과.
- 전체 백엔드 회귀: 최종 실행 **1,163 통과·129 건너뜀·0 실패**(서브테스트 17 통과). 첫 실행은 1,147 통과·129 건너뜀·16 실패였고, 다수는 누락된 `pytest-asyncio` 때문이었다. 플러그인을 추가하고 카카오 후보 키 검사를 갱신한 후 전체를 다시 실행했다. `pytest-asyncio`는 검증 명령에만 추가했으며 저장소 의존성 파일은 변경하지 않았다.
- 백엔드 `http://localhost:8000/docs`, health, 프론트엔드 `http://localhost:3000/`와 프록시 health가 모두 200을 반환했다. `/mnt/c`에서 Next 첫 화면 컴파일이 지연돼 WSL 파일시스템의 소스 사본에서 webpack 모드로 실행했다.

## 사용자가 WSL에서 직접 실행하는 명령

다음 두 터미널에서 실행한다. 실행 전 로컬 DB 컨테이너가 떠 있어야 한다. `.env`는 이 작업 경로의 로컬 파일을 사용한다.

```bash
# 터미널 1: 백엔드
cd /mnt/c/final_project_3team/backend
UTIC_ENABLED=false uv run --with-requirements api/requirements-realtime.txt \
  uvicorn api.main:app --host 127.0.0.1 --port 8000 --env-file ../.env
```

```bash
# 터미널 2: 프론트엔드 (WSL 파일시스템의 검증 사본)
cd /home/yubeen/noldaga-crowd-v2-frontend
source ~/.nvm/nvm.sh
set -a; source /mnt/c/final_project_3team/.env; set +a
export LOCAL_API_PROXY_TARGET=http://127.0.0.1:8000
npm run dev -- --webpack
```

원본 프론트엔드 코드를 다시 수정하면 아래 명령으로 검증 사본을 동기화한 후 재시작한다. `node_modules`와 빌드 결과는 복사하지 않는다.

```bash
cd /mnt/c/final_project_3team/frontend
tar --exclude=node_modules --exclude=.next --exclude=playwright-report --exclude=test-results -cf - . \
  | tar -C /home/yubeen/noldaga-crowd-v2-frontend -xf -
```

## 브라우저 확인 순서와 남은 항목

1. `http://localhost:8000/api/v1/health`에서 `db=ok` 확인.
2. `http://localhost:3000/`에서 실제 축제 목록 확인.
3. 실제 축제를 선택하고 귀갓길 입력·결과·혼잡 적음 추천을 직접 확인. 이 단계의 실제 외부 공급원 호출은 사용자가 진행한다.

현재 `.env`의 경로 공급원은 `real`이다. 실제 귀갓길 요청 전 팀의 호출 한도를 확인해야 한다. 이번 작업에서는 실제 귀갓길 브라우저 테스트를 하지 않았다. 원격 push와 PR도 수행하지 않았다.

## 최종 확인

전체 백엔드 회귀는 1,163 통과·129 건너뜀·0 실패다. `frontend/tsconfig.json`에는 줄바꿈 차이만 남았다. 기존 미추적 산출물과 로컬 `node_modules` 링크는 Git 커밋 대상에서 제외했다.

## 후속 점검: 귀갓길 결과 unavailable

브라우저에서 귀갓길 3건이 HTTP 200으로 접수됐으나 결과는 모두 `unavailable`이었다. DB의 최근 3건 오류 코드는 `ROUTE_UPSTREAM_ERROR`였다. 원인은 루트 `.env`의 `ROUTE_QUOTA_FILE=/state/route_quota.json` 등 3개 사용량 경로가 Docker 전용 경로였고, WSL 직접 실행 환경에는 `/state`가 없어 잠금 파일 열기가 실패한 것이다. 경로 공급원 호출 전에 예외가 발생해 일반적인 공급원 오류로 처리됐다.

기존 로컬 Docker 상태 볼륨의 복사본에는 사용량 파일이 없었다. Docker 볼륨은 변경하지 않고, 로컬 `.env`의 경로·혼잡·정보 사용량 경로를 WSL 사용자 디렉터리로 바꾼 뒤 백엔드를 재시작했다. 외부 API 호출 없이 세 경로의 잠금 접근과 사용량 0을 확인했다. 백엔드와 프론트엔드 프록시 health는 모두 200이다. 수정 후 실제 귀갓길 공급원 결과는 사용자가 다시 시도해 확인해야 한다.

## 후속 점검: 혼잡 적음 비교와 카카오 전용 검증

실제 준비된 귀갓길 결과의 공급원은 TMAP이었고 후보는 1개였다. v2 비교 상태는 `insufficient`, 이유는 `fewer_than_two_comparable_candidates`였다. 해당 후보의 보행 관측 시간 범위는 약 9%, 거리 범위는 약 6%였고 역 주변 관측은 없었다. 화면의 선호별 카드는 별도 경로 후보 수를 뜻하지 않는다.

사용자 요청에 따라 로컬 `.env`의 `ROUTE_TMAP_DAILY_LIMIT=0`을 설정하고 백엔드를 재시작했다. 모의 공급원 대체 경로 테스트 4개가 통과했다. 이어 카카오 장소 검색 1회와 카카오 경로 조회 1회만 실제 실행해 후보 3개를 확인했으며, 그중 2개는 지하철·도보 구성이다. 이 점검 전후 TMAP 사용량은 1로 동일했다. 카카오 후보의 실제 v2 관측 비교 결과는 아직 확인하지 않았다.
