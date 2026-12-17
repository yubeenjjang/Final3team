# Auto-Healing STEP 1~4 독립 교차 검증 (Codex, 2026-12-16)

## 범위와 결론

- 대상: 기존 `yubeen-healing` worktree, HEAD `0123b745519e48fcae555fd3103e6bf58abd8303`. 기준 로컬 `origin/main`은 `edcda31a922ed0b8c8620a11ad8921de360edebf`이며 merge-base가 같다. 원격 최신성은 fetch 없이 확인할 수 없었다.
- 미추적 `W49_W50_WINDOW_ALIGNMENT_ANALYSIS_AND_CROSSCHECK_2026-12-16.md`는 읽기만 했고 보존했다. 제품 코드, 정책, 브랜치, DB는 변경하지 않았다.
- 판정: **STEP 5는 결함 수정과 재검증을 위한 작업으로만 진입 가능. 현재 상태의 main 병합은 보류.** 5분 정상 회복 경로가 실제 정렬 창에서 성립하지 않으며, 운영 진입점이 고정 규칙 판단기이다.

## 직접 확인한 결과

| 확인 | 결과 | 한계 |
|---|---|---|
| `pytest backend/tests/healing -q -rs` | 18 passed, 16 skipped | 이 세션의 Docker 엔진 권한 거부로 격리 Redis/PG 시험 전부 skip. 이전 기록의 34/34를 재현한 결과가 아님 |
| Agent adapter/flow 및 claim 시험 | 30 passed, 8 skipped, 5 subtests passed | claim의 DB 시험은 `TEST_DB_URL` 부재로 skip |
| `git diff --check origin/main...HEAD` | 오류 없음 | 로컬 origin/main 기준 |
| `docker compose config --services` | 환경 변수 부족으로 렌더링 불가 | 실제 Compose 기동·권한·인증 재검증 불가 |
| STEP 4 실측 문서 | `299.36s` 관측, `closed/unresolved`, Redis 토글 해제 기록 | 원시 컨테이너 로그·DB 덤프가 없어 독립 재측정 불가. 정상 회복 성공 증빙이 아님 |

## 실제 결함

### D1 · 높음 · 5분 정상 복귀가 정렬 창에서 만료보다 늦음

- 위치: `backend/api/healing/r2_execution.py:454-463`, `backend/api/healing/validation.py:391-398, 513-546`, `backend/api/healing/r2_runtime.py:446-452`.
- 재현 근거: 실측 `enabled_at=03:59:25.796649`, 첫 완전한 창은 `03:59:30`, 30번째 창 종료는 `04:04:30`. 조치와 평가 예산은 `04:04:25.796649`에 만료한다. 실측 결과도 `time_limit` → `unresolved`다. 활성화가 10초 경계에서 정확히 일치하지 않으면 30개 완전 창은 300초 상한 안에 들어오지 않는다.
- 권장: W48의 `max_minutes=5`가 **조치 집행의 절대 상한**인지, **재검증 관측의 기준**인지 계약을 먼저 확정한다. 제안된 방안 B는 현재 `enable_r2_toggle`의 `expires_at <= enabled_at + max_minutes` 검사와 충돌하며, 집행 시간을 310~320초로 늘리므로 `max_minutes=5`를 문자 그대로 보존하지 않는다. 별도 관측 유예를 둘 경우 만료 뒤의 창을 정상 복구 증거로 인정할 근거와 토글 해제/DB 만료 시각을 함께 정의하고 경계 시각 시험·실제 300초 이상 시험을 다시 수행한다.

### D2 · 높음 · 운영 워커가 실제 Agent 판단 경로를 호출하지 않음

- 위치: `backend/api/jobs/healing_worker.py:750-795`, `docker/compose/compose.yaml:212-224`.
- 재현 근거: 진입점 `run_worker_forever`가 `_default_offline_judges()`를 무조건 사용한다. Compose에 이를 바꾸는 선택값도 없다. `prepare_healing_job`과 A19 제출 연결 자체는 존재하지만, 운영 컨테이너의 판단은 하드코딩된 `capacity`/`bounded_queue_adjust`다.
- 권장: 서비스 의도에 맞는 Agent 판단기를 명시적으로 연결하거나, 규칙 기반 판단을 공식 운영 정책으로 승인해 문서/표시/시험 범위를 바로잡는다. 승인 전에는 “실제 Agent 연결 완료”로 판정하지 않는다.

### D3 · 중간 · Redis와 워커가 함께 유실되면 A19 재시도 체크포인트가 사라짐

