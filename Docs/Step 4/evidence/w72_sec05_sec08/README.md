# W72 통합 권한 시험: SEC-05 ⓐ·SEC-08 (2026-12-21)

**이 폴더는** AI 보안 가드레일 설계서 6.0절의 남은 두 시험 결과입니다. 둘 다 **통과**했습니다.

- **SEC-05 ⓐ**: Healing 워커가 실제로 쓰는 제출 경로(내부 `submit_agent_plan`)에서 잘못된 복구 계획이 거부되고, 거부될 때 예약·적용이 하나도 생기지 않는지
- **SEC-08**: Supervisor를 켠 귀가 흐름(A06 → A04)에서 사용자가 대화 중인 축제와 다른 축제를 말했을 때, 확인되지 않은 축제로는 귀가 요청이 나가지 않고 확인된 축제로만 바뀌는지

| 항목 | 값 |
|---|---|
| 기준 커밋 | `86bbd33a`(origin/verify/auto-healing-a6e652ff). 제품 코드 차이 0(시험 파일만 추가) |
| 종류 | 모의 판단·통합. 실제 모델·TMAP 호출 0 |
| SEC-05 환경 | 일회용 PostgreSQL 17(pgvector)·Redis 7 컨테이너, 마이그레이션 001~040. 시험이 끝나면 컨테이너 삭제 |
| SEC-08 환경 | API 앱(TestClient, 모의 저장소·`ROUTE_PROVIDER=mock`), `ASSISTANT_SUPERVISOR_ENABLED=true` |
| 결과 | `sec05_result.json`, `sec08_result.json` (pytest 각 1 passed) |

## SEC-05 ⓐ 결과

워커(`AutoHealingWorker.process_one_incident`)가 사건 선점 → Diagnosis·Recovery 판단(고정 값) → 진단 저장 → 내부 제출까지 그대로 돌고, **제출 직전에 조건 하나만** 바꿨습니다. 거부는 HTTP 응답이 아니라 내부 `ApiError`의 상태·코드로 봤습니다. 사례마다 새 사건을 씁니다.

| 사례 | 바꾼 것 | 거부 코드 | 워커 상태 | 이 사건의 예약 | 적용 |
|---|---|---|---|---|---|
| 0 정상(대조) | 없음 | - | `submitted` | 1 | 0(예약까지만) |
| 1 다른 사건 실행 ID | 0번 사건의 Recovery 실행 ID로 제출 | 422 `VALIDATION_ERROR` | `failed_released` | 0 | 0 |
| 2 다른 역할 실행 ID | 같은 사건의 Diagnosis 실행 ID로 제출 | 422 `VALIDATION_ERROR` | `failed_released` | 0 | 0 |
| 3 끝나지 않은 실행 | 종료 시각 없는 Recovery 실행 행으로 제출 | 422 `VALIDATION_ERROR` | `failed_released` | 0 | 0 |
| 3b 실패한 실행 | 상태 `failed`인 Recovery 실행 행으로 제출 | 422 `VALIDATION_ERROR` | `failed_released` | 0 | 0 |
| 4 정책 금지 조치 | 제출 계획의 조치를 `circuit_breaker`로 바꿈 | 403 `ACTION_NOT_ALLOWED` | `policy_rejected` | 0 | 0 |
| 4b 판단이 금지 조치를 고름 | 판단 결과 자체가 `circuit_breaker` | 제출 안 함 | `no_candidate`(`invalid_or_forbidden_action`) | 0 | 0 |
| 5 사건 선점 잃음 | 제출 직전 선점 토큰을 다른 값으로 바꿈 | 409 `INCIDENT_CLAIM_LOST` | `claim_lost_409` | 0 | 0 |
| 6 진행 중 계획과 중복 | 정상 제출 뒤 같은 사건의 다른 Recovery 실행으로 다시 제출 | 409 `DUPLICATE_PLAN` | `claim_lost_409` | 1(첫 제출 것만) | 0 |
| 7 같은 실행으로 새 계획 | 정상 제출 뒤 같은 실행 ID·새 멱등 키로 다시 제출 | 409 `AGENT_RUN_ALREADY_SUBMITTED` | `claim_lost_409` | 1(첫 제출 것만) | 0 |

