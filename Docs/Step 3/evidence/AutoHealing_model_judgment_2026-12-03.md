# Diagnosis·Recovery 실제 모델 판단 예비 시험 (2026-12-03)

- 실행 기준: `dayoung be9d5b4`의 모델 어댑터와 인계 코드에 보류 처리 수정(이번 변경)을 적용한 작업 트리
- 실행 환경: Windows, Python 3.12.15, `gpt-6.2-sol`; 키는 로컬 환경에서 읽고 출력·저장하지 않음
- 시험 성격: **모의 사건 지표·가상 허용 정책을 사용한 실제 모델 호출**. 실제 A15/A16 사건, A18/A19 정책 서비스, 조치 실행, 재검증은 포함하지 않음
- 실행 방식: `diagnose_route_overload` → `generate_diagnosis` → `propose_route_recovery` → `generate_recovery`. 각 사례 모델 호출 2회, 총 4회. 구조화 출력, `store=false`, 요청당 10초 제한.
- 사전 오프라인 시험(저장소 루트, PowerShell): `$env:PYTHONPATH = (Resolve-Path backend).Path; python -m unittest discover -s backend/tests/agents -p 'test_healing_*.py' -q` → 8개 통과

| 사례 | 모의 지표 | Diagnosis | Recovery | 전체 경과 |
| --- | --- | --- | --- | ---: |
| A-1 동일 키 | 표본 30, 중복률 0.8, 내부 p95 4100ms, 공급원 p95 300ms, 큐 깊이 20, 공급원 정상 | `diagnosed`, `duplicate_work` | `select`, `singleflight_enable` 제안 | 8969.0ms |
| A-2 고유 키 | 같은 값에서 중복률만 0.1 | `diagnosed`, `uncertain` | `defer`, 조치 없음 | 5890.0ms |

두 사례의 허용 목록에는 시험을 위해 `singleflight_enable`만 넣고 독립 토글을 **있다고 가정**했다. 현재 기본 `_flights`와 구분된 실제 토글을 구현·측정한 결과가 아니다. A-1의 `select`도 실행 승인이 아니라 제안이다. A-2는 입력 원인이 불확실하다는 모델 판단이며, 허용 목록에 적합한 다른 조치가 없어 정상 보류했다. 실제 표본·30초 지속 감지와 p95 5분 회복은 시험하지 않았다.

모델 오류·금지 조치·근거 불일치 시 안전 보류는 위 오프라인 시험에서 확인했다. 실제 서비스의 B1 규칙 대체, 사건 이력, 조치 적용 및 원복은 후속 연속 시험이 필요하다.