- 위치: `backend/api/jobs/healing_worker.py:155-180, 555-614, 658-678`, `docker/compose/compose.yaml:54-58`.
- 재현 근거: 체크포인트는 Redis와 프로세스 메모리에만 있고 Redis는 영속화가 꺼져 있다. A19 요청이 서버에서 커밋되고 응답이 유실된 뒤 Redis FLUSHDB와 워커 재시작이 겹치면 기존 `agent_run_id`/본문/키를 복원할 경로가 없다. 새 모델 실행과 새 키로 재제출할 수 있어, HW-06의 Redis 보존 조건과 다르다.
- 권장: DB의 저장된 `agent_runs`·계획/예약을 조회해 재사용하거나, 제출 의도와 멱등 키를 DB에 지속 기록한다. 응답 유실+Redis 유실+프로세스 재시작 결합 시험을 추가한다.

## 잠재적 위험 및 증빙 공백

- **R1 · 중간 · Case C 복원 범위:** `backend/api/jobs/healing_worker.py:386-438`은 Redis 키가 없을 때 DB의 활성 시도 최신 한 건만 복원한다. 활성 시도 복수나 오래된 미종료 시도, 재기동 뒤 Redis 재유실을 포함한 다중 워커 정합성 시험이 필요하다. 단일 토글 정책상 복수 활성은 원래 금지되어야 하므로 현재는 실제 결함으로 단정하지 않는다.
- **R2 · 중간 · 공용 HTTP 정책 불일치:** `backend/api/services/healing.py:695`의 기본 객체는 `MockA2Policy`이고 전용 워커만 W48 facade를 쓴다. A18/A19의 동일 정책 계약과 운영자 화면의 판정 불일치 가능성이 있다. 권오현 담당 파일 변경 협의 후 같은 사건에 대한 HTTP/워커 판정을 비교해야 한다.
- **R3 · 중간 · HW-01~08 증빙 수준:** STEP 4 기록의 HW-01~08은 여러 테스트/과거 결과를 합친 표다. HW-05~07 일부는 전용 워커 연속 시험 또는 HTTP 경유가 아니다. 이번 환경에서는 DB/Redis 컨테이너가 막혀 직접 재실행할 수 없었다. 실측 문서의 컨테이너 시험은 독립 Compose 전체 스택이 아니라 별도 `nol-agents` 컨테이너였다.
- **R4 · 중간 · 통합/회귀:** 로컬 origin/main과 병합점은 같고 diff 검사 오류는 없다. 그러나 원격 최신 origin/main 여부와 전체 기존 API/화면 회귀는 확인하지 못했다. 병합 직전 fetch 후 변경 범위 대조, 격리 DB의 healing API/Agent 시험, 전체 API 회귀, 실제 Compose 기동을 재수행해야 한다.

## 확인된 안전 경로

- W48 정책은 내부 경로 과부하, 유효 표본, 30초 지속, upstream 정상 근거를 검사하고 R1/R6 등 미구현 조치를 거부한다 (`policy.py:128-234`).
- 사건 선점·갱신·만료와 409 감지, 타 선점 해제 방지 로직이 있으며 (`healing_worker.py:190-299, 470-548`), 직접 실행 가능한 단위 시험은 통과했다. DB 경합 시험은 이번 환경에서 미검증이다.
- Redis Lua/ZSET 기반 R2 슬롯과 로컬 장애 시 보호 경로가 있다 (`r2_runtime.py`). 다중 프로세스 시험은 이번 환경에서 skip되었다.
- 원복 경로는 토글 해제 → 원복 기록 → 검증 기록 → 사건 종료 순서다 (`r2_execution.py:514-568`). 실제 실측도 `unresolved` 종료와 토글 해제를 보고한다. 정상 종료 경로의 실제 시간 증빙은 없다.
- Compose는 worker에 앱 DB 환경을 주고 관리자 비밀번호를 명시적으로 전달하지 않으며 Redis 포트를 외부에 게시하지 않는다 (`compose.yaml:212-230`). 전체 설정 렌더링과 컨테이너 실행은 미검증이다.

## main 병합 전 필수 사항

1. D1의 5분 집행 상한/관측 창 계약을 확정하고 코드·정책·DB/Redis 만료 시각을 일치시킨 뒤 정렬 경계 및 실제 5분 정상 종료를 입증한다.
2. D2의 판단기 운영 경로를 결정하고 실제 연결 또는 공식 규칙 기반 운영으로 명세를 확정한다.
3. D3 결합 장애의 중복 제출 가능성을 막고 해당 시험을 추가한다.
4. 격리 PG/Redis 및 전체 Compose를 실행해 HW-01~08, Case C, 다중 워커, SIGTERM, 정상/실패 원복, 기존 API 회귀를 재검증한다. 로컬 `origin/main` 최신성을 확인한 뒤 통합 차이를 다시 검토한다.
