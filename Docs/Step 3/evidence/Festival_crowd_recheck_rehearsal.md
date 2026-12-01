# Festival 오래된 혼잡 재확인 모의 리허설

`backend/agents/crowd_recheck.py`는 12/8 시연안을 검증하기 위한 **별도 LangGraph 흐름**이다. 현재 A06 워커나 실제 혼잡 API에는 연결하지 않았다. 두 도구 응답과 재확인 판단 모두 시험용 고정값이며, 실제 LLM·서울시 원본 조회·캐시 우회 결과로 해석하지 않는다.

```bash
cd backend
python -m agents.check_crowd_recheck
python -m unittest tests.agents.test_crowd_recheck -q
python -m unittest tests.agents.test_crowd_reflection_model -q
```

첫 응답은 남산공원 `POI091`의 50분 전 모의 관측, 두 번째는 같은 구역의 5분 전 모의 관측이다. 답변에는 두 번째 관측의 출처·시각과 모의 표시가 포함된다. 시험은 새 값 안내, 같은 시각 보류, 다른 구역 보류, 재조회 실패·판단 보류, 30초를 넘긴 늦은 응답 폐기를 확인한다. `unavailable`은 혼잡만 요청한 경우의 보류 상태이며, 검색·상세가 먼저 성공한 복합 요청의 `partial`과 구분한다.

모델 판단을 포함해 리허설하려면 `python -m agents.check_crowd_recheck --live-judge`를 실행한다. 키는 `OPENAI_API_KEY`로 전달하거나 숨김 입력한다. 이 경우 **첫·두 번째 혼잡 응답은 여전히 모의**이고 판단만 실제 모델이다. 모델에는 기준 시각·첫 관측 시각·축제 ID·구역 코드·출처를 주며 코드의 `stale` 판정은 알려주지 않는다. 모델 오류·무효 응답·보류 판단이면 두 번째 도구 호출 없이 `unavailable`로 끝낸다. 이 명령의 실제 모델 실행 결과는 아직 기록하지 않았다.

**팀 결정 후 남은 연결:** 운영 `Festival Agent` 전이, 재조회 시 캐시 정책, 혼잡 응답의 원본/캐시 구분, 발표 전 한국춤 축제와 남산공원 연결 확인. 이 연결 전에는 운영 동작이 바뀌지 않는다.
