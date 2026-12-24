# main 43b2d4db 일반 Recovery 보류 연결 교차 검증

실행일: 2026-12-21. 제품은 **main 43b2d4db**를 별도 추출했다. 원본 894개 파일은 Git archive와 내용이 같았고, 새 Agent 연결 시험 한 개만 추가했다. 제품·정책·DB·기존 fixture 코드는 수정하지 않았다.

## 결과

- 기존 main 시험: **91 passed**, 실패·skip 0, 35.25초. Healing 폴더 90건 + 응답 유실 시험 1건.
- 추가 Agent 연결: **2 passed**, 실패·skip 0, 4.93초. `test_healing_deferred_lifecycle_postgres.py`.
- 새 일회용 PostgreSQL 17(pgvector)·Redis 7, fixture의 001~040 적용. 실제 모델·외부 공급원·운영 DB 호출·비용 0.
- 이전 8615fc6d 관찰의 diagnosing·선점 미해제 문제는 아래 모의 연결에서 해제·재판단·종료가 확인됐다. 과거 실행 기록은 소급 수정하지 않는다.

| 사례 | 사건 | 결과 |
|---|---|---|
| 3회 보류 소진 | inc_01MAC2GWKVX1H1S8PV1HWG3QX7 | 진단/복구 판단 각 3회, 서버 입력 읽기 3회, 최종 unresolved·MTTR null |
| 자연 정상 종료 | inc_01MAC2GWQ97YYT15R25Q61Y3A5 | 진단/복구 판단 각 1회, 합성 정상 30개 창으로 normal_recovered, 조치 없음·MTTR null |

두 사례 모두 첫 model_deferred 후 `agent_deferred:no_candidate`로 선점이 해제되고 다음 재판단 시각이 해제 시각 +300초였다. 그 전에 다시 처리하면 idle이며 추가 판단이 없었다. 소진 사례는 격리 DB의 대기 시각을 과거로 바꿔 2·3번째 판단을 실행했고 4번째 선점은 차단됐다.

각 사례에서 예약·복구 시도는 0건, 종료 이벤트는 1건이다. 종료 처리를 다시 호출해도 이벤트가 늘지 않았다. 모델 오류가 아닌 유효한 defer 출력을 사용했으며 모델은 고정 함수다.

## 해석의 경계

- 300초 대기와 정상 유지 시간을 실제로 기다린 시험이 아니다. 재시도 가능 시각과 합성 10초 창·evaluated_at으로 제어했다.
- 서버 입력을 세 번 다시 읽은 것은 확인했지만 새로운 실제 지표 창으로 내용이 갱신되는지·LLM이 새 관측에 따라 재판단하는지는 이번 범위가 아니다.
- 조치가 없는 자연 회복은 조치 귀속 성공·모델 우월성·평균 복구 시간에 합산하지 않는다.
- 실제 워커 컨테이너 루프 대신 실제 DB·Redis를 쓰는 워커 객체를 실행했다. 전용 컨테이너·실부하·실제 모델의 전체 재시험을 대신하지 않는다.
- 첫 추가 시험은 두 사례의 합성 지표 시간대가 겹쳐 두 번째 사건 준비가 실패했다. 서로 다른 구간을 쓰도록 제 시험 자료만 정정하고 새 DB에서 재실행했다. 제품 결함이나 기존 91건의 실패로 집계하지 않는다.

## 실행과 증빙

```text
python -m pytest backend/tests/healing backend/tests/agents/test_healing_response_loss_once_postgres.py -q --tb=short -p no:cacheprovider
python -m pytest backend/tests/agents/test_healing_deferred_lifecycle_postgres.py -q -s --tb=short -p no:cacheprovider
```

main 원본의 backend·docker·Docs/Step 2/db·.env.example을 추출했다. 두 번째 명령에만 개인 브랜치의 추가 시험 파일을 넣었다. PYTHON_DOTENV_DISABLED=1, ROUTE_PROVIDER=mock, ASSISTANT_PROVIDER=mock이며 실제 모델·공급원 키는 비웠다.

- [집계·종료 기록·코드 대조](Healing_main43b2d4db_보류연결_교차검증_2026-12-21.json)
- [최종 원출력](Healing_main43b2d4db_보류연결_교차검증_2026-12-21_출력.txt)

미수정 별도 항목: DUPLICATE_PLAN·AGENT_RUN_ALREADY_SUBMITTED의 claim_lost_409 분류는 이번 보류 수정과 다르다. 기존 거부·중복 실행 방지는 유지되며, 상태 분류와 본인 선점 해제 여부는 담당자 검토 사항이다.
