# main 8615fc6d 통합 후 교차 검증

실행일: 2026-12-21. 제품·대응 시험·fixture는 **main 8615fc6d**의 Git archive를 그대로 사용했다. 기존 브랜치 수정이나 fixture를 추가로 섞지 않았다. 고정 원본 893개 파일의 내용을 다시 대조해 변경 없음을 확인했다.

## 결과

**기존 시험의 서로 다른 사례 35건 통과, 실패·skip 0건.** 팀장 보고 332건 전체를 재현하거나 그 수에 합산한 결과가 아니다.

| 묶음 | 실행 결과 | 확인 범위 |
|---|---|---|
| 핵심 7개 파일 | 24 passed, 14.86초 | 응답 유실·MTTR 모드·자연 종료 원자성·정책 동등성·모델 설정·SEC-05·SEC-08 |
| R2 보강 3개 파일/선택 함수 | 11 passed, 4.43초 | 악화/시간 제한 원복, 초기 안정화, 정상 창 누락·장애 재발, 의도적 차단과 실제 안전 감지 구분 |
| 실제 DB MTTR 읽기 관찰 | 위 사례 중 2건 재실행, 2 passed, 4.18초 | 제품의 close_incident 원 함수를 호출한 직후 DB를 읽어 unresolved·mttr_s=null 확인. 별도 새 사례 수로 더하지 않음 |
| 일반 Recovery defer 관찰 | 안전한 미제출 검사 1 passed, 4.48초 | 아래 보류 상태를 관찰한 것이며 최종 재시도·종료 정책이 통과했다는 의미가 아님 |

모든 판단은 고정 응답이다. 실제 모델·외부 공급원 호출·비용은 **0**. PostgreSQL 17(pgvector)·Redis 7은 시험 fixture가 생성·정리한 일회용 환경이며 응답 유실 시험에서 schema_migrations 001~040·40행을 직접 확인했다. 운영 DB·기존 볼륨·실제 .env는 사용하지 않았다.

## 응답 유실·실제 Redis 적용 1회

- incident_id: `inc_01MABPCF81VST3D5S53GWMHDX4`
- plan_id: `rp_01MABPCF91E2Z6TX6TBH64VA79`
- attempt_id: `ra_01MABPCF91E2Z6TX6TBH64VA7A`
- 같은 키 재전송 시 같은 ID, 계획·예약·시도 각 1건.
- Redis 활성화 함수 호출·실제 신규 활성화·DB 적용 함수 호출·applied 이벤트 각 1회.
- Diagnosis·Recovery 고정 판단 각 1회.

워커 객체를 새로 만든 재시작 재현이다. 전용 워커 Docker 컨테이너/OS 프로세스 기동·재기동이나 실제 모델 응답 유실 시험으로 확대하지 않는다. 기존 main에 fixture가 함께 반영되어 파일을 가져오거나 importorskip을 우회하지 않고 실행됐다.

## 수정 확인과 보류 범위

- MTTR: 종료 모드 5개 단위 사례는 normal_recovered만 시간을 기록하고 나머지 null을 확인했다. 실제 DB에서도 악화 원복·시간 한도 원복 2건의 unresolved·mttr_s=null을 읽었다. 과거 86bbd33a의 64초 기록은 소급 변경하지 않는다.
- 자연 종료: 상태·결과·이벤트 원자성, 이벤트 저장 실패 시 전체 롤백과 재시도, 재생성한 워커의 중복 종료 방지를 확인했다. 300초 정상은 합성 시계열·evaluated_at을 사용한 제어 시험이며 실부하를 5분 기다린 시험이 아니다.
- 정책·설정: HTTP·워커의 W48 허용/거부 동등성, 명시 모델 사용과 빈 모델 설정 시작 차단을 확인했다.
- SEC-05: 실제 DB·Redis에 연결한 워커 객체의 내부 제출 경로에서 잘못된 실행 ID·금지 조치·선점 상실 등을 거부하고 새로운 예약·적용이 생기지 않음을 확인했다. 이미 예약이 있는 중복 요청은 기존 예약 1건을 유지한다. 워커 전용 컨테이너 전체 진입점 시험과 구분한다.
- SEC-08: 미확인·모호·상세 실패·ID 불일치 시 선택 유지·A04 0건, 명확한 변경과 검증된 상세일 때 새 축제의 A04 1건을 확인했다.

