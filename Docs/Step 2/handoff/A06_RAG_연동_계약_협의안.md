# A06 RAG 연동 계약 협의안

## 요청과 권한

기존 POST /api/v1/assistant/query, GET /api/v1/assistant/runs/{run_id}와 작업 조회 권한을 그대로 사용한다. RAG 요청을 위한 새 엔드포인트나 클라이언트 분류 필드는 없다. 출처는 성공한 A06 실행의 기존 evidence 배열에서만 전달한다. 화면은 실행 상태 조회를 사용하며, SSE의 이벤트 구조는 이 변경에 포함하지 않는다.

K01은 A06 질문의 축제 이름과 개최 연도를 공개 축제 목록에서 한 회차로 확인한다. 축제 화면이 전달한 context.festival_id도 회차 조건과 대조한다. 같은 이름의 후보가 여러 개이거나 질문과 회차가 맞지 않으면 축제명과 개최 연도를 다시 확인한다. 해당 ID의 공개 승인 상태와 개최 시작일·연도를 검색 단계에서 다시 대조한다. K02~K04는 축제 선택 없이 검색하고 K05는 서버의 APP_GUIDE_VERSION을 사용한다.

## 응답에 추가되는 근거

| 필드 | 계약 |
|---|---|
| type, provider | 각각 rag_document, rag |
| ref, queried_at | 근거 문서 UUID, 실제 검색 시각 |
| title, publisher | 문서 제목, 확인 가능한 발행 기관 |
| authored_by | team은 놀다가 운영팀 작성, source는 출처 기관 작성 |
| source_url | 자격 증명이 없는 HTTPS 출처 |
| source_checked_on | 확인 가능한 근거 확인일. 알 수 없으면 생략 |

| festival_edition (K01) | 공개 축제 제목과 DB의 시작·종료일. 원문 회차 기간과 DB 기간이 일치할 때 회차 번호도 표시 |
| references | 선택한 청크의 출처 URL 중 승인된 근거 목록에도 있는 링크와 제목·발행 기관·확인일 |

선택한 청크에 출처 목록이 있으면 그 안에서 승인 근거와 일치하는 출처만 사용한다. 기존 소비자를 위해 source_url에는 첫 번째 승인 참고 출처를 넣는다. 개최 기간은 DB에 저장된 해당 회차의 기간을 쓰며, 연말을 넘기는 회차의 종료일에는 다음 연도를 그대로 표시한다.

응답에는 실제 사용한 문서만 싣는다. 처리 중·실패·근거 부족·긴급 고정 안내에 RAG 출처를 추가하지 않는다. 승인된 실제 답변과 기존 날씨·혼잡도 결과를 함께 제공할 수 있다. 경로 도구가 실행된 턴은 기존 귀가 응답과 토큰 처리 경로로 보내고, RAG 본문·출처의 결합은 귀가 계약 확정 후 다룬다. 키·로그인 정보·경로 토큰 등은 evidence에 넣지 않는다.

## 적재 및 노출 조건

팀의 K01~K05 원본은 검수 대기 상태다. 전처리는 [prepare_pending.py](../rag/prepare_pending.py)를 사용한다. 적재 호출은 기존 쓰기 함수에 문서 키, 근거, 효력 기간, 청크 분류·이용허락 상태를 넘긴다.

~~~sh
python3 'Docs/Step 2/rag/prepare_pending.py' > /tmp/noldaga-rag-pending.json
PYTHONPATH=backend python -m agents.rag.ingest_chat_pack /tmp/noldaga-rag-pending.json /path/to/local-review.json --embedding-version <임베딩-버전>
~~~

두 번째 명령은 로컬 서비스 DB 연결과 임베딩 키가 구성된 환경에서 실행한다. review JSON은 문서 키별 객체이며 검수된 title, source_url, publisher, license_status, valid_from, valid_to, basis_sources 등을 받는다. 각 basis_sources 항목에는 title, publisher, url, checked_at, recheck_at을 둔다. K01에는 festival_id, edition_start_date도 필요하고 K05에는 app_version과 배포 효력 시작 시각이 필요하다. 원본에 없는 값을 임의로 채우지 않는다.

적재는 문서를 pending으로 등록한다. 운영 검색은 승인 시각, 검수 기한, 효력 기간, 이용허락, 작성 주체, 임베딩 판을 모두 확인한다. 별도 회차 테이블을 추가하지 않고 현재 스키마에서 축제 ID와 개최 시작일·연도를 묶어 사용한다. 기존 관리자 API A85에서 검수 후 승인한다.

## 워커와 실패 처리

로컬에서 기존 A06 PostgreSQL 워커에 ASSISTANT_RAG_ENABLED=true, ASSISTANT_RAG_EMBEDDING_VERSION, OPENAI_API_KEY를 설정한다. K05에는 APP_GUIDE_VERSION을 사용한다. 코사인 거리 0.35를 기본 강한 일치 기준으로 사용한다. 강한 후보가 없거나 순위 차이가 작으면 최대 거리 0.75 안의 승인 근거 최대 다섯 개를 모델이 비교한다. 질문에 답하는 근거를 고르지 못하면 확인 불가로 응답한다. 직접 실행은 기존 python -m api.jobs.assistant_worker 명령을 사용한다.

Docker 워커는 환경변수를 선별 전달한다. 이 변경 범위의 Compose에는 환경변수를 추가하지 않았으므로, 로컬 전용 스택에서 에이전트 이미지를 다시 빌드하고 임시 워커 실행에 필요한 설정을 전달한다. 팀 배포에서 활성화할 때는 인프라 담당과 환경변수 주입을 맞춘다.

즉각적인 신체 위협·화재·응급 상황을 감지하면 검색보다 고정 안내를 먼저 실행한다. RAG 검색 실패는 used_tools의 search_knowledge와 RAG_NOT_CONFIGURED, RAG_EMBEDDING_UNAVAILABLE, RAG_SEARCH_UNAVAILABLE 코드로 구분한다. 관련도 확인 요청이 실패하면 RAG_RELEVANCE_UNAVAILABLE을 기록한다. 검색 결과가 없으면 출처 없는 확인 불가 안내를 제공한다. 답변은 승인 문서의 사용자용 문장을 발췌한다. 순위 재확인이 필요한 경우 개인정보를 마스킹한 질문과 승인 후보 발췌문을 OpenAI에 전달하며, 모델이 반환한 후보 번호만 사용한다.

## 오현님과 확정할 항목

1. 선택 축제의 회차 식별을 현재의 festival_id와 개최 시작일 조합으로 운영할지, 나중에 명시적인 회차 자원을 도입할지.
2. A85 승인과 별개인 이용허락 검증 값을 어느 검수 단계에서 누가 기록할지, A06 evidence와 used_tools 추가 필드를 API 설계서에 반영할지.
3. 귀가 목적지의 A06 입력 필드, A04 요청과 A06 실행을 서버에서 연결하는 방식, 다음 대화의 A05 조회 토큰 처리. RAG 응답에 경로 권한이나 토큰을 추가하지 않는 현재 방향을 유지한다.
