# 추천과 부가 정보 복합 요청 수정본 대조

## 기준

원격 yejin e4498d9. 해당 커밋의 backend를 별도 임시 폴더로 추출해 시험했다. 제품 코드를 dayoung이나 main에 병합하지 않았다. WSL Python 3.14, 도구·모델 응답 모의, 실제 LLM·외부 API·DB·브라우저 호출 없음.

## 확인

- 지역·주말 날짜 조건을 정규화해 검색한 축제 후보의 날씨 조회가 가능했다.
- 혼잡도 조회가 실패해도 확인된 추천 후보를 답변에 사용할 수 있었다.
- 검색에 없는 축제 ID의 부가 정보 조회는 도구 실행 전에 차단됐다.
- 추천 결과는 사용자 선택 ID로 반환되지 않았다. 실제 대화 저장 상태는 이번 시험 범위가 아니다.
- 복합 요청에 긴급 증상이 포함되면 축제 검색 전에 고정 안내가 반환됐다.
- 기존 Supervisor 진입·인계·귀가 연속 질문 및 RAG 공개 경계 시험을 함께 통과했다.

## 실행

```bash
python -m pytest backend/tests/agents/test_festival_agent.py backend/tests/agents/test_supervisor_runner.py backend/tests/agents/test_supervisor_handoff.py backend/tests/agents/test_supervisor_route_sequence.py backend/tests/agents/test_rag_public_boundary.py backend/tests/agents/test_rag_safety_dispatch.py -q --tb=short
```

**67 passed, 1 warning in 2.68s**. 기존 OpenTelemetry 경고 1건과 pytest-asyncio 설정 안내가 있었다. 예진님 공유 120건과 시험 구성이 다르며 합산하지 않는다. 관리자 모의시험 실패 10건은 이번 실행 대상에 없으므로 재현 여부를 판정하지 않았다.

## 정책과 남은 범위

동시 확인한 yubeen 7e90f24·ohyun d356171의 전역 Healing HTTP 서비스는 여전히 MockA2Policy다. 유빈님 새 B1·재시작 복원 보완은 HTTP·워커 정책 통일과 구분한다. 실제 모델 성능·화면·워커·DB 연속 시연 검증은 이 기록의 범위 밖이다.