### 일반 Recovery 보류는 별도 확인 필요

모의 Diagnosis는 capacity, Recovery는 유효한 `decision=defer`, `action=null`, `reason=model_deferred`를 반환하도록 했다. 실제 활성 R2 충돌을 새로 재현한 시험은 아니며 일반 보류 분기만 분리했다.

사건 `inc_01MABPNP752YDCS8BW6Q9TXD3W`에서 관찰된 값:

| 항목 | 값 |
|---|---|
| 워커 반환 | no_candidate / model_deferred |
| 사건 상태 | diagnosing |
| 선점 즉시 해제 | false, release_reason=null |
| 예약 | 0 |
| _find_deferred_open_incidents 후보 포함 | false |

자연 종료 조회는 현재 open + released + b1_deferred 접두어를 대상으로 한다. 일반 Recovery defer는 여기에 포함되지 않았다. 다만 선점 후보 SQL에는 diagnosing도 포함되어 만료 후 재선점 경로가 있으므로 영구 정체로 단정하지 않는다. **즉시 해제/대기 시간, 최신 관측 재판단, 시도 소진 이후 종료 기준은 담당자 계약 확인이 필요하다.** 해당 제품 코드는 수정하지 않았다.

첫 보조 관찰은 시험 폴더 밖에서 실행해 use_user_db fixture를 찾지 못했다. 임시 backend/tests/agents 아래에 관찰 파일을 둔 뒤 실행한 위 최종 결과만 사용했다. 이 준비 오류를 제품 결함이나 기존 35건의 실패로 집계하지 않는다.

## 실행·증빙

- [집계·DB 행·계수](Healing_main8615fc6d_교차검증_2026-12-21.json)
- [최종 원출력](Healing_main8615fc6d_교차검증_2026-12-21_출력.txt)
- [커밋된 MTTR 관찰기](Healing_main8615fc6d_교차검증_2026-12-21_MTTR관찰기.txt)
- [일반 보류 관찰기](Healing_main8615fc6d_교차검증_2026-12-21_보류관찰기.txt)

main 원본의 backend·docker·Docs/Step 2/db·.env.example을 별도 디렉터리에 추출하고 PYTHONPATH=backend:., PYTHON_DOTENV_DISABLED=1, APP_ENV=test, ROUTE_PROVIDER=mock, ASSISTANT_PROVIDER=mock, UTIC_ENABLED=false로 실행했다. 모델·공급원 키는 비웠다.

```text
python -m pytest backend/tests/agents/test_healing_response_loss_once_postgres.py backend/tests/healing/test_close_incident_mttr_modes.py backend/tests/healing/test_step5_13_deferred_close.py backend/tests/healing/test_w49_w50_step5_5_policy_parity.py backend/tests/healing/test_healing_worker_model_config.py backend/tests/agents/test_sec05_worker_submit_postgres.py backend/tests/api/test_sec08_supervisor_festival_switch.py -q -s --tb=short -p no:cacheprovider

python -m pytest backend/tests/healing/test_w49_w50_step2_execution.py::test_pg_redis_r2_rollback_before_validation_on_worse_or_timeout_and_close_unresolved backend/tests/healing/test_w49_w50_step5_11_stabilization_and_deferred_close.py backend/tests/healing/test_w49_w50_step5_7_incident_dedup.py -q --tb=short -p no:cacheprovider
```

MTTR 관찰기는 임시 추출본 루트에 mttr_observer.py로 두고 위 선택 함수에 `-p mttr_observer -s`를 더해 실행했다. 일반 보류 관찰기는 임시 backend/tests/agents/test_dayoung_defer_probe.py로 복사해 pytest로 실행했다. 두 파일은 원 제품 파일을 덮어쓰지 않았다. 공개 원출력은 로컬 설치 경로만 가렸다.
