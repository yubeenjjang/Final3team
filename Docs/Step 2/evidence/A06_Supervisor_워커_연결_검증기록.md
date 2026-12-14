# A06 Supervisor 워커 연결 및 검증 기록

2026-12-14 · `yubeenjjang/Final3team` · 기존 `yubeen-crowd-runner` worktree의 `yubeen`

## 병합과 기존 작업 보존

- 작업 전 HEAD는 `ff6d23d`, 진행 중이던 병합의 `MERGE_HEAD`는 `8a66640`이었다. 기본 세션 경로는 별개 worktree인 `backup/yubeen-crowd-map`이었다.
- 처음에는 자동 승인 검토가 스테이징 179개 경로와 혼잡 관련 파일의 중첩을 이유로 커밋을 거절했다. 저장소 밖 임시 객체 디렉터리에서 두 부모의 3-way merge를 재계산했다. 기존 인덱스와 자동 병합 결과가 다른 유일한 파일은 충돌이 있었던 `routes.py`였다. 해당 차이는 HEAD의 기존 혼잡 후보 선택과 A04/A05 내부 인증을 함께 보존하는 충돌 해결이었다. 신규 혼잡도 작업은 미스테이징으로 남아 있었다.
- 승인된 병합 완료 커밋은 `c02d189ef321e635ca7cfe7543cd0504cb3ffcc6`이며 부모는 `ff6d23d`와 `8a66640`이다. 기존 작업 트리 수정 36개와 읽을 수 있는 미추적 항목 265개를 유지했다. 이번 워커 수정 4개는 미스테이징이다. 추가 커밋과 push는 하지 않았다.

## 선행 코드와 책임 경계

- 오현님의 `2909d28`은 검증 기록 커밋이다. 기록이 가리키는 `e1de7dc`는 로컬에서 확인할 수 없었으며, 실제 팩터리와 실행별 내부 도구 주입은 `31162fe`에서 확인했다. 어댑터는 다영님의 `cafea3b`다. 두 구현 모두 로컬 `main`과 완료한 `8a66640` 병합에 포함된다.
- 서버 의존성은 `4fc5ef1` 내부 인증과 Redis 목적지 임시 저장, `db49efe` 같은 대화 A05 조회 권한, `2c0093b` 실행별 고정 요청 키, `7c1173e` 귀가 처리 상태 연결이다. 인증 도구 구현, 공개 API, Agent 내부 로직, 혼잡도 계산은 이번 워커 수정 범위 밖이다.

## 변경 파일과 활성화 방식

| 파일 | 변경 |
| --- | --- |
| `backend/api/jobs/assistant_worker.py` | DB 큐 작업을 로드한 자식 프로세스에서 팩터리를 선택한다. 기존 진행 콜백, 결과 반환, 오류·타임아웃·재시도 흐름을 사용한다. |
| `docker/compose/compose.yaml` | `agent-worker`에만 `ASSISTANT_SUPERVISOR_ENABLED`를 전달한다. Compose 기본값은 `false`다. |
| `.env.example` | 기본 비활성 값과 DB 워커 적용 범위를 문서화한다. |
| `backend/tests/api/test_assistant_worker.py` | 플래그 미설정·꺼짐·잘못된 값·켜짐에서 팩터리 분기와 작업·진행 이벤트·결과 전달을 확인한다. |

`ASSISTANT_SUPERVISOR_ENABLED=true`일 때 `get_supervisor_runner().run(job, step)`을 사용한다. 공백과 대소문자를 정규화한다. 미설정 또는 그 밖의 값이면 `get_runner().run(job, step)`을 사용한다. Supervisor 팩터리는 인자 없이 `ScopedSupervisorRunner`를 반환한다. 기존 내부 도구는 토큰과 대화 ID가 있는 실행의 A04 POST와 A05 GET에 실행별 인증 헤더를 붙인다. 자격 정보가 빠지면 기존 Festival·RAG 처리와 명시적 귀가 의도에 대한 안내 경로를 사용한다.

## 격리 워커 실행 및 다영님 인계 조건

격리된 Linux/WSL 또는 독립 Compose 프로젝트에 일회용 PostgreSQL·Redis·API를 준비하고 경로 공급자를 mock, LLM·임베딩을 모의로 설정한다. 워커는 `ASSISTANT_PROVIDER=db`에서 `python -m api.jobs.assistant_worker`로 기동한다. API와 워커의 `ASSISTANT_INTERNAL_API_TOKEN`에 동일한 테스트용 값을 전달하고 `ASSISTANT_INTERNAL_API_BASE`가 워커에서 격리 API의 `/api/v1`에 닿도록 설정한다. 기존 Compose에 토큰과 내부 주소 전달이 있다. 비활성·활성 각각의 값으로 워커를 재생성하고 A06 요청을 넣어 큐 소비, 진행 이벤트, 결과를 확인한다.

