# 5ace75da Route 안전 처리 복원 교차 검증

## 기준

원격 yubeen 5ace75da의 backend·마이그레이션·docker·.env.example를 별도 임시 폴더에 추출했다. 제품·시험 기대값을 수정하지 않고 WSL Python 3.14에서 고정 도구·모델 응답으로 실행했다. 실제 모델·외부 API·DB·브라우저 호출은 없다. 원격 코드를 dayoung 제품 파일에 병합하지 않았다.

## 변경 확인

0e5950db 대비 변경 파일은 backend/agents/roles/route.py 하나다. 목적지 dataclass 표현 제외, 두 도구 호출의 예외 고정 처리, 비객체 응답 Mapping 검사가 복원됐다. 혼잡 비교 기능·candidate_id·comparison_slot 경로를 제거하거나 이전 파일로 통째로 되돌린 변경이 아니다.

## 실행

```bash
PYTHONPATH=backend python -m pytest backend/tests/agents/test_agent_privacy_boundary.py backend/tests/agents/test_route_agent.py -q --tb=short
PYTHONPATH=backend python -m pytest backend/tests/agents -q --tb=short
```

| 실행 | 결과 | 증빙 |
|---|---|---|
| 개인정보 경계·Route 관련 | 19 passed, 5 subtests passed, 1 warning, 2.10s | [관련 출력](Agent_5ace75d_Route경계_출력.txt) |
| Agent 전체 | 472 passed, 39 subtests passed, 1 warning, 6.05s | [전체 출력](Agent_5ace75d_전체회귀_출력.txt) |

관련 19건은 전체 472건에 포함되므로 합산하지 않는다. 이전에 실패한 목적지 repr·도구 예외 전파·None 응답 처리 3건은 모두 통과했다. 합성 표식으로 검증했으며 실제 개인정보를 넣지 않았다. 경고는 기존 OpenTelemetry 사용 중단 안내이며 pytest-asyncio 루프 설정 안내가 별도로 출력됐다.

## 판정 범위

5ace75da 원형의 Agent 회귀는 전체 통과했다. [0e5950db의 DB·워커 129건](../../auto-healing/healing-integration/Healing_0e5950d_교차검증.md)은 이전 커밋에서 수행한 별도 실행이다. 이번에 DB 묶음을 재실행한 것처럼 표시하지 않는다. main 병합·운영 배포, 실제 모델·실부하 복구 효과, 최종 JBB 실제 모델 재시험 완료를 뜻하지 않는다.