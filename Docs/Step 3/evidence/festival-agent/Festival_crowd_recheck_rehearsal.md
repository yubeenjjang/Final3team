# Festival 오래된 혼잡 재확인 모의 리허설

`backend/agents/crowd_recheck.py`는 12/8 시연안을 검증하기 위한 **별도 LangGraph 흐름**이다. 현재 A06 워커나 실제 혼잡 API에는 연결하지 않았다. 두 도구 응답은 모의이며, 재확인 판단은 고정 응답 또는 실제 LLM 중 선택할 수 있다. 서울시 원본 조회·캐시 우회 결과로 해석하지 않는다.

```bash
cd backend
python -m agents.check_crowd_recheck
python -m unittest tests.agents.test_crowd_recheck -q
python -m unittest tests.agents.test_crowd_reflection_model -q
```

첫 응답은 남산공원 `POI091`의 50분 전 모의 관측, 두 번째는 같은 구역의 5분 전 모의 관측이다. 답변에는 두 번째 관측의 출처·시각과 모의 표시가 포함된다. 시험은 새 값 안내, 같은 시각 보류, 다른 구역 보류, 재조회 실패·판단 보류, 30초를 넘긴 늦은 응답 폐기를 확인한다. `unavailable`은 혼잡만 요청한 경우의 보류 상태이며, 검색·상세가 먼저 성공한 복합 요청의 `partial`과 구분한다.

모델 판단을 포함해 리허설하려면 `python -m agents.check_crowd_recheck --live-judge`를 실행한다. 키는 `OPENAI_API_KEY`로 전달하거나 숨김 입력한다. 이 경우 **첫·두 번째 혼잡 응답은 여전히 모의**이고 판단만 실제 모델이다. 모델에는 기준 시각·첫 관측 시각·축제 ID·구역 코드·출처를 주며 코드의 `stale` 판정은 알려주지 않는다. 모델 오류·무효 응답·보류 판단이면 두 번째 도구 호출 없이 `unavailable`로 끝낸다.

**12/1 실제 모델 판단 리허설:** 사용자가 macOS에서 `dayoung a6fcdaa`를 받은 뒤 `--live-judge` 실행 결과를 공유했다. 모델 `gpt-6.2-sol`이 11:10 관측과 12:00 기준의 50분 차이를 계산해 `recheck`를 선택했다. 같은 축제·구역의 두 번째 **모의** 관측(11:55)을 검증해 `answered`, 도구 호출 2회, 총 393토큰이었다. 답변에는 `seoul_citydata`·관측 시각·모의 표시가 있었다. [공유 출력](Festival_crowd_recheck_live_judge_2026-12-01.json)에 핵심 필드를 보존했다. 정확한 실행 명령·시각·Python 버전은 이 출력에 없으므로 기록하지 않는다. `as_of=2026-12-08`은 시연용 가상 기준 시각이며 12/8 실호출을 뜻하지 않는다.

**팀 결정 후 남은 연결:** 운영 `Festival Agent` 전이, 재조회 시 캐시 정책, 혼잡 응답의 원본/캐시 구분, 발표 전 한국춤 축제와 남산공원 연결 확인. 이 연결 전에는 운영 동작이 바뀌지 않는다.

## 기존 Festival LangGraph 선택 연결

`backend/agents/festival_graph.py`에도 `crowd_judge`와 `crowd_now`를 전달할 때만 재확인 전이가 작동하도록 연결했다. 기본 호출의 기존 `stale` 안내는 바뀌지 않는다. 선택 연결에서는 혼잡 단독 요청이 오래되면 모델 판단 뒤 같은 ID의 `get_crowd`를 한 번 더 호출한다. 검색→상세→혼잡 복합 요청도 이전 호출에 재시도가 없으면 총 4회 안에서 재확인한다. 앞 단계에서 재시도를 써서 이미 4회에 도달했다면 새 호출 없이 `partial`로 끝낸다. 모델 결정 이유는 `FestivalResult.reflection`에 남긴다.

```bash
cd backend
python -m unittest tests.agents.test_festival_graph_crowd_recheck -q
```

이 통합 시험은 **주입한 모의 도구 응답과 고정 판단 함수**로 검증했다. A06 워커·실제 모델·서울시 API를 함께 실행한 결과가 아니다. 운영 요청에 `crowd_judge`를 전달하는 연결과 재조회 캐시 정책은 팀 결정 후 적용한다.