다영님 후속 시험은 일반 축제·RAG와 긴급 안내 우선 흐름, A04 접수와 동일 실행 재시도의 동일 경로 ID, Redis 목적지 삭제 뒤 A05 복구, 같은 대화의 후속 조회와 다른 대화·토큰 불일치·만료 거부를 이벤트와 화면까지 확인한다. 로그·체크포인트·응답에서 인증값과 목적지 노출을 점검한다.

## 검증 결과

| 검증 | 결과 |
| --- | --- |
| Compose 렌더링 | 미설정 → `false`, 명시 `false` → `false`, 명시 `true` → `true`. 세 경우 모두 워커에만 전달. 실제 `.env` 대신 빈 파일과 구성용 임시 값을 사용했다. |
| 워커 분기 격리 모의 | 실제 소스의 `_child`와 추가한 테스트 함수 본문을 실행했다. 모의 큐·실행기와 로컬 파이프에서 4개 경우 통과. 전체 워커 프로세스 기동과 구분한다. |
| 네트워크 차단 Agent 시험 | Supervisor 경로 순서·handoff·긴급 안내·RAG 일부에서 53개 통과. RAG 시험 1개는 `httpx2` 누락으로 import 실패했고, 같은 의존성이 필요한 1개는 제외했다. 소켓 연결과 dotenv를 막은 자체 격리 실행 결과다. |
| 표준 pytest 집중 검증 | 기본 Python에서 `httpx2` 누락으로 수집 중단. 오프라인 uv도 저장소 요구 패키지를 캐시에서 모두 해결하지 못했다. A04/A05 실요청·인증 실패·실행 재시도·토큰 노출 방지 회귀는 이번 환경에서 미검증이다. |
| 실제 DB·Redis 워커 | Docker 엔진은 확인했다. 로컬 이미지에 PostgreSQL과 앱 이미지가 없고 오프라인 의존성도 충족되지 않아 실기동은 미검증이다. |
| 변경 검사 | 이번 네 파일의 `git diff --check` 통과. 인덱스는 비어 있다. |

오현님 `2909d28` 기록의 집중 시험 61개 통과는 프로세스 내 API와 가짜 Redis 결과다. 이번 검증에서는 외부 공급자와 유료 LLM을 호출하거나 공용 DB에 접근하지 않았다.

## 전달 메시지 초안

**오현님**
`8a66640` 병합을 `c02d189`로 완료했고, 기존 실행별 도구 주입을 A06 DB 워커에서 `ASSISTANT_SUPERVISOR_ENABLED`로 선택하도록 연결했습니다. 기본값은 비활성이며 내부 인증 코드는 그대로입니다. 네 가지 플래그 분기와 Compose 전달은 확인했습니다. 격리 환경에 의존성을 준비한 뒤 A04/A05 인증 회귀를 재실행해야 합니다.

**다영님**
A06 워커의 Supervisor 연결과 Compose 플래그를 적용했습니다. 격리 API·PostgreSQL·Redis에 워커를 연결하고 API와 워커에 같은 내부 테스트 토큰을 주면 후속 시험을 진행할 수 있습니다. 일반 축제·RAG와 긴급 안내, A04 중복 방지, Redis 목적지 삭제 후 A05 복구, 대화 간 조회 차단과 토큰 비노출을 확인해 주세요. 이번에는 플래그 분기와 일부 Agent 모의 시험까지 실행했습니다.


## 2026-12-14 후속 검증 · 실제 Linux 워커 및 표준 회귀

아래 결과가 위 초기 기록의 미기동·미검증 상태를 갱신한다. 기준은 기존 `yubeen`의 `c02d189`와 미커밋 Supervisor 변경 네 파일이다.

### 실행 환경과 의존성

- 처음 사용한 Windows 기본 Python에는 `httpx2`가 없었다. 기존 저장소 루트의 Windows `.venv`에서 `httpx2`, LangGraph, pytest를 확인했다. Windows 기본 코드 페이지로 읽는 경로 시험 fixture 두 개는 `PYTHONUTF8=1`로 해결했다.
- WSL Ubuntu의 기존 Python과 uv 캐시, 다른 프로젝트의 가상환경을 확인했다. 이번 검증은 Windows의 기존 프로젝트 가상환경과 로컬 Linux 컨테이너를 사용했다.
- 로컬 `noldaga-backend:resilient-local`에 Linux Python 3.14, HTTPX2, LangGraph, psycopg, Redis 클라이언트가 있었다. Windows 가상환경의 순수 Python pytest 모듈은 PostgreSQL 표준 시험 컨테이너에 읽기 전용으로 마운트했다. 패키지 다운로드와 Docker 이미지 pull은 없었다.
- 실제 워커 시험은 전용 Docker 내부망에 포트를 공개하지 않고, tmpfs의 PostgreSQL 17·Redis 7과 Uvicorn API 및 별도 워커 프로세스를 사용했다. 현재 worktree 소스와 마이그레이션을 읽기 전용으로 제공했다. DB 표준 시험은 역할 이름이 서버 전역인 점을 반영해 별도 일회용 PostgreSQL 인스턴스에서 실행했다. 공용 DB, 기존 컨테이너·볼륨, 외부 공급자 API와 유료 LLM은 사용하지 않았다.

