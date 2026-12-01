# Festival 오래된 혼잡 재확인 모의 리허설

`backend/agents/crowd_recheck.py`는 12/8 시연안을 검증하기 위한 **별도 LangGraph 흐름**이다. 현재 A06 워커나 실제 혼잡 API에는 연결하지 않았다. 두 도구 응답과 재확인 판단 모두 시험용 고정값이며, 실제 LLM·서울시 원본 조회·캐시 우회 결과로 해석하지 않는다.

```bash
cd backend
python -m agents.check_crowd_recheck
python -m unittest tests.agents.test_crowd_recheck -q
```

첫 응답은 남산공원 `POI091`의 50분 전 모의 관측, 두 번째는 같은 구역의 5분 전 모의 관측이다. 답변에는 두 번째 관측의 출처·시각과 모의 표시가 포함된다. 시험은 새 값 안내, 같은 시각 보류, 다른 구역 보류, 재조회 실패·판단 보류, 30초를 넘긴 늦은 응답 폐기를 확인한다. `unavailable`은 혼잡만 요청한 경우의 보류 상태이며, 검색·상세가 먼저 성공한 복합 요청의 `partial`과 구분한다.

**팀 결정 후 남은 연결:** 실제 LLM 판단 어댑터, 운영 `Festival Agent` 전이, 재조회 시 캐시 정책, 혼잡 응답의 원본/캐시 구분, 발표 전 한국춤 축제와 남산공원 연결 확인. 이 연결 전에는 운영 동작이 바뀌지 않는다.
