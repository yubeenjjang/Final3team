# 챗봇 귀가 인계의 실제 화면 경계 확인

## 기준

[별도 시험 환경](Agent_별도화면_시험환경.md)의 main 5121a05 포함 dayoung 79f2da2 고정 복사본. 모의 축제·경로 공급원과 고정 모델을 사용했다. 실제 외부 경로 API·LLM·공용 DB는 사용하지 않았다.

## 브라우저 실행

- 일반 챗봇에 축제명과 서울역 귀가 요청을 입력하면 축제 선택을 먼저 요청했다.
- 모의 축제 목록에서 광화문 겨울빛 축제 상세를 열었다. 상세에 표시된 챗봇 링크는 /assistant?festival_id=fst_000001이었다.
- 해당 링크 주소로 진입해 서울역으로 귀가하고 싶어요를 전송했다.
- 최종 답변은 돌아갈 목적지를 알려주세요였다. 경로 완료 또는 기존 귀가 요청 재사용으로 표시되지 않았다.

[브라우저 원본 화면](Agent_챗봇귀가_목적지확인.jpg)을 보존한다. 일부 Next 링크 클릭 뒤 화면이 바뀌지 않은 구간은 표시된 링크 URL로 직접 이동했으므로 모든 링크의 클릭 전환까지 통과한 시험으로 보지 않는다.

## 시험 DB 대조

| 실행 | 상태 | 선택 축제 | 경로 요청 | 도구 호출 |
|---|---|---|---|---|
| run_01MA16C6GSDH0JNNAQRWABYK9H | succeeded | 없음 | 없음 | 0 |
| run_01MA16DZWAR6ZF64AR6G7SNW7Q | succeeded | fst_000001 | 없음 | 0 |

succeeded는 챗봇 답변 완료 상태다. 유효 귀가 경로 완료를 뜻하지 않는다. 목적지 원문·토큰·세션 값은 DB 출력이나 공개 증빙에 복제하지 않았다.

## 코드 확인

frontend/src/features/assistant/chatbot/api.ts의 askAssistant 요청 context는 festival_id만 포함한다. destination을 받는 인자나 request 필드가 없으며, AssistantHub도 목적지 선택 결과를 넘기는 연결이 없다. 같은 파일에서 route_request_id는 응답을 읽는 데만 사용되며 후속 질문 context에 포함하지 않는다. 확인한 최신 원격 yejin 6a1d9e2도 이 요청 부분은 같다.

API의 AssistantContext는 destination·route_request_id를 지원한다. 따라서 이번 상태에서는 검증된 축제 ID가 Supervisor에 전달되지만 구조화된 목적지가 없어 경로 생성 전 되묻기로 끝난다. 자연어 목적지를 Agent가 임의로 추출해 이 제한을 우회하지 않았다.

화면 응답은 현재 route_request_id와 route_access_token이 함께 있을 때만 route 링크를 구성한다. 이 조건과 A06의 내부 인증·재조회 계약도 화면 연결 시 확인해야 한다. 이번에는 경로 자체가 생성되지 않아 해당 후속 링크의 성공/실패를 판정하지 않았다.

## 다음 연결 지점

예진님 담당 화면에서 목적지 입력·후보 선택 후 A04 PlaceEndpoint와 같은 context.destination을 전달하는 방식이 필요하다. 후속 상태 확인은 해당 route_request_id와 기존 대화 접근 권한을 함께 유지하도록 맞춘다. 연결 뒤 같은 run_id→route_request_id→A05→결과 화면을 재시험한다. 기존 API의 격리 DB 시험 통과나 귀가 화면의 직접 조회 성공을 이 전체 흐름의 완료로 합산하지 않는다. 화면 제품 코드는 담당자 확인 없이 수정하지 않았다.