### 실제 워커 시험

| 항목 | 결과 |
| --- | --- |
| 비활성·활성 실제 기동 | 두 플래그 값에서 `python -m api.jobs.assistant_worker`가 PostgreSQL 큐를 소비하고 A06 상태 API에 성공 결과를 저장했다. |
| Festival·RAG·긴급 안내 | 두 모드에서 일반 축제 질문이 Festival 실행기에 도달했고 RAG 분기에서 모의 답변을 받았다. 즉각 위협을 알리는 복합 요청에서는 실제 긴급 안내가 먼저 반환되고 도구 호출이 없었다. Festival 모델과 RAG 검색·생성 의존성은 모의였다. |
| 활성 A06 → Supervisor → Route → A04 | 별도 API 프로세스가 실제 내부 HTTP 인증을 받아 경로 요청을 PostgreSQL에 저장했다. 경로 공급자는 기존 시험의 오프라인 fixture였다. |
| Redis 삭제 후 A05 | A04 성공 뒤 Redis 임시 목적지 키가 삭제됐으며, 같은 대화의 후속 A06을 실제 워커가 A05로 조회했다. |
| 동일 실행 재전송·실제 재시도 | 첫 활성 실행의 A04를 같은 실행 ID로 재전송했을 때 동일 경로 ID를 받았다. 시험에서 재시도를 예약한 뒤 실제 워커의 두 번째 시도가 A05로 기존 경로를 복구했다. DB 경로 행은 1개였고 두 번째 시도는 A04를 호출하지 않았다. |
| 권한과 만료 | 다른 대화의 경로 연결 요청은 403, 불일치 내부 토큰은 403이었다. 활성 실행에서 격리 DB의 제출 시각을 11분 전으로 옮긴 A05 요청은 401이었고 시험 후 시각을 복원했다. |
| 인증·목적지 비노출 | 모의 내부 토큰·목적지 표식이 A06 결과와 검사한 API·활성 워커 로그에 없었다. 재시도 경로의 DB 실행 컨텍스트에는 목적지가 없었다. 모든 운영 로그 집계기와 Agent 체크포인트 조합의 전수 점검은 하지 않았다. |

### 코드 인계와 커밋 범위

별도 커밋 후보는 `.env.example`, `backend/api/jobs/assistant_worker.py`, `backend/tests/api/test_assistant_worker.py`, `docker/compose/compose.yaml` 네 파일이다. 네 파일의 diff 검사에 통과했고 인덱스는 비어 있다. 기존 귀갓길·혼잡 지도 변경이 있는 다른 경로는 이번 후보에서 제외된다. 후속 작업에서 저장소 소스 수정, 스테이징, 병합, 커밋, push를 하지 않았다.

다영님은 같은 네 파일과 `c02d189`를 기준으로, 격리 API·PostgreSQL·Redis에 동일한 내부 시험 인증값을 제공하고 워커에서 접근할 `/api/v1` 기본 주소를 설정하면 재현할 수 있다. 워커를 한 모드씩 실행하고 Festival/RAG의 외부 의존성과 경로 공급자를 모의로 연결한다. A06 상태 API의 사용 도구와 DB 경로 수, Redis 임시 키 삭제, 내부 A05의 401/403을 함께 확인한다. 사용자 화면과 운영 모델·공급자에 대한 종단 검증은 이번 범위에서 미검증이다.


### 회귀 수치 및 추가 확인

- Windows 프로젝트 가상환경의 표준 챗봇·귀갓길·Supervisor 회귀는 **579 통과, 26 건너뜀**이었다. 이 실행에는 DB URL을 전달하지 않았다.
- 별도 일회용 PostgreSQL에서 표준 DB 집중 시험은 **15 통과, 1 실패**였다. 실패는 `test_approved_rag_appears_in_a06_with_citations`의 인용 URL 불일치다. 응답은 chunk의 공식 출처 URL을 반환했고 시험은 상위 문서의 URL을 기대했다. 집중 시험의 A04/A05 관련 PostgreSQL 항목은 통과했다.
- 비활성 워커에 활성 시험과 같은 유효 축제·목적지 입력을 넣었을 때 A04 도구 호출이 없었고 임시 목적지 키는 정리됐다.
- 기준 `c02d189`의 원래 워커 파일을 읽기 전용으로 겹쳐 같은 RAG 인용 시험을 실행해 동일한 불일치를 재현했다. 현재 Supervisor 변경과 독립적인 실패로 확인했다.
- 검증이 끝난 뒤 이번 작업에서 만든 컨테이너 6개와 내부 네트워크를 정리했다.
