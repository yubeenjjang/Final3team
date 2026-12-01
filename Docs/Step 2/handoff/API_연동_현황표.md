# API 연동 현황표 — 프론트·에이전트용 (권오현, 2026-11-24)

> 신유빈 님 11/23 요청 ④(요청·응답 예시, 필수 입력값, 상태·오류 코드, 실제·모의 구분, API별 진행 상황과 연동 가능일)와 강사 11/20 API 피드백 1·2(시연에서 모의 구간과 실제 구간 구분, 동기 전용 결과 구분)에 답하는 문서입니다.
> **원칙:** 모의 → 실제로 바뀌어도 주소·요청과 기존 응답 키를 유지합니다. 실제 응답은 `is_mock:false`이며 A10은 실제 구역 목록 등 선택 필드를 추가합니다. 화면은 지금 모의 서버로 붙이고, 실제 전환일에 주소(`NEXT_PUBLIC_API_BASE`)만 바꾸면 됩니다.
> 자세한 요청·응답 예시: [`backend/api/MOCK_API.md`](../../../backend/api/MOCK_API.md)(curl 예시·시나리오) · 화면별 흐름: [프론트_모의API_연결.md](프론트_모의API_연결.md) · 계약 원문: [API 설계문서 v0.8](../API_설계문서.md)

> 최종 갱신: 2026-12-01 (`main 3ec1059`의 통합 구현 및 `ohyun 8fbdd41`의 5유형 보완 기준)

