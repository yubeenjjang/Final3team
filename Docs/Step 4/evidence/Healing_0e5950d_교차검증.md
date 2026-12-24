# 0e5950db baseline 호환·DB 워커 교차 검증

## 기준과 범위

원격 yubeen 0e5950db의 원형을 별도 임시 폴더에 추출했다. backend·마이그레이션·docker·.env.example를 사용했으며 실제 .env는 복사하지 않았다. WSL Python 3.14, 기존 fixture의 일회용 PostgreSQL·Redis를 사용했다. 시험 기대값·제품 코드의 임시 보정 없이 실행했다. 실제 모델·외부 API·공용 DB·기존 nol-* 서비스는 사용하거나 변경하지 않았다.

## baseline 수정 확인

diagnosis_record._baseline은 전체 형식의 시각·30초 구간·complete·근거 ID 검증을 유지한다. complete/from/to/metric_ids가 모두 없는 숫자 전용 형식만 별도 분기로 처리하며 없는 메타 필드는 생성하지 않는다. 저장 가능한 숫자 항목의 허용 목록·_number 검증과 unverified_pre_detection_window 표기를 유지한다.

추가 test_diagnosis_record_baseline_full_numeric_and_invalid_number 함수는 전체·숫자 전용 성공과 잘못된 비율 거부의 세 조건을 한 시험 함수 안에서 확인한다. 세 개의 독립 pytest 사례로 합산하지 않는다.

## 실행 결과

| 실행 | 결과 | 원출력 |
|---|---|---|
| backend/tests/agents 전체 | 469 passed, 3 failed, 39 subtests passed, 1 warning, 7.31s | [Agent 출력](Healing_0e5950d_Agent회귀_출력.txt) |
| backend/tests/healing 전체 + api/test_route_metrics.py + api/test_healing.py + load/test_w106_route_fault_probe.py | 129 passed, 1 warning, 62.23s | [DB·워커 출력](Healing_0e5950d_DB워커_출력.txt) |

```bash
PYTHONPATH=backend python -m pytest backend/tests/agents -q --tb=short
PYTHONPATH=backend python -m pytest backend/tests/healing/ backend/tests/api/test_route_metrics.py backend/tests/api/test_healing.py backend/tests/load/test_w106_route_fault_probe.py -q --tb=short
```

단계 3 워커의 기존 DB·Redis 연결 시험을 포함해 두 번째 묶음은 전부 통과했다. invalid_diagnosis_record와 기존 worse_rejection 실패·마이그레이션 수 고정 검사 오류는 이번 묶음에서 재현되지 않았다. W106 도구 시험 9건도 포함한다. 앞선 116건과 시험 구성이 달라 단순 통과 수 증가를 성능 개선으로 해석하지 않는다. 경고는 기존 OpenTelemetry 사용 중단 안내이며 pytest-asyncio 루프 설정 안내도 별도로 출력됐다.

## Agent 전체의 별도 실패 3건

모두 test_agent_privacy_boundary.py다.

- test_request_repr_hides_destination: RouteRequest.destination에 repr=False가 없어 합성 목적지 표식이 객체 표현에 남았다.
- test_transport_exception_text_never_escapes_route_boundary: RouteAgent의 도구 호출 예외가 고정 안내로 변환되지 않고 전파됐다.
- test_malformed_route_response_is_a_fixed_failure: None 응답에 .get을 호출해 예외가 발생했다.

같은 수정본의 roles/route.py에는 혼잡 비교 기능이 추가돼 있지만 기존 목적지 repr 제외·도구 호출 예외 처리·Mapping 응답 검사가 빠져 있다. baseline 수정 파일과 별개 경계이며 이번 검토에서 임의 수정하지 않았다. 합성 표식으로 시험한 결과이지 실제 개인정보 유출 사건이 확인된 것은 아니다. 새 비교 기능을 보존하면서 기존 안전 처리를 되살린 뒤 세 시험을 재실행해야 한다.

## 판정

baseline 형식 호환과 DB·워커 연결 수정은 위 범위에서 확인했다. Agent 전체는 3건 실패이므로 전체 통과·main 병합 준비 완료로 표시하지 않는다. 실제 모델·실부하 B1 성능, 자연 회복 종료의 모든 실제 DB 경쟁 조건은 별도 검증 범위다.