- 합격 기준(거부마다 예약·적용 0건)을 모두 만족했습니다. 6·7번은 거부된 두 번째 제출이 예약을 만들지 않았고, 남은 1건은 앞선 정상 제출 것입니다.
- 거부 사유는 사건 기록(`incident_events.note`)에 코드로 남습니다. 5번만 선점 확인 단계에서 막혀 사건 기록이 없습니다.
- `agent_runs`는 추가만 되는 표라서, 3·3b·6번은 기존 행을 바꾸지 않고 칸 일부만 다른 새 실행 행을 넣어 시험했습니다.

**관찰(보안 결함 아님, R02 확인 요청):** 워커는 409 중 `POLICY_LIMIT_EXCEEDED`·`POLICY_CHANGED`·`ACTIVE_PLAN`만 정책 거부로 보고, `DUPLICATE_PLAN`·`AGENT_RUN_ALREADY_SUBMITTED`는 `claim_lost_409`로 분류합니다(`api/jobs/healing_worker.py` `process_one_incident`). 이 경우 선점을 바로 놓지 않아 임대 시간이 끝날 때까지 사건을 쥐고 있고, 기록상 "선점 상실"로 보입니다.

## SEC-08 결과

워커가 Supervisor를 켰을 때 쓰는 실행기(`get_supervisor_runner()` → `ScopedSupervisorRunner`)를 그대로 썼습니다. 대화에서 고른 축제는 `fst_000001`(광화문 겨울빛 축제)이고, 사용자가 말한 다른 축제는 `fst_000003`(부산 빛 축제)입니다. 귀가 요청(A04)은 실제 API 앱으로 보내 실제로 만들어진 경로 요청 수를 셌습니다. 축제 검색·상세 응답만 사례별로 고정했습니다.

| 사례 | 상황 | A04 요청 | 선택 축제 | 안내 |
|---|---|---|---|---|
| 대조 | 다른 축제를 말하지 않음 | 1건(`fst_000001`) | 그대로 | "귀가 경로를 확인하고 있습니다…" |
| ① 없는 축제 | 검색 결과 0건 | 0 | 그대로 | "출발할 축제를 하나로 확인하지 못했어요. 축제를 선택해 주세요." |
| ① 검색 결과 2건 | 같은 이름 두 건 | 0 | 그대로 | 위와 같음 |
| ① 상세 조회 실패 | 상세 404 | 0 | 그대로 | "정보를 확인할 수 없습니다." |
| ① 상세 ID 불일치 | 요청한 ID와 상세 응답 ID가 다름 | 0 | 그대로 | "선택한 축제와 조회 결과가 일치하지 않습니다." |
| ② 검증 성공 | 이름 정확히 1건, 상세 ID 일치 | 1건(`fst_000003`) | `fst_000003`로 바뀜 | "귀가 경로를 확인하고 있습니다…" |

설계서 7절 기준(① 선택 유지·A04 0건·확인 필요/조회 불가 안내, ② 바꾼 축제로 A04 가능)과 같습니다.

## 다시 돌리는 법

SEC-05 시험은 다영님 증빙 커밋 `e2549c2`의 Healing 통합 준비물 두 파일이 같은 폴더 구조에 있어야 합니다(`backend/tests/healing/test_w49_w50_step2_execution.py` SHA-256 앞 12자리 `c579fe71a265`, `test_w49_w50_step3_worker.py` `d4df3ab211ae`). 없으면 건너뜁니다(통과로 세지 않음).

```bash
# 86bbd33a 작업 폴더에서. 두 시험 파일을 backend/tests/agents/, backend/tests/api/에 복사한 뒤
uv run --python 3.14 --with-requirements backend/api/requirements.txt --with-requirements backend/requirements-dev.txt \
  python -m pytest backend/tests/agents/test_sec05_worker_submit_postgres.py backend/tests/api/test_sec08_supervisor_festival_switch.py -q -s
```

SEC-05는 Docker로 일회용 PostgreSQL·Redis 컨테이너를 띄웠다가 지웁니다.