## 1. API별 상태 (12/8 중간 시연 흐름 = ★)
| API | 주소 | 지금 | 실제 연결 예정 | 실제 데이터 | 근거(WBS) | 비회원 |
|---|---|---|---|---|---|---|
| ★ A02 축제 목록·검색 | `GET /festivals` | **실제 ✅ 11/24 학원 노트북** (`FESTIVAL_DATA=db`, 기본은 모의) | — | 11/24 TourAPI 전국 축제(EV01) 공개 521건. [11/23 실제 응답 발췌][festival-db-evidence] | — | ✅ |
| ★ A03 축제 상세 | `GET /festivals/{id}` | **실제 ✅ 11/23 학원 노트북** (`FESTIVAL_DATA=db`) | — | TourAPI 상세. 검색과 같은 ID의 [실제 응답 발췌][festival-db-evidence] | — | ✅ |
| A42 지금 핫한 축제 | `GET /festivals/trending` | 계약 확정 · 구현 전 | API 신유빈(W125) · 화면 정예진(W127) | 네이버 데이터랩 검색 증가율·대한민국 구석구석 인기순 점수 60:40 합산 | W125 12/03–04 · W127 12/09–11 | ✅ |
| A81 요즘 올라온 글 | `GET /festivals/{festival_id}/posts` | 계약 확정 · 구현 전 | API 신유빈(W125) · 화면 정예진(W127) | 네이버 블로그·뉴스·카페 검색 결과 | W125 12/03–04 · W127 12/09–11 | ✅ |
| A38 맞춤 추천(5유형) | *(API 미구현)* | DB 030(`festival_source_texts`·`festival_tags`)·원문 수집·5유형(v1.1) 분류 모듈 구현 ✅ 11/30 (**API 미노출**, 판정은 `status='candidate'` 저장) | API 신유빈(결정 13) | TourAPI·서울 문화행사 원문 + LLM 5유형 분류(v1.1) · 수집 CLI `--refetch-missing-texts` · 서울 제목 연도·`제N회` 제거 | 030 마이그레이션 · `backend/Doc/five_types/RESULT_1130.md` | ✅ *(예정)* |
| ★ A04·A05 귀가 경로 | `POST /routes/return` → `GET /routes/return/{id}` | 기본 모의 · 실제 모드 막차 및 `ROUTE_STORE=db` 연결 구현(11/24 P18 로컬 DB 통과) · **`accessible` 이동 편한 판정·정렬 ✅ 11/30** (모의·실제 공통, 후보 5칸·`notices`·모의 2후보, [1-4절](#1-4-a04a05a25-이동-편한-경로accessible-응답-칸)) · **`less_crowded` 비교·대체 정렬 구현**([1-5절](#1-5-혼잡-적은-귀가와-혼잡-지도)) | 혼잡 비교 실연동 확인 대기 | TMAP 1차 · 카카오 2차 · 서울교통공사 1~8호선 승강기 가동현황(공공누리) | W36 · 강사 DB 4 | 접수는 비회원 가능. DB 상태 조회 토큰은 접수 후 10분 유효 |
| A25 가는 길 | `POST /routes/visit` → `GET /routes/visit/{id}` | 기본 모의 · 실제 모드 막차 및 DB 저장 구현(P18 완료) · **`accessible` 이동 편한 판정·정렬 ✅ 11/30** (A04·A05와 공통, [1-4절](#1-4-a04a05a25-이동-편한-경로accessible-응답-칸)) | 11/27 (A04와 같은 코드) | 같음 | W36 | A04·A05와 같음 |
| A10 주변 지역 혼잡(서울만) | `GET /festivals/{id}/crowd` | 기본 모의 · 11/23 학원망 공급원 조회 확인 · **11/27 121구역 경계 자동 승인 구현 ✅**(`c933d3a`·`cb3da74`, 안쪽 25m 초과 자동 승인·±25m 검토·범위 밖 미지원, 사람 확인 제외). 12/8 대표 축제 서울한국춤페스티벌(남산공원 POI091)·대체 서울빛초롱축제(결정 16) | 승인 매핑 배포와 HTTP 전송 확인 후 | 서울시 실시간 인구 관측값 · 수동 승인 구역(지역 코드+좌표 100m 이내 일치, 1km 이내 최대 3곳) 또는 공식 121구역 경계 안쪽 25m 초과 자동 승인(최대 3곳, 사람 확인·승인 취소 축제 제외) | W89 · 결정 17 | ✅ |
| 혼잡 지도(A10 보조) | `GET /festivals/{id}/crowd-map` | `main` 구현 · [1-5절](#1-5-혼잡-적은-귀가와-혼잡-지도) | 발표 화면 연결 확인 후 | 서울시 공식 구역 인구 등급과 지하철역 위치 | W89 | ✅ |
| A09 날씨 | `GET /festivals/{id}/weather` | 기본 모의 · 실제 모드 구현 및 fixture 검증 | 키로 실황·예보 확인 후 | 기상청 초단기실황·단기예보 | W34 | ✅ |
| A07 공지·통제 | `GET /festivals/{id}/notices` | 기본 모의 · 승인 공지 조회 구현 및 SQL 시험 | 승인 자료 적재 후 | `official_notices` 승인 공지 | 유빈 11/23 일정 | ✅ |
| A26 대중교통 실시간 도착 | `GET /festivals/{id}/transit` | 기본 모의 · 실제 모드 구현 및 fixture 검증 | 시설 적재·키 확인 후 | 서울 지하철·서울시 버스·서울 밖 TAGO | 6-2 A26 | ✅ |
| A29 방문 집중 예측 | `GET /festivals/{id}/visit-forecast` | 기본 모의 · 실제 모드 구현 및 fixture 검증 | 관광지 매핑·키 확인 후 | 관광공사 관광지 집중률·지역 수요 | 6-2 A29 | ✅ |
| A08 주변 시설 | `GET /festivals/{id}/facilities` | **구현 ✅ 11/26** (API W90 유빈 4504dd7 · 정적 시설 적재 366f52e, `FACILITIES_PROVIDER=real`) · 학원 노트북 실데이터 | — | 서울 열린데이터광장 6종(버스 정류장·지하철역·따릉이·공중화장실·좌표 있는 공영주차장·병원/응급실) + 맛집·관광은 카카오 로컬 요청 때만(저장 안 함). **11/26 f9d8fa3:** 반경 안에 DB 시설이 없는 분류 중 지하철역·주차장·병원은 카카오 분류 검색(SW8·PK6·HP8)으로 보충(서울 밖 축제용, 저장 안 함, 실패 시 `unverified`). 버스 정류장·화장실·응급실·택시 승강장은 서울 밖에서 `unverified`(전국 표준데이터 활용 신청 필요), 주차는 위치만 | W90 · `backend/Doc/w90/VERIFY.md` | ✅ |
| A27 실시간 주차 빈자리 | — | **채택 안 함(11/24)** | — | — | 11/24 팀 결정 | — |
| A32~A35 가입·로그인 | `/auth/*` | 모의(메모리) | 11/26 목표, **시연 흐름 뒤로 밀릴 수 있음** | DB `users` | W18 | — |
| A11~A13 관심 축제 | `/me/favorites` | 모의 | 12/02 | DB `favorites` | W41 | ❌ 로그인 |
| A82 비밀번호 변경 | `POST /me/password` | **구현 ✅ 11/25** (모의·`AUTH_PROVIDER=db` 둘 다) | — | DB `users.password_hash`, 성공 시 모든 기기 Refresh 폐기 | FR-COM22 | ❌ 로그인 |
| 동행 전체 피드(A 번호 부여 대기) | `GET /companion-posts` | **구현 ✅ 11/27** (모의·`AUTH_PROVIDER=db` 둘 다, 정예진 패치 반영 `cf3cb35`) | — | 공개·승인 축제(`EV01`)의 숨김 아닌 동행 글 전체를 **최신 작성순** 반환(`festival_id`·`q`·`status`·`page`·`page_size`≤100, 항목에 `festival_id`·`festival_name`·`festival_thumbnail_url`·`festival_venue_name`·`festival_region_code` 포함) | 설계서 12/04 반영 대기 | ✅ |
| A59 동행 글 상세 | `GET /companion-posts/{post_id}` | **구현 ✅ 11/27 `room_id` 추가** (모의·`AUTH_PROVIDER=db` 둘 다, `270da35`) | — | 공개 상세 + 로그인 본인 `my_application_status`. **`room_id`는 작성자·입장 승인 참여자에게만 반환, 그 외(비회원·대기·거절·취소 등)는 `null`** | `backend/Doc/companions/SPEC.md` | ✅ |
| A83~A85 RAG 공식 문서 검토(운영자) | `GET /admin/rag-documents` · `GET /admin/rag-documents/{document_id}` · `POST /admin/rag-documents/{document_id}/review` | **구현 ✅ 11/26** (모의 메모리·`AUTH_PROVIDER=db` 둘 다, 마이그레이션 029) | — (설계서 반영은 기준 시점에 묶어서) | DB `rag_documents`·`rag_chunks`·`rag_document_events` | W27 · [1-3절](#1-3-a83a85-rag-공식-문서-검토-w27) | ❌ operator·admin |
| A06 AI 질문 | `POST /assistant/query` → `GET /assistant/runs/{id}` | 모의(키워드로 흉내) | 12월(에이전트 연결) | LangGraph | W24·W45 | ✅ |

- 날짜는 **목표일**입니다. 늦어지면 이 표를 먼저 고치고 디스코드에 알립니다(실제 전환 = 이 표의 '지금' 칸이 '실제'로 바뀜).
- 실제 전환 뒤에도 **모의 서버는 남겨** 둡니다(시험·시연 예비용, `APP_ENV≠prod`).

- **11/23 추가:** A02 `status`에 여러 값(`status=ongoing,upcoming`) — 화면에서 끝난 축제를 빼고 부를 때. 기존 한 값 사용법은 그대로.
- **11/23:** DB 모드에서도 귀가·공지·날씨·혼잡·관심·AI 질문이 **실제 축제 ID**를 받습니다.
- **11/24 W89:** 서울빛초롱축제(`fst_01M835B57450M888RBNEFVRWWA`)를 혼잡 시연 대상으로 확정했습니다. 승인 구역은 광화문·덕수궁 POI009, 시의회 앞 POI130, 명동 관광특구 POI003입니다. 숭례문 파수의식은 TourAPI EV03 행사로 범위에서 제외합니다. 화면 문구는 ‘주변 지역 혼잡’이며 대체 평균은 표시에서 제외합니다. 첫 시연에서 혼잡을 보여 줄 때는 모의 값을 사용합니다. [실연동 확인 절차](../../../backend/Doc/seoul-crowd/SPEC.md)
- **11/27 A10 자동 승인(`c933d3a`·`cb3da74`):** 수동 승인 매핑(일치 조건: `region_code` 일치 + 좌표 100m 이내)이 없으면 서울시 공식 121구역 경계로 자동 판정합니다. 경계 안쪽 **25m 초과**는 자동 승인(최대 3구역, 깊이순), **경계 ±25m**는 검토 대상(`status: "unsupported"`, `unsupported_reason: "no_approved_mapping"`), **범위 밖**은 미지원(`unsupported_reason: "no_nearby_areas"`)입니다. 매핑 사유가 `multiple_sites_or_route`·`venue_to_confirm`·`missing_venue_name`이거나 사람이 승인을 취소한 축제는 자동 승인에서 제외하고 `no_approved_mapping`을 유지합니다(스키마 허용 `unsupported_reason` 4값: `outside_seoul`·`missing_coordinates`·`no_approved_mapping`·`no_nearby_areas`).
- **11/30 맞춤 추천 5유형(`a081a1f`~`1af2bbf`):** 마이그레이션 030(`festival_source_texts` 새 테이블, `festival_tags` 5유형·`decision`·`pending_reason`·`score`·`coverage`·`answers` 확장), 원문 저장, 수집 CLI `--refetch-missing-texts`, 서울 문화행사 제목 연결 시 연도·`제N회` 제거(`match_title_key`), 5유형 분류 모듈(v1.1)을 구현했습니다. **아직 A38 API로는 노출되지 않았고**, 분류 판정은 `festival_tags`에 `status = 'candidate'`로 저장됩니다.

### 1-1. 실제 연결 확인 범위와 첫 시연

| 구간 | 기록에서 확인한 범위 | 첫 시연에서 쓰는 값 |
|---|---|---|
| A02 검색 → A03 상세 | 2026-11-23 15:40 KST, 학원 노트북 API의 실제 TourAPI 적재 DB. 서울 진행·예정 22건 중 DDP 건축투어를 선택했고, 같은 ID의 상세가 HTTP 200·`is_mock:false`로 응답했습니다. [실제 응답 발췌][festival-db-evidence]에는 공개 행사 필드만 들어 있습니다. 전체 응답 원본 캡처는 필요합니다. | 실제 DB |
| A04 귀가 → A05 상태 조회 | 같은 실행에서 실제 A04가 TMAP `ready`로 동기 완료했습니다. 처리 중·실패 등 A05 응답은 모의 시나리오에서 확인했습니다. [11/23 실행 기록](../evidence/first_flow_2026-11-23/result.json) | 정상 귀가는 실제 TMAP. 처리 중·실패 시연은 아래 설정으로 모의 A04에 접수하고 모의 A05를 조회 |
| A02 → A03 → A04 → A05 DB 통합(P18) | 11/24 집 PC 일회용 DB에서 같은 시험 축제와 모의 공급원 응답으로 접수·처리·저장·조회·만료를 확인했습니다. 화면·워커 연결은 예정입니다. [귀가 경로 구현 계획](../../../backend/Doc/route-providers/IMP-PLAN.md#step4-db-저장) | 화면 연결 검증은 12/8 첫 시연에서 확인 |
| A10 혼잡 | 2026-11-23, 학원 노트북의 `ohyun` W89 백엔드(`380d178`에서 기능 도입, 17:20 공유 기준 `3a5d8c6`)를 학원망 맥북 Safari에서 직접 조회했습니다. (11/23 기록, 숭례문 파수의식은 11/24 축제 범위 밖으로 제외) 응답은 숭례문 `status:"ok"`, `source:"seoul_citydata"`, `is_mock:false`, 관측 시각 16:40 KST를 확인했습니다. 서버에서 실행 중이던 정확한 커밋은 응답에 남아 있지 않습니다. `origin/dayoung` 설계서 A-8·A-10(`4cb1932`, `85b3828`)은 직접 API 조회와 Agent의 저장 필드 재생을 기록합니다. Agent가 학원 서버를 직접 부르는 전체 시험은 확인이 필요합니다. | 혼잡을 보여 주는 경우 **서울빛초롱축제의 모의 값**(`is_mock:true`). `eec0ed3` 이후 승인된 서울빛초롱축제 매핑 3건의 서버 적용과 HTTP 전송은 검증 필요 |
| A07 공지·A09 날씨·A26 대중교통·A29 방문 예측 | 실제 모드를 구현했고 승인 공지 SQL과 공급원 fixture로 확인했습니다. [실호출 절차](../../../backend/Doc/festival-info/IMP-PLAN.md) | 실제 키·자료 확인 전에는 **모의 값** 표시 |
| A06 AI 질문 | 현행 연결은 모의입니다. | 화면에 포함하면 **모의 값** 표시 |

[festival-db-evidence]: ../evidence/first_flow_2026-11-23/festival_db_responses.json

- **A66 채팅방 목록** — `GET /me/chat-rooms`의 항목에 `peer_display_name`(1:1 상대 표시 이름), `festival_name`(동행방 공개 축제 이름), `meet_at`(동행 만남 시각, ISO 8601)을 추가했습니다. 해당하지 않거나 공개 권한이 없는 값은 `null`입니다.

### 1-2. A42·A81 화면 연동

- A42는 서버가 계산한 `score` 순서로 표시합니다. `sources`는 해당 점수에 반영된 출처이며, `signal: no_signal`은 네이버 점수가 없는 상태로 구석구석 점수는 표시할 수 있습니다. 응답 또는 항목이 `partial_sources: true`이면 해당 위치에 '일부 출처만 반영'을 표시합니다. `status: stale`이면 마지막 성공 목록과 기준 시각(`crawled_at`)을 표시합니다. 시작 전 축제에는 '곧 시작'을 표시할 수 있습니다.
- A81은 축제 상세에 최신 글을 기본 5건까지 보여 줍니다. 글마다 출처를 표시합니다. 블로그·뉴스는 축제 시작 30일 전 이후의 글을 선별하고, 카페는 제목 정확 일치 조건만 적용합니다. 카페 글의 `published_date`는 `null`이며 원문 링크로 제공합니다. `status: ok`의 빈 목록은 표시할 글이 없는 경우입니다. `status: unavailable`의 빈 목록은 조회 실패이며 `retryable: true`일 때 다시 시도할 수 있습니다. [API 설계문서 7-15](../API_설계문서.md)

### 1-3. A83~A85 RAG 공식 문서 검토 (W27)

다영님 [W27 승인·검색 계약 초안](RAG_공식문서_승인_검색_계약.md)(`dayoung` d2a2a74, main 병합 전) 2·3절에 맞춘 운영자 API입니다. 공개 챗봇·수집기는 승인 상태를 바꾸지 않고, 이 API(운영자 인증) 뒤 `noldaga_service`만 씁니다. `noldaga_app`에는 문서·이력 권한이 없습니다. 권한은 토큰이 아니라 DB `profiles.role`(operator·admin)로 판정합니다.

| API | 요청 | 응답(200) |
|---|---|---|
| A83 목록 | 쿼리 `approval_status`(pending·approved·rejected) · `festival_id` · `page`(1~) · `page_size`(1~100, 기본 20). 최신 등록순 | `{items:[{document_id, festival_id, title, category, authored_by, source_url, publisher, published_at, effective_from, effective_to, collected_at, approval_status, approved_by, approved_at, checksum, chunk_count, created_at}], page, page_size, total}` |
| A84 상세 | 경로 `document_id`(UUID) | A83 항목 + `chunks:[{chunk_index, preview(앞 200자), embedding_model, embedding_version}]`(최대 50, **임베딩 벡터는 보내지 않음**) + `events:[{action(approve·reject·supersede), actor, reason, created_at}]` |
| A85 승인·반려 | 본문 `{decision: "approve"\|"reject", checksum: 검토한 문서 checksum, reason?: 300자 이하(반려는 필수)}` | `{document_id, approval_status, approved_by, approved_at, effective_from, effective_to, superseded_document_ids:[...]}` |

- **승인 기록**: 한 트랜잭션에서 문서 행을 잠그고 `approval_status='approved'`, `approved_by`=로그인한 운영자, `approved_at`=DB 서버 시각을 기록합니다. 승인·반려·대체는 `rag_document_events`(추가만 가능)에 남습니다.
- **개정본 대체**: 같은 `festival_id`·같은 `source_url`의 기존 승인본 중 아직 효력이 남은 문서의 `effective_to`를 새 문서 `effective_from`(없으면 승인 시각)으로 닫습니다. 그래서 두 승인본이 같은 시각에 검색되지 않습니다(`search.py` 조건 `effective_to > as_of`). 대체된 문서 ID는 응답 `superseded_document_ids`와 이력 `supersede`에 남습니다.
- **오류 코드**: 401 로그인 없음 · 403 `FORBIDDEN`(operator·admin 아님, 상태 불변) · 404 `RAG_DOCUMENT_NOT_FOUND` · 409 `RAG_DOCUMENT_ALREADY_REVIEWED`(pending 아님) · 409 `RAG_DOCUMENT_CHANGED`(checksum 불일치 = 검토 중 내용 바뀜) · 409 `RAG_DOCUMENT_EMPTY`(본문 조각 0개는 승인 불가) · 409 `RAG_FESTIVAL_NOT_PUBLIC`(공개되지 않은 축제 문서) · 422 입력 오류(반려 사유 없음 등) · 503 `RAG_DOCUMENT_STORE_UNAVAILABLE`(재시도 가능).
- **모의 모드**(`AUTH_PROVIDER=mock`): 메모리 저장소, 운영자 토큰은 공지와 같은 `MOCK_ADMIN_REVIEW_TOKEN`, 응답 헤더 `X-Mock: true`.
- 시험: `backend/tests/api/test_rag_documents.py`(모의 5개) · `test_rag_documents_postgres.py`(실제 DB: 승인 전 비노출→승인 후 노출, 반려, 동시 승인 200/409, checksum 409, 권한 없음 불변, 개정본 효력 닫힘) · SQL `Docs/Step 2/db/tests_029_rag-review.sql`(T029a~d).

### 1-4. A04·A05·A25 이동 편한 경로(`accessible`) 응답 칸

커밋 `6e4af2f`·`6397ed3` 기준으로, 모든 완료 경로 후보(`route_candidates[]`)에는 `route_preference` 값과 무관하게 서울교통공사 1~8호선 승강기 가동현황(공공누리) 기반 이동 편의 판정 칸 5개가 붙습니다(DB에 예전 형식으로 저장된 결과도 재조회 시 다시 계산합니다).

| 칸 이름 | 값 | 뜻 | 모의/실제 공통 |
|---|---|---|---|
| `accessible_status` | `"verified"` \| `"partially_verified"` \| `"unverified"` \| `"blocked"` | 대상 지하철역(승차·환승·하차) 지상 엘리베이터 판정 상태. 전부 사용가능이면 `verified`, 일부 확인 또는 지하철 구간 없음(버스·도보만 등)이면 `partially_verified`, 1~8호선 외 노선·자료 미수록 등 미확인이면 `unverified`, 1곳 이상 미설치(`none`) 또는 점검 중(`maintenance`)이면 `blocked` | 공통 |
| `elevator_status` | `list[{station, line, role, status, exits, maintenance_exits}]` | 역별 지상 엘리베이터 현황. `role`은 `"board"`\|`"transfer"`\|`"alight"`, `status`는 `"available"`\|`"maintenance"`\|`"none"`\|`"unknown"`, `exits`는 사용가능 출입구 목록, `maintenance_exits`는 점검 중 출입구 목록. 지하철 구간이 없으면 `[]` | 공통 |
| `unverified_segments` | `list[{type, reason}]` | 확인되지 않은 항목 목록. `type`은 `"walk_slope_stairs"`(도보 계단·경사, 항상 포함) · `"no_subway_segment"`(지하철 구간 없음) · `"subway_station"`(서울교통공사 1~8호선 외 노선·자료 미수록·승하차역 누락) | 공통 |
| `accessibility_score` | `int` (`0`~`100`) | 이동 편의 점수(높을수록 편함). 상태 기본 점수(`verified` 85 · `partially_verified` 70 · `unverified` 58 · `blocked` 25) + 직통 확인(`verified`·환승 0) 보너스 10 - 환승·도보거리·도보구간 감점(`blocked` 상한 35) | 공통 |
| `accessibility_reason` | `str` | 한국어 한 문장 요약("휠체어 가능" 같은 단정 표현 없이 관측된 정보 범위 안내, `verified` 하차역 사용가능 출구 포함 가능) | 공통 |

- **`route_preference="accessible"` 정렬 규칙(`6397ed3`)**: `blocked` 후보는 빼지 않고 항상 맨 뒤로 보냅니다. 정렬 순서는 **상태 우선(`verified` → `partially_verified` → `unverified` → `blocked`) → 같은 상태 안에서 `accessibility_score` 내림차순 → 동점이면 `transfers` → `walk_m` → `duration_min` 오름차순**입니다. 다른 선호의 정렬은 고유 기준을 따릅니다. 실제 귀가 `less_crowded`의 비교·대체 규칙은 [1-5절](#1-5-혼잡-적은-귀가와-혼잡-지도)을 봅니다.
- **최상위 `notices`**: `route_preference="accessible"`일 때 출처 문구(`"지하철 승강기 정보 출처: 서울교통공사 승강기 가동현황(공공누리)"`)가 항상 붙고, 후보 중 `blocked`가 1개 이상 있으면 `"지상 엘리베이터가 없거나 점검 중인 역이 포함된 경로는 뒤로 정렬했어요."`가 함께 붙습니다.
- **모의 응답 후보 수(1개 → 2개)**: `sync_ready`·`async_ready`·`sync_secondary`에서 화면 시험용으로 2개 후보(`c1` `verified`, `c2` `blocked`)를 반환합니다(버스 시연 `sync_bus_ready`·`async_bus_ready`는 1개 유지).
- **실시간 갱신 설정**: 기본은 저장 파일(`backend/api/data/seoul_metro_elevators.json`, 1~8호선 274개 역·호선)을 쓰며 **`METRO_ELEVATOR_LIVE`는 기본 꺼짐(`false`)**입니다. `METRO_ELEVATOR_LIVE=true`와 `SEOUL_OPEN_API_KEY`를 함께 켜면 서울 열린데이터 `SeoulMetroFaciInfo` API를 백그라운드 데몬 스레드로 비동기 갱신(응답 차단 없음, 1시간 캐시, 실패 시 10분 재시도 대기, 갱신 전·실패 시 기존 캐시 또는 저장 파일 유지)합니다.
- **모의 응답 발췌**(`MOCK_API.md`의 `c1`·`c2` 설명 기준, `sync_ready`·`route_preference="accessible"` 시 `mock_routes.py`·`metro_accessibility.py` 실제 출력 일부, 환승역 등 일부 역 항목 생략):

```json
{
  "notices": [
    "공식 교통통제 반영 여부를 확인하지 못했어요.",
    "지하철 승강기 정보 출처: 서울교통공사 승강기 가동현황(공공누리)",
    "지상 엘리베이터가 없거나 점검 중인 역이 포함된 경로는 뒤로 정렬했어요."
  ],
  "route_candidates": [
    {
      "candidate_id": "c1",
      "accessible_status": "verified",
      "accessibility_score": 64,
      "accessibility_reason": "이동 편의 정보가 확인된 경로예요 · 환승 1번 · 도보 650m · 충무로역 7번 출입구",
      "elevator_status": [
        {"station": "시청", "line": "1호선", "role": "board", "status": "available", "exits": ["1,2번 출입구 사이"], "maintenance_exits": []},
        {"station": "충무로", "line": "4호선", "role": "alight", "status": "available", "exits": ["7번 출입구"], "maintenance_exits": []}
      ],
      "unverified_segments": [
        {"type": "walk_slope_stairs", "reason": "도보 구간의 계단·경사 정보는 확인되지 않았어요."}
      ]
    },
    {
      "candidate_id": "c2",
      "accessible_status": "blocked",
      "accessibility_score": 7,
      "accessibility_reason": "망원역 엘리베이터 점검 중이에요",
      "elevator_status": [
        {"station": "망원", "line": "6호선", "role": "alight", "status": "maintenance", "exits": [], "maintenance_exits": ["합정 방면5-2"]}
      ],
      "unverified_segments": [
        {"type": "walk_slope_stairs", "reason": "도보 구간의 계단·경사 정보는 확인되지 않았어요."}
      ]
    }
  ]
}
```

### 1-5. 혼잡 적은 귀가와 혼잡 지도

- **A04·A05 `less_crowded`** — 실제 모드의 `ready` 응답에 `crowd_comparison_status`가 붙습니다. `compared`는 기준을 충족한 후보끼리 확인된 혼잡 근거를 비교했다는 뜻이며 `score_version`은 `crowd-v1`입니다. `insufficient`는 빠른 경로 순서를 유지하고 `score_version:null` 및 안내를 보냅니다. 후보의 선택 필드 `crowd_evidence`에는 상태·점수·관측 비율·분 단위 관측량·출처와 시각·가중치가 들어갑니다. `metro_access`는 역 주변 참고 정보로 표시합니다. 공급원 실연동과 화면 표시는 확인 대기입니다.
- **A10 요약과 지도** — `/crowd`의 `areas[]`, `nearby_areas[]`, `nearby_areas[].data`에서 `center`·`boundary`를 읽습니다. 별도 `/crowd-map`은 `layers.population.features[]`의 GeoJSON 구역과 관측 시각·등급, `layers.metro_access.features[]`의 역 위치를 제공합니다. 도로 레이어는 서울에서 `unavailable`입니다. 인구 레이어는 모의 공급원에서 `unavailable`이고, 이 지도 응답은 `is_mock:false`이며 `X-Mock` 헤더가 없습니다. 관측 구역의 경계를 등급별로 표시합니다. 역 위치는 해당 시설 위치를 안내합니다.
- **시험 근거** — 유빈님 `d6d6fdc`는 `3533196`의 귀가·혼잡 시험 260개 통과를 기록했습니다. 12/1에는 통합 `main 3ec1059`에 5유형 패치를 적용한 사본의 Linux 일회용 DB에서 같은 시험 260개가 통과했습니다. [실행 및 확인 범위](../API_구현_검증기록.md#17-7-통합-귀가혼잡과-5유형-저장-검증)
- **5유형 분류(12/1 보완)** — 반려견 동반 허용을 확인한 공식 출처만 후속 반려견 답변의 근거로 사용합니다. DB 030에서 요구하는 대표 근거가 없으면 해당 판정을 보류합니다. 결과는 `festival_tags.status='candidate'`로 저장하는 내부 분류이며 A38 응답에는 아직 노출되지 않습니다.

## 2. 귀가 조회 상태값 — 화면이 구분해야 할 것

동기 200은 받은 경로를 바로 표시합니다. 202는 `status_url`과 `route_access_token`으로 상태를 조회합니다.

- **A04·A05·A25 시연** — `ROUTE_PROVIDER=real`인 비운영 환경에서 `ROUTE_DEMO_SCENARIOS=true`를 설정하고 접수·상태 조회·후보 선택 요청마다 `X-Mock-Scenario` 헤더를 보냅니다. 조회에는 접수에서 받은 토큰도 보냅니다. 모의 응답은 `is_mock:true`, HTTP 오류를 포함한 모든 모의 응답은 `X-Mock: true`로 표시합니다. 설정 기본값은 `false`이며 `APP_ENV=prod`에서는 실제 모드가 유지됩니다.
- **실제 후보 표시 순서** — `fastest`는 총 소요 시간(분) → 환승 횟수 → 도보 거리, `fewest_transfers`는 환승 횟수 → 시간 → 도보 거리, `min_walk`는 도보 거리 → 시간 → 환승 횟수 오름차순입니다. `accessible`은 [1-4절](#1-4-a04a05a25-이동-편한-경로accessible-응답-칸) 규칙(`blocked` 맨 뒤, 상태 우선 → `accessibility_score` 내림차순 → `transfers` → `walk_m` → `duration_min` 오름차순)을 사용합니다. `less_crowded`는 혼잡 점수 연동 전까지 `fastest` 순서를 사용합니다(신유빈 담당, 6절 결정 15번). 미확인 값은 같은 비교 단계에서 뒤에 둡니다. 접수와 메모리·DB 재조회에 같은 규칙을 적용하며 후보 ID로 이전처럼 선택합니다.

| `route_status` | 뜻 | 화면 | `completed_valid_route` |
|---|---|---|---|
| `queued` · `processing` | 접수됨·찾는 중 | 로딩, `retry_after_s`(2초)마다 다시 조회 | false |
| `ready` | 경로 있음 | 카카오 지도에 경로를 그리고 **출처(`provider`)·조회 시각(`queried_at`)** 표시(4절) | **true** (이때만 '성공') |
| `unavailable` | 공급원이 답을 못 줌 | `error.message` + `notices`(공식 안내) | false |
| `timed_out` | 시간 초과 | 같음 + 다시 시도 버튼(`retryable`) | false |
| `rejected` | 요청이 많아 거절(접수 단계 503) | "잠시 뒤 다시" | false |

## 3. 귀가 오류 코드 (`error.code`)
| 코드 | 언제 | `retryable` | 화면 문구 예 | 모의로 만들기(`X-Mock-Scenario`) |
|---|---|---|---|---|
| `ROUTE_UPSTREAM_ERROR` | 공급원 오류 | true | 경로 정보를 가져오지 못했어요 | `async_unavailable` |
| `ROUTE_TIMEOUT` | 처리 제한 시간 초과 | true | 경로를 찾는 시간이 초과됐어요 | `async_timeout` |
| `ROUTE_OVERLOADED` | 과부하(503) | true | 요청이 많아요, 잠시 뒤 다시 | `overloaded` |
| `ROUTE_SECONDARY_SYNC_ONLY` | 2차(카카오) 결과는 저장할 수 없어 **나중 조회로 줄 수 없음** | true | 잠시 뒤 다시 조회해 주세요 | `async_secondary_sync_only` · `sync_secondary` 뒤 재조회 *(6단계 추가)* |
| `ROUTE_NO_RESULT` | 조건에 맞는 경로 없음 또는 TMAP 후보 모두 운행 종료 | **false** | 조건에 맞는 경로가 없어요 / 지금은 대중교통으로 갈 수 없어요 | `async_no_result` *(6단계)* |
| `ROUTE_QUOTA_EXCEEDED` | 공급원 하루 한도 소진 | **false** | 공식 교통 안내를 확인해 주세요 | `async_quota_exceeded` *(6단계)* |
| `ROUTE_ACCESS_EXPIRED` (200 `unavailable`) | DB 접수 10분 후 동일 `request_id`·본문 재전송. 기존 경로 ID 반환 | **false** | 경로 조회 시간이 지났어요. 새 요청 ID로 다시 요청해 주세요 | — |
| `ROUTE_INVALID` (400) | 목적지를 못 찾음 | false | 목적지를 찾을 수 없어요 | 목적지에 `없는곳` |
| `FESTIVAL_LOCATION_UNKNOWN` (400) | 축제 좌표 없음 | false | 축제 위치를 확인할 수 없어요 | `fst_000006` |

## 4. 공급원 구분 — 꼭 지킬 규칙 (강사 피드백 API 2)
| `provider_tier` | 공급원 | 받는 방법 | 다시 보기 |
|---|---|---|---|
| `primary` | TMAP | 200(바로) 또는 202 → 상태 조회 | 결과 보존 시간 안에는 A05로 다시 조회 가능 |
| `secondary` | 카카오맵 | **200(접수 응답) 안에서만** | ❌ 저장 불가 → 다시 보려면 **새로 요청**. A05로 다시 부르면 `ROUTE_SECONDARY_SYNC_ONLY` |
| `mock` | 모의 서버 | 둘 다 | 가능 |
- **11/24 팀 결정** — TMAP Free 하루 10건(오류 포함)을 유지하고, 한도에 도달하면 카카오 2차(하루 1,000건)를 사용합니다. 부하 시험은 모의 응답을 사용합니다.
- 11/24 팀 결정으로 TMAP 경로를 카카오 지도 위에 그립니다(①). 카카오는 11/20 공식 답변에서 타사 지도 위 표시를 허용했고, SK는 회신이 없습니다. 경로 아래에 **경로 정보: TMAP**을 표시합니다.
- SK가 금지 회신하면 TMAP 경로를 소요 시간·환승·정류장 목록으로 표시합니다.
- 실제 모드에서는 TMAP의 운행 종료 후보를 제외하고 남은 후보만 표시합니다. 카카오 후보는 `service_running=null`이며 '막차 확인 불가'는 `notices`에 들어갑니다.
- 화면은 `secondary` 결과를 받으면 **그 화면에서 바로 그리고**, 새로고침·뒤로가기 뒤에는 '다시 조회' 버튼을 보여 주세요(같은 결과를 다시 불러올 수 있다고 안내하지 않기).
- 시연에서는 화면 구석의 **'모의 데이터' 표시(`is_mock`)**로 모의/실제 구간을 구분합니다.

## 5. 변경 기록
| 날짜 | 내용 | 작성 |
|---|---|---|
| 12/01 | 통합 `main`의 혼잡 적은 귀가·혼잡 지도 계약, 추천 5유형 반려견 근거와 030 저장 상태를 반영 | 권오현 |
| 11/23 | 처음 작성. 6단계(2차 공급원·오류 시나리오) 모의 서버 반영 | 권오현 |
| 11/23 | A02·A03 실제 DB 조회(TourAPI 870건), 여러 상태 필터, 실제 축제 ID로 귀가 등 연결 | 권오현 |
| 11/23 | W36 STEP3 막차 처리와 합성 응답 시험 반영(기본 모의 유지) | 권오현 |
| 11/23 | STEP4 011 및 A04/A05 DB 저장 구현 | 권오현 |
| 11/24 | A04·A25 토큰 만료 뒤 재전송 응답 명시, P18 축제 시험 데이터·조회 계정 수정 | 권오현 |
| 11/24 | 강사 11/23 일지 피드백에 따라 A02·A03 응답 발췌, A10 학원망 실호출 범위, 첫 시연 모의 구간 표시 | 권오현 |
| 11/24 | 011·012·P18·T25a·b 로컬 검증 결과와 화면·워커 확인 범위 갱신 | 권오현 |
| 11/24 | v0.5 팀 결정 14건과 프론트 연동 기준 반영 | 권오현 |
| 11/24 | v0.5 A42 점수는 신유빈 11/24 B안(두 출처 합산)을 따르고, 네이버는 데이터랩 검색어 트렌드를 사용합니다. 약관상 네이버 검색 결과는 A81 표시에만 사용합니다. 권오현 확정 및 한태경 16:09 NAVER API HUB 명세 반영 | 권오현 |

11/24 SQL·DB 시험 기준 커밋은 `ohyun` `719484d`입니다. 이 커밋 이후 집 PC 일회용 `pgvector/pgvector:pg17` 컨테이너에서 `run_tests.sh`로 001~028를 적용하고 010~015 되돌리기·재적용과 T25a~c 백업 복원을 확인했습니다. 실행기 출력 PASS 표기 265줄(개별 시험 PASS 260건 + 요약 5줄), FAIL 0입니다. 001~014 적용 후 저장소 루트에서 `python -m pytest backend/tests -m db -q`는 16개 통과, 오프라인 `python -m pytest backend/tests -q`는 490개 통과·25개 건너뜀입니다. AWS 검증은 W65 AWS 구성 뒤 같은 실행기로 다시 실행합니다(AWS 환경 신유빈 관리). [11/24 SQL 로그](../db/results_2026-11-24.log)
| 11/26 | A83~A85 RAG 공식 문서 검토 API(W27, 마이그레이션 029) 구현 — 1-3절 | 권오현 |
| 11/26 | A10 혼잡 구역(`areas[]`, `nearby_areas[]`·`data`)에 위치 `center`·경계 `boundary` 추가(모의·실제 공통, 출처: 서울시 주요 121장소 영역 OA-21778, 미수록 시 `null`) | 권오현 |
| 11/27 | 동행 전체 피드 `GET /companion-posts`(최신 작성순, 축제 정보 5칸, `cf3cb35`) 및 A59 동행 상세 `room_id`(작성자·입장 승인 참여자만, 그 외 `null`, `270da35`) 추가(정예진 패치 반영, 모의·DB 공통) | 권오현 |
| 11/27 | A10 혼잡 자동 승인 구현(`c933d3a`·`cb3da74`) — 수동 승인 없을 때 공식 121구역 경계 안쪽 25m 초과 자동 승인(최대 3곳)·±25m 검토(`no_approved_mapping`)·범위 밖 미지원(`no_nearby_areas`), 사람 확인·승인 취소 축제 제외, 수동 매핑 일치 완화(지역 코드+좌표 100m 이내) | 권오현 |
| 11/27 | 맞춤 추천 5유형 1차 구현(`a081a1f`·`f4fbe2c`·`218a5a6`·`24767bf`) — 마이그레이션 030(`festival_source_texts` 신설·`festival_tags` 5유형 확장), 원문 저장, 분류 모듈(v1.1, 판정 `candidate` 저장·A38 API 미노출) | 권오현 |
| 11/27 | A04·A05·A25 이동 편한 경로(`route_preference=accessible`) 승강기 판정 5칸·점수·정렬·`notices`·모의 2후보 구현(`6e4af2f`) | 권오현 |
| 11/30 | 이동 편한 경로 정렬을 상태 우선(`verified`→`partially_verified`→`unverified`→`blocked`)으로 수정하고 승강기 실시간 갱신(`METRO_ELEVATOR_LIVE`, 기본 꺼짐)을 백그라운드·실패 10분 대기로 보완(`6397ed3`) — 1-4절 | 권오현 |
| 11/30 | 5유형 후속 수정(`cdbc400`·`0e651f3`·`1af2bbf`) — 서울 문화행사 제목 연결 시 연도·`제N회` 제거(`match_title_key`), TourAPI 수집 CLI `--refetch-missing-texts` 옵션 추가 | 권오현 |

## 6. 결정 기록

| 결정 | 상태 | 설계서 반영 위치 | 확인 |
|---|---|---|---|
| 1. TMAP 무료 유지 — Free 하루 10건(오류 포함), 한도 도달 시 카카오 2차(하루 1,000건). 부하 시험은 모의 응답. 유료 전환 안 함 | 확정(11/24 팀 결정) | 5·9-1·9-2·11절 | 11/24 신유빈 확인 |
| 2. A27 실시간 주차 빈자리 — 채택 안 함(11/24). A08 시설에서 주차장 위치만 제공 | 확정(11/24 팀 결정) | 0-2·6-1·6-2·13절 | 11/24 신유빈 확인 |
| 3. A42 점수는 신유빈 11/24 B안(두 출처 합산)을 따르고, 네이버는 데이터랩 검색어 트렌드를 사용합니다. 약관상 네이버 검색 결과는 A81 표시에만 사용합니다. 한 출처만 반영 시 '일부 출처만 반영', 두 출처 모두 점수가 없으면 마지막 성공 목록 또는 빈 목록 반환 | 확정(11/24 권오현) | API 0-A·6-2·9-1·13·19절 · DB 6-4·19절 및 017 | API 신유빈(W125) · 화면 정예진(W127) |
| 4. 마이페이지 — 마이페이지 API는 비밀번호 변경·탈퇴·관심 축제만 제공. 운영 공지·이용약관은 고정 문서 링크(별도 API 없음) | 확정(11/24 팀 결정) | 1·6-4-6절 | 11/24 신유빈 확인 |
| 5. TMAP 지도 표시 — TMAP 경로를 카카오 지도 위에 그림(①). 카카오 공식 답변(11/20)은 타사 지도 위 표시 허용, SK는 회신 없음. 경로 아래 **경로 정보: TMAP** 표기. SK가 금지 회신하면 TMAP 경로를 소요 시간·환승·정류장 목록으로 표시합니다. | 확정(11/24 팀 결정) | 5·11절 | 11/24 신유빈 확인 |
| 6. 서울 혼잡 시연(W89) — 서울빛초롱축제(`fst_01M835B57450M888RBNEFVRWWA`) · 광화문·덕수궁 POI009, 시의회 앞 POI130, 명동 관광특구 POI003. 숭례문 파수의식은 TourAPI EV03 행사로 범위에서 제외 | 확정(11/24 팀 결정) | A10(6-2) | 11/24 신유빈 확인 |
| 7. 인증 — 비밀번호 해시 argon2id, Access JWT 30분, Refresh 14일, 로그인 IP당 분당 10회 | 확정(11/24 팀 결정) | 1·9-1절 | 11/24 신유빈 확인 |
| 8. 보존 기간 — DB 7-0의 보존 기준 확정. 대화 체크포인트 7일, 알림 90일, 경로 요청 30일 뒤 삭제(사건 연결 행은 보존표에 따라 처리) | 확정(11/24 팀 결정) | 7-6·9-1절 | 11/24 신유빈 확인 |
| 9. 운영자 화면 DB 조회 — FastAPI에서 권한 확인 후 서버 계정 `noldaga_service`를 경유해서만 조회 | 확정(11/24 팀 결정) | 1·7절 | 11/24 신유빈 확인 |
| 10. 차단 해제 뒤 1:1 채팅방 — 차단을 해제해도 기존 1:1 채팅방은 닫힌 채 유지. 다시 대화하려면 새 방에서 시작 | 확정(11/24 팀 결정) | A49·A50·A67(6-4) | 11/24 신유빈 확인 |
| 11. 장애 감지·복구 초기 SLO — 귀가 조회 p95가 3초를 초과한 상태가 30초 이어지면 장애, 3초 이하가 5분 유지되면 복구. W96 계측 뒤 숫자만 조정하며, 조정 시 설정 버전(`LIMITS_VERSION`)을 올림 | 확정(11/24 팀 결정) | 7-0·7-5·9-1·12절 | 11/24 신유빈 확인 |
| 12. 운영비 — 축제 하루 방문자 1만 명·1인 1.5회는 계산용 가정 | 확정(11/24 팀 결정) | 9-2절 | 11/24 신유빈 확인 |
| 13. 추천 API A36~A41 담당 — 신유빈(협업 규칙) | 확정(11/24 팀 결정) | 6·6-3·6-4절 | 11/24 신유빈 확인 |
| 14. BFCL 30문항 채점 — API 설계서 최신판(v0.5) 기준. 원본은 한다영 브랜치 | 확정(11/24 팀 결정) | 4-7·8절 | 11/24 신유빈 확인 |
| 15. 혼잡 적은 귀가(`less_crowded`)·통합 혼잡 지도 담당 — 신유빈(11/30 권오현·신유빈 #일반 스레드). 권오현은 `accessible`(이동 편한 경로)만 담당. `real_routes.py`의 `_rank_candidates`는 공유 파일로 두고 혼잡 점수는 별도 모듈로 분리 | 제안(11/30 권오현) · 신유빈 확인 대기 | 12/04 묶음 반영 예정 | 11/30 #일반 스레드 전달 |
| 16. 12/8 중간발표 대표 축제 — 서울한국춤페스티벌(`fst_01M8CTH3WSE4YSK36D81HYHP22`, 남산공원 POI091), 대체 = 서울빛초롱축제. 기존 6번(서울빛초롱축제 혼잡 시연 대상)은 12/8 대체 축제이자 수동 승인 매핑 시연 대상으로 유지 | 확정(11/27 팀 결정 · 11/30 유지 확인) | 12/04 묶음 반영 예정 | 11/27 팀 결정 · 11/30 확인 |
| 17. A10 구역 안 자동 승인 규칙 — 매핑 파일에 수동 승인이 없으면 서울시 공식 121구역 경계로 자동 판정(경계 안쪽 25m 초과 자동 승인 최대 3곳, 경계 ±25m 검토 `no_approved_mapping`, 범위 밖 미지원 `no_nearby_areas`). 사람 확인 축제(`multiple_sites_or_route`·`venue_to_confirm`·`missing_venue_name`)와 승인 취소 축제는 자동 승인 제외, 수동 매핑 일치 기준은 지역 코드 + 좌표 100m 이내 | 확정(11/27 구현 반영) | 12/04 묶음 반영 예정 | 11/27 정예진 요청 → 권오현 구현 · 강사 11/27 ④ 사례 시험 예정 |