12/8 발표에서 기존 Festival LangGraph 전이를 직접 보여주려면 `backend/`에서 `python -m agents.check_festival_crowd_graph --live-judge`를 실행한다. 이는 **실제 LLM 판단 + 첫·두 번째 모의 혼잡 응답**이며, 결과 JSON에 `judgment`·`tool_calls`·`trace`가 나온다. 기본 `check_crowd_recheck` 스크립트와 달리 기존 `festival_graph.py`를 실행한다. 사이트의 AI 질문 화면이나 실제 서울시 혼잡 API에 연결됐다고 설명하지 않는다.

반복 관측 안전 종료는 `python -m agents.check_festival_crowd_graph --scenario repeated`로 재현한다. 첫·두 번째 모의 응답의 관측 시각이 모두 50분 전이라, 모델이 재확인을 골라도 최종 결과는 `unavailable`이고 혼잡 등급을 답하지 않는다. 실제 모델 판단까지 확인하려면 `--live-judge`를 함께 붙인다. 기본 `fresh`는 두 번째 관측이 5분 전인 성공 장면이다.

재조회 공급원 실패는 `python -m agents.check_festival_crowd_graph --scenario failed`로 재현한다. 두 번째 **모의** 응답이 API 계약의 `SOURCE_RESULT_ERROR`를 반환해도 추가 재시도 없이 `unavailable`로 끝내고 오래된 혼잡 등급을 답하지 않는다. 실제 모델 판단을 포함하려면 `--live-judge`를 함께 붙인다.

**12/1 Festival LangGraph + 실제 모델 판단:** 사용자가 `dayoung 59501f0`을 받은 뒤 시연 명령의 출력을 공유했다. 모델은 11:10 관측과 가상 기준 12:00의 50분 차이를 계산해 `recheck`를 선택했고, LangGraph는 두 번째 **모의** 관측 11:55를 검증했다. 결과는 `answered`, 도구 호출 2회, 모델 371토큰이며 답변에 구역·출처·관측 시각·모의 표시가 모두 있다. [공유 출력](Festival_crowd_recheck_festival_graph_live_judge_2026-12-01.json)을 참조한다. 정확한 실행 시각·Python 버전은 출력에 없다. A06 화면·서울시 원본·캐시 우회 검증으로 세지 않는다.

**12/1 반복 관측 + 실제 모델 판단:** 사용자가 `dayoung f1a0c84`의 `--scenario repeated --live-judge` 결과를 공유했다. 모델은 `recheck`를 선택했지만 두 번째 **모의** 관측의 시각도 11:10이라 `recheck_unavailable`로 종료했다. 결과는 `unavailable`, 도구 호출 2회, 모델 370토큰이다. 답변에는 혼잡 등급이 없고 “현재 축제 주변 혼잡은 확인할 수 없습니다”만 남았다. [공유 출력](Festival_crowd_recheck_repeated_live_judge_2026-12-01.json)을 참조한다. 가상 기준 시각은 12/8이며 실제 서울시 갱신 지연을 뜻하지 않는다.

**12/1 공급원 실패 + 실제 모델 판단:** 사용자가 `dayoung 80ef3a2`의 `--scenario failed --live-judge` 결과를 공유했다. 모델은 `recheck`를 선택했지만 두 번째 **모의** 응답이 공급원 실패라 `recheck_unavailable`로 종료했다. 결과는 `unavailable`, 도구 호출 2회, 모델 373토큰이다. 답변에는 혼잡 등급이 없다. [공유 출력](Festival_crowd_recheck_failed_live_judge_2026-12-01.json)을 참조한다. 실제 서울시 장애 재현으로 세지 않는다.

| 실제 모델 판단 + 모의 혼잡 응답 | 두 번째 관측 시각 | 결과 | 도구 호출 |
|---|---|---|---:|
| 새 관측 | 11:55 | `answered`, 출처·시각·모의 표시 | 2 |
| 같은 시각 반복 | 11:10 | `unavailable`, 혼잡 등급 안내 없음 | 2 |
| 공급원 실패 | 응답 없음 | `unavailable`, 혼잡 등급 안내 없음 | 2 |
