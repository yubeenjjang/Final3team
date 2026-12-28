# Auto-Healing 자동 연동 잔여 개발 범위 점검 보고서 (3차 · 팀원 협의 반영본)

- **최초 점검 일시:** 2026-12-15 09:45 KST (`yubeen` `32715c3` · `main` `6d4f731` 기준)
- **2차 재점검 일시:** 2026-12-15 11:55 KST (`ohyun` `0782ccd`→`origin/main` `aa88150` 병합본 및 `dayoung` `8fe0ded`·`92f35c5`·`2bd7bc6`·`1fab1e19` 반영)
- **3차 협의 반영 일시:** 2026-12-15 12:15 KST (오현·유빈·다영 담당 경계 및 `033`~`035` 마이그레이션 점검 항목 반영)
- **3차 보완 반영 일시:** 2026-12-15 12:20 KST (A19 제출 필수 가드레일 강제, 토글 적용 직후 크래시·Redis/DB 불일치 복구 검증, 12/18 R2 우선·R6 후순위 범위 반영)
- **작업 제약 준수:** 소스코드·설정·DB 변경 0건, 공용 DB 접속·마이그레이션 적용·기존 기록 수정 0건, 브랜치 전환 없음, 기존 귀갓길 미커밋 작업(321항목) 보존, 외부 API 호출 0회, `commit`·`push`·`merge` 0회.

---

## 0. 요약 매트릭스 (구현 현황 · 팀원 협의 · 선행 의존성)

> **판정 구분:** `구현 완료 (main 반영)` / `구현 완료 (dayoung 미병합)` / `부분 구현` / `미구현 (선행 의존성)` / `검증·확인 필요`
> **해석 원칙:** **격리 DB 내부 함수 연결 시험(13건·96건 통과)**과 **실제 자동 복구 성공(자동 선점 → 워커 오케스트레이션 → 런타임 조치 적용 → 5분 지속 재검증·원복)**을 엄격히 구분하며, 협의된 미구현 항목(`claim_incident_for_agent`)은 구현 완료로 간주하지 않고 **선행 의존성**으로 분류한다.

| 영역 | 현재 판정 (12:15) | 소유·담당 합의 | 구현 완료 범위 vs 미구현·선행 의존성 | 근거 커밋·경로 |
|---|---|---|---|---|
| **Supervisor / A06 워커 분리** | **설계 확정 (`dayoung` 어댑터 구현, 미병합)** | **한다영** (`agents/`) | 사용자 대화용 `SupervisorAgent`/`assistant_worker.py`와 분리된 장애 전용 워커 준비 진입점 `prepare_healing_job()` 구현 완료 (`origin/main` 병합 대기) | `8fe0ded` `backend/agents/healing_worker_adapter.py` |
| **DB 원자적 사건 선점 (`claim_incident_for_agent`)** | **미구현 (핵심 선행 의존성)** | **권오현** (서버 함수) → **신유빈** (워커 호출만 수행) | **오현님 구현 예정:** `claim_incident_for_agent(worker_id)` — DB 기반 원자적 사건 선점, 중복 방지, 선점 만료·재선점, **만료된 선점자의 후속 제출 차단**. 유빈 워커에서 별도 Redis/자체 선점 락을 중복 구현하지 않음 | `backend/api/services/healing.py` (예정) |
| **`agent_runs` 저장 주체 및 인터페이스** | **구현 완료 (`origin/main` 반영)** | **권오현** (저장 API) / **신유빈** (워커 주입) | `healing.record_agent_run(record, *, agent_run_id=None)` 단일 INSERT 및 명시/암묵 재전송 멱등(`409 AGENT_RUN_CONFLICT`) 구현 완료. (선택 보강: `healing_model.py`의 토큰·모델 메타데이터 전달) | `ac2afdcd` `backend/api/services/healing.py`, `repositories/healing.py` |
| **Diagnosis 저장 및 재시도 중복 방지 계약** | **부분 구현 (`main` 1차 반영 + 다영·오현 추가 협의)** | **한다영 · 권오현** 공동 협의 | `prepare_diagnosis_record()`(`92f35c5`) + `record_diagnosis()`의 동일 `(incident_id, agent_run_id)` 재전송 멱등(`409 DIAGNOSIS_CONFLICT`) 구현됨. **추가 협의:** 워커 재시도·재선점 시 진단 행 중복 적재 방지 계약 최종 확정 필요 | `92f35c5` `backend/agents/diagnosis_record.py`, `ac2afdcd` `services/healing.py` |
| **A19 자동 제출 및 `agent_run_id`·선점권 검증** | **부분 구현 (`submit_agent_plan` `main` 반영 + 만료 선점자 차단 연계 예정)** | **권오현** (서버 게이트) / **신유빈** (워커 호출) | `healing.submit_agent_plan(...)` (`agent_run_id` 필수, 1실행=1계획 `409 AGENT_RUN_ALREADY_SUBMITTED`, `decided_by="recovery_agent"`) 구현 완료. **선행 연계:** `claim_incident_for_agent` 도입 시 **선점이 만료된 옛 워커의 후속 진단 저장·A19 제출 차단** 조건 연결 예정 | `ac2afdcd` `services/healing.py`, `0782ccd` `Docs/Step 2/API_설계문서.md` 5-7절 |
| **Agent ↔ Backend 격리 DB 계약 검증** | **격리 DB 함수 검증 완료 (13건 + 96건)** | **한다영 · 권오현 · 한태경** | 오현 일회용 PG 96건 + 다영 13건(`main` `aa88150` 재시험 `1fab1e19`) + 태경 13건 재현(`27d9741`). **고정 판단·합성 UUID·모의 정책 기준 예약(`reserved`) 생성까지의 검증이며 실제 자동 복구 성공 아님** | `2bd7bc6`, `1fab1e19`, `9ca25bac`, `27d9741` |
| **전용 Worker 오케스트레이션 및 실제 복구 정책·실행기·재검증·원복** | **미구현 (W50 잔여 범위)** | **신유빈** (`api/healing/`, `api/jobs/`, `real_routes.py`, `docker/`) | 전용 워커에서 **유효 선점권 + 진단 기록 존재·저장 성공**을 A19 자동 제출 필수 조건으로 강제(누락·실패 시 제출 금지) → `claim_reservation`·R2 우선 런타임 토글 적용(R6 후순위)·**토글 적용 직후 크래시/DB 기록 실패/Redis↔DB 불일치 재시작 복구 및 중복 적용 방지**·5분 재검증·악화 시 선(先)원복·사건 종료 연결 필요 | `backend/api/healing/policy.py`, `executor.py`, `validation.py`, `api/jobs/` |
| **DB 마이그레이션 `033`~`035` 정합성 및 `033` 체크섬 위험** | **일회용 DB 검증 완료 / 공용 DB 사전 확인 필수** | **권오현 · 신유빈 · 한태경** (공용 DB 담당 확인) | 오현님이 일회용 빈 DB에서 `001`~`035` 순차 적용을 검증함. 단, `033_rag_document_provenance.sql`은 커밋 이력(`c243f517` → `14e655bf` 개정)이 있어 **공용/VM DB에 구버전 `033`이 이미 적용돼 있을 경우 `migrate.py`가 체크섬 불일치로 즉시 중단**될 수 있음 (별도 확인 항목) | `backend/shared/db/migrate.py` L43~47, `Docs/Step 2/db/033`~`035` |

---

## 1. 기존 점검 대비 해결된 항목과 새로 확정된 팀 협의 경계

### 1.1 코드·격리 DB 수준에서 해결 완료된 항목
1. **`agent_runs` 단일 INSERT 및 재전송 영수증 계약 (`ohyun` `ac2afdcd` → `origin/main` `aa88150` 반영):**
   - `healing.record_agent_run(record, *, agent_run_id=None)` 구현 완료 (`trg_agent_runs_append_only` 준수, 비식별 메타데이터만 저장, `{incident_id, agent_name, agent_run_id, status}` 반환).
2. **워커 준비 진입점 `prepare_healing_job` 및 `diagnosis_record` 페이로드 생성 (`dayoung` `8fe0ded`, `92f35c5` — `origin/dayoung` `1fab1e19`, `main` 병합 대기):**
   - 모델 판단의 시작/종료 시각·상태(`ok`/`timeout`/`failed`/`schema_error`) 계측 후 `persist_run` 커밋이 성공해야만 `diagnosis_record`(`record_diagnosis` 인자 1:1 대응)와 `submission_candidate`를 반환하도록 fail-closed 구조 완성.
3. **워커 전용 A19 자동 제출 `submit_agent_plan` 분리 (`ohyun` `ac2afdcd`·`0782ccd` → `origin/main` 반영):**
   - 운영자 HTTP A19 라우터(`decided_by="rule_policy"`)와 분리된 내부 함수로 `agent_run_id`(`recovery` + `ok` + `ended_at`) 및 서비스 신원 `UUID`를 강제하고 1실행=1계획(`409 AGENT_RUN_ALREADY_SUBMITTED`)을 보장.
4. **격리 PostgreSQL(001~035) 함수 연결 검증 (`dayoung` `2bd7bc6`·`1fab1e19`, `ohyun` `9ca25bac`, `tk` `27d9741`):**
   - `prepare_healing_job` → `record_agent_run`(2행) → `record_diagnosis`(1행) → `submit_agent_plan`(계획 1행·예약 1행, `recovery_attempts=0`) 흐름 및 오류 차단 13건 통과 확인.

### 1.2 신규 팀원 협의로 확정된 책임 분리 (중복 구현 방지 원칙)
- **사건 선점(`claim_incident_for_agent(worker_id)`)은 오현님 서버 함수로 단일화 (미구현 · 선행 의존성):**
  - 유빈이 워커(`api/jobs/`)나 Redis에 별도 사건 선점 락(`incident:claim` 등)이나 독자적인 `open` 사건 조회 SQL을 중복 구현하지 않는다.
  - **오현님 담당 범위:** DB 기반 원자적 사건 선점, 동시 워커 중복 실행 방지, 워커 중단 시 선점 만료(lease/TTL) 및 타 워커 재선점 허용, **만료된 이전 선점자(stale worker)가 뒤늦게 깨어나 진단 저장이나 A19 제출을 시도할 때 서버에서 차단(fencing)**하는 계약까지 서버 함수(`services/healing.py` · `repositories/healing.py`)에서 일괄 보장한다.
  - **유빈 담당 범위:** 전용 Worker에서 `claim_incident_for_agent(worker_id)`를 호출해 선점된 사건을 받아 `prepare_healing_job` → `record_diagnosis` → `submit_agent_plan` 및 후속 복구 실행·재검증·원복 파이프라인만 연결한다.
- **진단 저장 재시도·중복 방지 세부 계약은 다영·오현 협의로 확정:**
  - 유빈 워커는 두 분이 확정한 `prepare_healing_job` ↔ `record_diagnosis` 호출 규약과 오류 코드를 그대로 소비하며, 워커 임의로 진단 본문을 변형하거나 우회 저장하지 않는다.

---

## 2. `claim_incident_for_agent` → `prepare_healing_job` → `record_diagnosis` → `submit_agent_plan` 계약 및 호출 순서

### 2.1 현재 구현된 함수 계약 (`aa88150` + `1fab1e19` 기준)
1. **`prepare_healing_job(incident_id, *, service, diagnosis_judge, recovery_judge, persist_run) -> dict`** (`backend/agents/healing_worker_adapter.py`)
   - `service.build_diagnosis_input(incident_id)` 및 `service.healing_service.allowed_actions(incident_id)` 조회 → Diagnosis/Recovery 판단 수행(Recovery 판단 직후 최신 A18 정책 재조회 검증) → 호출된 각 단계의 실행 기록을 `persist_run`(`healing.record_agent_run`)으로 커밋하고 영수증 검증 → `diagnosis_record`(`dict | None`)와 `submission_candidate`(`{"incident_id", "agent_run_id", "body"} | None`) 반환.
2. **`record_agent_run(record, *, agent_run_id=None) -> dict`** (`backend/api/services/healing.py`)
   - `incident_id`, `agent_name`(`diagnosis`|`recovery`), `status`(`ok`|`timeout`|`failed`|`schema_error`), 타임존 포함 `started_at`·`ended_at` 검증 후 단일 `INSERT`, `{incident_id, agent_name, agent_run_id, status}` 반환.
3. **`record_diagnosis(incident_id, *, verified_facts, hypotheses, unknowns, evidence_refs, affected_features=(), agent_run_id=None) -> str`** (`backend/api/services/healing.py`)
   - 동일 사건의 완료된(`status='ok'`, `ended_at IS NOT NULL`) `diagnosis` `agent_run_id` 및 감지 구간 `evidence_refs` 검증 후 `diag_…` 생성 및 사건 `open → diagnosing` 전이.
4. **`submit_agent_plan(incident_id, plan, *, agent_run_id, submitted_by, idempotency_key, request_id) -> dict`** (`backend/api/services/healing.py`)
   - 완료된 동일 사건 `recovery` `agent_run_id`(1실행=1계획), `submitted_by: UUID`, `idempotency_key: UUID`, 최신 A18 정책·예산·근거 검증 후 `decided_by="recovery_agent"`로 계획(`rp_…`) 및(`select` 시) 예약(`ra_…`, `status='reserved'`) 생성.

### 2.2 `claim_incident_for_agent(worker_id)` 연결 후 목표 워커 호출 순서

> **선행 의존성 주의:** 아래 0단계 `claim_incident_for_agent(worker_id)`와 후속 단계의 선점 소유권/펜싱 인자(`worker_id` 또는 `claim_token`/lease 검증 방식)는 **오현님 구현 완료 후 확정 시그니처에 맞춰 연결**한다.

```python
# [0단계: 선행 의존성 — 오현님 구현 예정]
# DB 원자적 사건 선점 (중복 방지 + 만료된 기존 선점 건 재선점)
claim = healing.claim_incident_for_agent(worker_id)
if claim is None:
    return False  # 처리할 미선점/재선점 대상 사건 없음

incident_id = claim["incident_id"]
# (오현님 함수 계약에 claim_token / lease_id 등이 포함될 경우 아래 저장·제출 단계에 함께 전달)

# [1단계: 다영님 워커 어댑터 호출 + 오현님 실행 기록 커밋]
job = prepare_healing_job(
    incident_id,
    service=healing,
    persist_run=healing.record_agent_run,   # 필요 시 worker_id/claim 컨텍스트 래핑
    diagnosis_judge=diagnosis_judge,
    recovery_judge=recovery_judge,
)

# [2단계: 진단 기록 존재 및 저장 성공 강제 — 누락 또는 저장 실패/선점 만료 시 A19 제출 절대 금지]
if not job.get("diagnosis_record"):
    return True  # 진단 기록이 없으면(누락·보류) A19 제출로 넘어가지 않고 즉시 종료

diag_id = healing.record_diagnosis(**job["diagnosis_record"])  # (+ 선점 유효성 검증 시그니처 반영, 예외/빈 ID 시 즉시 중단)
if not diag_id:
    return True

# [3단계: A19 자동 제출 — ① 유효한 사건 선점권 + ② 진단 저장 완료(diag_id 확보)가 모두 충족된 때만 호출]
if (candidate := job["submission_candidate"]) is not None:
    receipt = healing.submit_agent_plan(
        candidate["incident_id"],
        candidate["body"],
        agent_run_id=candidate["agent_run_id"],
        submitted_by=service_identity_uuid,
        idempotency_key=decision_key,
        request_id=request_id,
        # (+ 오현님 확정 시그니처에 따라 worker_id / claim 검증 연동 — 만료된 선점자는 서버에서도 이중 차단)
    )
```

---

## 3. 사건 선점·진단 저장·Agent 실행 기록·A19 제출의 재시도 및 중복 방지 계약

### 3.1 단계별 중복 방지·재시도·펜싱(Fencing) 구조

| 단계 | 상태 및 담당 | 현재 구현된 중복 방지 계약 | 추가 구현·협의 예정 계약 (선행 의존성) |
|---|---|---|---|
| **① 사건 선점 (`claim_incident_for_agent(worker_id)`)** | **미구현 · 선행 의존성** (오현 구현 예정) | 없음 | - DB 원자적 선점(`FOR UPDATE SKIP LOCKED` 등)으로 동시 워커 중복 선점 차단<br>- 워커 비정상 종료/지연 시 **선점 만료 시각 경과 후 재선점** 허용<br>- **만료된 선점자(stale worker)의 후속 쓰기 차단(fencing):** 선점이 다른 워커로 넘어갔거나 만료된 뒤 늦게 도착한 이전 워커의 제출을 서버가 거부 |
| **② Agent 실행 기록 (`record_agent_run`)** | **구현 완료** (`ac2afdcd`, `origin/main`) | - 명시 `agent_run_id` 또는 `(incident_id, agent_name, UTC started_at)` advisory lock 조회<br>- 5개 식별 필드 일치 시 기존 `ar_…` 영수증 반환, 불일치 시 `409 AGENT_RUN_CONFLICT` | 새 워커가 만료된 사건을 재선점해 모델을 새로 호출할 때는 새 `started_at`과 새 `ar_…`로 기존 실패/미완료 시도와 구분하여 기록 |
| **③ 진단 저장 (`record_diagnosis`)** | **1차 구현 (`ac2afdcd`) + 추가 협의 중** (다영·오현 협의) | - 사건 `FOR UPDATE` + 동일 `(incident_id, agent_run_id)` 재전송 시 전체 내용(`verified_facts`·`hypotheses`·`unknowns`·`affected_features`·`evidence_refs`) 일치하면 기존 `diag_…` 반환, 다르면 `409 DIAGNOSIS_CONFLICT` | **다영·오현 협의 포인트:**<br>1) 동일 선점 내 일시 오류 재시도 시 새 LLM 호출 없이 같은 `diagnosis_record`(`agent_run_id` 유지)로 재호출할지, 아니면 사건/선점 단위로 중복 진단 적재를 어떻게 제어할지 확정<br>2) 선점 만료 후 구 워커의 뒤늦은 `record_diagnosis` 차단 규칙 정합성 확인 |
| **④ A19 자동 제출 (`submit_agent_plan`)** | **1차 구현 (`ac2afdcd`) + 선점 펜싱 연계 예정** (오현) | - `idempotency_key` 동일 재전송 시 최초 영수증 반환 (다른 실행ID/주체/본문이면 `409 IDEMPOTENCY_CONFLICT`)<br>- 이미 제출된 `agent_run_id`를 다른 키로 재제출 시 `409 AGENT_RUN_ALREADY_SUBMITTED`<br>- 활성 예약/실행 존재 시 `409 DUPLICATE_PLAN` | **오현 연계 예정:** `claim_incident_for_agent(worker_id)`와 연동하여 **현재 유효한 사건 선점자(active lease holder)가 아닌 만료된 워커의 후속 A19 제출을 서버 단계에서 확정 차단** (예: 구 워커가 LLM 응답 지연을 겪는 사이 선점이 만료되고 새 워커가 재선점한 경우, 구 워커가 새 워커보다 먼저/나중에 `submit_agent_plan`을 호출해도 거부) |

---

## 4. 전용 Worker 구현에 필요한 잔여 개발 범위 (유빈 담당 · 중복 구현 배제)

오현님의 `claim_incident_for_agent(worker_id)`가 사건 선점·만료·펜싱을 전담하므로, 유빈이 구현할 전용 워커(`backend/api/jobs/healing_worker.py` 가칭)의 범위는 **순수 오케스트레이션과 복구 실행·재검증 루프**로 명확히 좁혀진다.

1. **워커 프로세스 식별자(`worker_id`) 및 설정 초기화:**
   - 기동 시 고유 `worker_id`(예: 호스트/컨테이너명 + ULID/PID) 생성 → `claim_incident_for_agent(worker_id)`에 일관되게 전달.
   - `AUTO_HEALING_ENABLED=true`(기본 `false`), `HEALING_SERVICE_IDENTITY_UUID`(서비스 신원 UUID), `HEALING_JUDGE_MODE`(`mock`/`rule`/`openai`) 환경변수 로드 및 검증.
2. **Loop 1 — 선점 사건 Agent 실행·진단·A19 제출 파이프라인 연결 (A19 제출 3대 필수 전제 강제):**
   - *자체 사건 선점 SQL이나 Redis 사건 락을 만들지 않고* `healing.claim_incident_for_agent(worker_id)`만 호출한다.
   - **워커 측 A19 자동 제출 필수 가드레일:** 워커는 아래 조건이 **모두** 충족된 경우에만 `submit_agent_plan`을 호출하며, 하나라도 빠지면 **A19 제출을 즉시 금지(중단)**한다:
     1. **유효한 사건 선점권 유지:** 현재 `worker_id`의 사건 선점이 만료되지 않았고 서버 펜싱 검증을 통과한 상태일 것(선점 만료 `409`/`403` 등 수신 시 재시도 없이 즉시 포기).
     2. **진단 기록 존재(`job["diagnosis_record"] is not None`) 및 DB 저장 성공(`diag_id` 커밋 확인):** `diagnosis_record`가 비어 있거나(누락), `record_diagnosis()` 호출에서 예외/오류가 발생한 경우 어떤 이유로도 `submit_agent_plan`을 호출하지 않는다(일시 DB 오류는 다영·오현 합의 규약에 따라 진단 저장이 먼저 성공한 뒤에만 다음 단계로 진행).
     3. **검증된 `submission_candidate` 및 완료된 Recovery `agent_run_id` 존재:** 결정론적 `decision_key`(`uuid5` 기반: 사건+`recovery_agent_run_id`)로 제출.
3. **Loop 2 — 예약 선점(`claim_reservation`) → 조치 적용 → 크래시/불일치 복구(Reconciliation) → 5분 재검증 → 원복/종료 연결:**
   - 예약된(`reserved`) 복구 시도를 `healing_service.claim_reservation(attempt_id)`로 선점 → 런타임 조치 토글(`attempt_id` 포함) 활성화 → `record_application` → 5분 재검증(`validation.py`) → `record_validation` / `record_rollback` → `close_incident` 수행.
   - **재시작 복구 및 중복 적용 방지(Reconciliation):** 워커 시작 시 및 주기 루프에서 `status = 'claimed'`(선점 후 미완료) 예약과 Redis 활성 토글 상태를 대조하여, 토글 적용 직후 워커 종료·`record_application` DB 실패·Redis↔DB 불일치를 안전하게 수렴시키고 동일/중복 조치가 두 번 적용되지 않도록 보장한다(6절 상세).
4. **Docker Compose 분리 기동 (`docker/compose/compose.yaml`, `.env.example`):**
   - 기존 `nol-backend`(또는 `nol-agents`) 이미지를 재사용하여 `nol-healing-worker` 서비스 추가(기존 A06 `nol-agent-worker`와 완전 분리, 기본 비활성 안전 플래그 유지).

---

## 5. 내부 서비스 인증 및 DB 권한 분리 방안

1. **A06 내부 인증과 완전 분리:**
   - `ASSISTANT_INTERNAL_API_TOKEN`은 `assistant_runs`(`run_kind='chat'`) 전용이므로 재사용하지 않는다.
   - 외부 HTTP `POST /api/v1/admin/incidents/{id}/recovery-plans`는 운영자(`operator`/`admin`) JWT 전용(`agent_run_id` 입력 불가, `decided_by="rule_policy"`)으로 유지하고, 자동 제출은 전용 워커의 내부 Python 호출(`submit_agent_plan`)로만 수행한다(`0782ccd` 반영 완료).
2. **서비스 신원(`submitted_by`) 및 컨테이너 권한 경계:**
   - `nol-healing-worker`에만 `HEALING_SERVICE_IDENTITY_UUID`와 `AUTO_HEALING_ENABLED`를 주입하고, 반대로 사용자 챗봇 `nol-agent-worker`에는 해당 설정과 복구 실행 루프를 두지 않는다.
   - DB 세션은 `store.transaction()`이 사용하는 `service_db_session()`(`noldaga_service`)을 사용하되, `035` SQL의 `recovery_plans.submitted_by`(`UUID`, `users` FK 없음)에 고정 서비스 신원 UUID를 기록하여 운영자 개인 계정 UUID와 감사 로그상 명확히 구분한다.

---

## 6. 실제 복구 정책·실행기·재검증·원복 구현 범위 (유빈 담당 W50)

1. **W49 `upstream_status` 보완 및 실효 `RecoveryPolicy` 구현 (`backend/api/healing/metrics.py`, `policy.py`) — R2 우선 · R6 후순위 단계화:**
   - 현재 W49 `detect()`가 고정 `"unknown"`으로 저장하는 `upstream_status`를 관측 창 `upstream_p95_ms`/공급원 상태 기준으로 `"normal"` / `"degraded"` / `"unknown"`으로 판정(또는 정책 평가 시 연결 지표로 확인).
   - `MockA2Policy`(`injected_test=True` + `unique_keys` 시뮬레이션 전용)를 넘어 실제 W49 감지 사건과 W106/W51 부하 시험 모두에서 W48 전제 조건(표본 ≥ 30, 30초 지속, 활성 조치 < 1, 남은 시도 예산 > 0, 외부 공급원 정상)을 평가하는 `policy.py`를 구현한다.
   - **12/18 우선순위 구분:** 12/18 최소 통합 목표에서는 대표 시나리오인 **R2(`bounded_queue_adjust`, 내부 트래픽 과부하 큐·동시성 제어 복구) 완주를 최우선으로 구현·검증**하고, R6(`safe_degrade`, 2차 안전 축소 전환)는 정책 스키마 호환성은 유지하되 런타임 전환·연속 다중 조치 검증에서 **후순위(여유 공수 또는 12/18 이후 확장)**로 분류해 일정 리스크를 줄인다.
2. **`RealRouteService` 연동 런타임 조치 실행기 및 크래시/불일치 복구 (`backend/api/healing/executor.py`, `api/services/real_routes.py`):**
   - 기존 `api/healing/executor.py`의 로컬 시연용 24요청 가상 벤치마크(`HEALING_LAB`)는 보존하되, 실제 API 프로세스(`nol-api`)와 워커(`nol-healing-worker`)가 공유하는 **Redis 런타임 조치 상태 키**(예: `w50:active_action`에 **`attempt_id`, `incident_id`, `action`, `enabled_at`, `expires_at`을 함께 기록**하고 TTL = `max_minutes` 안전 만료 부여)를 통해 `RealRouteService`의 동시 실행 세마포어/대기열 제한(R2 우선)을 켜고 끈다.
   - **장애·크래시·Redis↔DB 불일치 복구 및 중복 적용 방지 계약:**
     - **Case A (토글을 켜기 전 워커 종료/실패):** DB 예약이 `claimed`이고 Redis에 해당 `attempt_id` 활성 기록이 없음을 확인하면 새 토글을 중복 생성하지 않고 `record_application_failure(attempt_id, failed_at=...)`로 정리하거나 동일 선점 복구 절차에 따라 단 1회만 처리한다.
     - **Case B (Redis 토글 적용 직후 워커 종료 또는 `record_application` DB 기록 실패):** 재시작/복구 루프가 `get_reservation(attempt_id)`(`status='claimed'`, `action_enabled_at IS NULL`)와 Redis의 동일 `attempt_id`·`enabled_at` 기록을 대조해, **토글을 다시 켜지 않고(중복 적용 방지) 누락된 `record_application(attempt_id, enabled_at=...)`만 멱등하게 보충 기록**한다(`record_application`은 이미 같은 `attempt_id` 재호출 시 기존 시도 행을 반환).
     - **Case C (Redis 유실/재시작 vs DB 불일치):** DB에는 활성 시도(`recovery_attempts.action_disabled_at IS NULL`)가 있으나 Redis 키가 사라진 경우(또는 반대로 DB에서는 이미 `disabled`/`closed`/`cancelled`인데 Redis에 고아 토글 키가 남은 경우), **DB를 단일 진실 공급원(Source of Truth)으로 삼아** 고아 Redis 토글은 즉시 제거하고, 활성 시도 중 Redis 유실 건은 남은 유효 시간(`expires_at`) 내에서만 동일 `attempt_id`로 복원하거나 원복(`record_rollback`) 기록과 일치시켜 유령 조치가 남지 않게 한다.
3. **5분 지속 재검증 및 선(先)원복·사건 종료 (`backend/api/healing/validation.py`):**
   - 적용 시각 이후 10초 `route_query_metrics`를 추적하여 W48 기준(5분 지속 p95 ≤ 임계값 및 유효 완료율·거절률 비악화)을 판정한다.
   - **원복 순서 불변식 (`008` DB 트리거 제약):** 악화(`worse`) 또는 시간 만료 미회복(`no_effect`/`time_limit`) 시 반드시 **① Redis 런타임 토글 해제 → ② `record_rollback(attempt_id, disabled_at=..., reason=...)` 먼저 기록 → ③ `record_validation(...)` 기록** 순서를 지킨 뒤, 예산 소진/회복 확정 시 `close_incident(...)`로 사건을 닫는다.

---

## 7. DB 마이그레이션 `033`~`035` 적용 및 `033` 체크섬 불일치 사전 확인 항목 (중요)

> **엄수 사항:** 본 점검에서는 공용 DB에 접속하거나 마이그레이션을 실행하거나 `migration_meta.schema_migrations` 등 기존 기록을 절대 수정하지 않았다. 아래는 통합·배포 전환 전 담당자(오현·유빈·태경)가 반드시 확인해야 할 별도 점검 항목이다.

1. **일회용 DB 순차 적용 검증 현황 (`구현·단위 검증 완료`):**
   - 오현님이 깨끗한 일회용 PostgreSQL 17(`pgvector:pg17`) 컨테이너에서 `python -m backend.shared.db.migrate`로 `001`~`035`(`033_rag_document_provenance.sql` → `034_festival_bingo.sql` → `035_recovery_reservations.sql`) 순차 적용 및 35개 해시 일치를 검증 완료했다(`9ca25bac`, `A15-A19_AutoHealing_1차_검증기록`).
2. **공용 DB / 강사님 VM DB에서의 `033` 기존 적용 여부 및 체크섬 불일치 위험 (`별도 확인 필요`):**
   - **원인 코드 근거 (`backend/shared/db/migrate.py` L43~47):**
     실행기는 새 마이그레이션(`034`, `035`)을 적용하기 전에 **`migration_meta.schema_migrations`에 이미 기록된 모든 버전의 `(filename, sha256 checksum)`을 현재 디스크의 SQL 파일과 전수 대조**하며, 하나라도 다르면 `RuntimeError("적용 이력과 SQL 파일이 다릅니다: 033")`을 발생시키고 **즉시 전체 실행을 중단**한다(`AGENTS.md` 6절 규칙과 동일).
   - **이력상 위험 요인:** 로컬 Git 로그 확인 결과 `Docs/Step 2/db/033_rag_document_provenance.sql`은 최초 커밋(`c243f517`, `feat: reserve 033 RAG provenance migration`) 이후 개정 커밋(`14e655bf`, `test(db): validate revised RAG provenance migration`)이 존재한다(또한 CRLF/LF 줄바꿈 차이가 있으면 `path.read_bytes()` SHA-256 해시가 달라짐).
   - **사전 확인 절차 (추후 담당자 합의 후 읽기 전용으로만 먼저 확인):**
     1. 공용/VM DB의 `migration_meta.schema_migrations`에서 `version >= 32` 적용 목록과 저장된 `033`의 `checksum` 값을 **읽기 전용(`SELECT`)**으로 먼저 조회한다(임의 `UPDATE`/`DELETE` 금지).
     2. 현재 `main`의 `033_rag_document_provenance.sql` SHA-256 해시와 비교하여:
        - 아직 `032`까지만 적용되어 있다면: `033` → `034` → `035` 순차 정상 적용 가능(단, 기존 데이터와 `033`~`035` 제약 충돌 여부 사전 백업 후 점검).
        - 구버전 `033`이 이미 적용되어 체크섬이 불일치한다면: **`033` 파일을 덮어쓰거나 공용 DB 메타 테이블을 임의 수정하지 말고**, 인프라·DB 담당(유빈·오현·태경)이 기존 적용본과의 스키마 차이를 대조해 후속 번호(`036_...`) 보정 또는 팀 공식 절차를 합의한 뒤 진행해야 한다.

---

## 8. 담당별 잔여 작업 및 선행 의존성 총괄표 (중복 제거 완료)

| 담당 | 고유 담당 작업 (타 팀원과 중복 없음) | 선행 의존성 | 후속 인계 대상 |
|---|---|---|---|
| **권오현** (백엔드 API·DB 계약) | 1. **[선행 P0] `claim_incident_for_agent(worker_id)` 구현:** DB 원자적 사건 선점, 중복 선점 방지, 선점 만료·재선점, **만료된 선점자의 후속 진단 저장·A19 제출 차단(fencing)**<br>2. **[선행 P0] 다영님과 `record_diagnosis` 재시도·중복 방지 세부 계약 확정** (재시도·재선점 시 중복 행 방지 및 오류 코드 고정)<br>3. **[P0] 실행 루프용 미처리 예약(`reserved`/`claimed`) 조회 인터페이스 제공**<br>4. **[확인] 공용 DB `033` 적용 여부·체크섬 사전 읽기 점검 (유빈과 공동)** | `origin/main` `aa88150`(`record_agent_run`, `submit_agent_plan`) 기반 위에서 바로 착수 가능 | **신유빈** (`healing_worker.py`에서 호출), **한다영** (어댑터 재시도 경계), **한태경** (경합·만료 펜싱 시험) |
| **한다영** (Agent·어댑터) | 1. **[선행 P0] `origin/dayoung`(`1fab1e19`) → `main` 병합 요청:** `prepare_healing_job`, `prepare_diagnosis_record`, 격리 DB 시험 13건 반영<br>2. **[선행 P0] 오현님과 진단 저장 재시도·중복 방지 계약 협의** (워커 재시도 시 `prepare_healing_job` 재호출 vs `diagnosis_record` 재전송 경계 확정)<br>3. **[P1·선택] 실제 OpenAI 호출 시 `healing_model.py`의 `model`·`tokens_in`·`tokens_out` 메타데이터를 `record_agent_run` 입력에 연결 및 B1 폴백 조건 정리** | `origin/main` `aa88150`과의 병합 호환성은 이미 `f462a23`·`1fab1e19`에서 13건 통과로 확인됨 | **신유빈** (`main` 병합본 기반 워커 연결), **권오현** (진단 재시도 계약) |
| **신유빈** (감지·정책·실행·전용 워커·인프라) | 1. **진행 중인 귀갓길 혼잡 적음 추천(12/17 목표) 작업 보존·커밋 분리 후 최신 `main` 반영**<br>2. **[P0] W49 `upstream_status` 판정 보완 + `api/healing/policy.py` 실효 복구 정책 구현** (`MockA2Policy` 한계 해소, **12/18 목표는 R2 우선 · R6 후순위**)<br>3. **[P0] `RealRouteService` 연동 Redis 공유 R2(`bounded_queue_adjust`) 우선 런타임 토글 + `executor.py`(토글 적용 직후 크래시/DB 실패/Redis↔DB 불일치 복구 및 중복 적용 방지 포함)·`validation.py`(5분 재검증·악화 시 선원복·`close_incident`) 구현** (R6 런타임 전환은 후순위)<br>4. **[P0] 전용 Worker(`api/jobs/healing_worker.py`) 및 Compose(`AUTO_HEALING_ENABLED=false`, `HEALING_SERVICE_IDENTITY_UUID`) 연결** — *사건 선점은 오현님 `claim_incident_for_agent(worker_id)`만 호출하고, 유효 선점권 + 진단 기록 존재·저장 성공 시에만 A19 제출 강제(누락/실패 시 제출 금지)*<br>5. **[확인] 공용/VM DB `033`~`035` 적용 전 체크섬·백업 점검 (오현과 공동)** | - 2·3번(정책·Redis R2 런타임 토글·불일치 복구·재검증 로직)은 선행 대기 없이 독립 설계·구현 가능<br>- **4번 워커 최종 결합은 ① 다영 `1fab1e19` `main` 병합 + ② 오현 `claim_incident_for_agent(worker_id)` 및 진단 재시도 계약 완료에 의존** | **한태경** (W51 통합·부하·펜싱·크래시 복구 검증), **정예진** (관리자 타임라인 W84) |
| **한태경** (QA·보안·부하 검증) | 1. **전용 워커 통합본 기반 MA-02~04 · HEAL-TC-04~08 검증:** 동시 워커 사건 단일 선점, 선점 만료 후 구 워커 제출 차단, **진단 누락/저장 실패 시 A19 제출 0건**, **토글 적용 직후 워커 종료·DB 기록 실패·Redis↔DB 상태 불일치 시 재시작 복구 및 중복 적용 0건(`recovery_attempts=1`)**, 악화 시 즉시 원복<br>2. **W106 부하 도구 연동 R2 중심 B0/B1/A1 동일 조건 비교 시험(W51) 및 W54/W55 최종 검증** | 오현 선점 함수 + 다영 어댑터 병합 + 유빈 전용 워커·런타임 토글 통합 완료 후 실행 | **전체 팀** (12/18 M07: W52·W55 제출 근거) |

---

## 9. 12/18 산출물(M07) 제출 전 최소 통합 검증 가능 범위 및 실행 순서

```mermaid
flowchart TD
    P0["병렬 선행 A: 귀갓길 혼잡 적음 추천 완성·분리 (유빈, ~12/17)"] --> M1
    P1["병렬 선행 B: dayoung 1fab1e19 main 병합 + 다영·오현 진단 재시도 계약 확정"] --> M1
    P2["병렬 선행 C: 오현 claim_incident_for_agent(worker_id) 구현<br/>(DB 원자적 선점 · 만료 재선점 · 만료 선점자 후속 제출 차단)"] --> M1
    P3["병렬 선행 D: 유빈 W49 upstream_status + policy.py + RealRouteService R2 우선 토글·재검증기 (R6 후순위)"] --> M1
    M1["통합 단계: 유빈 전용 Healing Worker 결합<br/>claim_incident_for_agent → prepare_healing_job → 진단 존재·저장 성공 강제(실패/누락 시 제출 금지) → submit_agent_plan<br/>→ claim_reservation → R2 런타임 토글 적용(크래시/Redis↔DB 불일치 복구) → 5분 재검증/선원복 → close_incident"] --> V1
    V1["12/18(M07) 최소 필수 통합 검증 — R2 트래픽 과부하 시나리오 완주 우선 (외부 API 0회)<br/>1) 단일 inc_ 사건 자동 감지→선점→진단 저장→예약→실제 R2 토글 적용(attempts=1)→회복/선원복 종료<br/>2) 진단 누락·실패 시 A19 제출 0건 & 동시 워커 중복 선점 0건 & 선점 만료 구 워커 후속 제출 차단<br/>3) 토글 적용 직후 워커 종료·DB 기록 실패·Redis↔DB 불일치 주입 시 재시작 복구 및 중복 적용 0건<br/>4) 동일 R2 과부하·seed 기준 B0 / B1 / A1(제한 횟수) 유효 완료율·p95·MTTR 비교표 확보 (R6는 후순위)"]
    DB["별도 배포 게이트 (공용 DB 무접속 원칙 유지 후 사전 점검)<br/>공용/VM DB의 033 기존 적용 여부 및 SHA-256 체크섬 일치 읽기 확인 → 033~035 안전 적용 계획 확정"] -.-> V1
```

### 12/18 제출 기준 검증 경계 및 우선순위 요약
- **격리 DB 계약 검증(현재 확보):** `prepare_healing_job` → `record_agent_run` → `record_diagnosis` → `submit_agent_plan` 예약(`reserved`) 1건 생성 및 무효 ID 차단(13건·96건). **자동 복구 완료로 표기하지 않음.**
- **12/18 최소 통합 목표 우선순위 (R2 완주 우선 · R6 후순위):**
  - 12/17 귀갓길 혼잡 적음 마감과 12/18 M07(W52·W55) 제출 일정을 고려해, **대표 시나리오인 R2(`bounded_queue_adjust`, 내부 트래픽 과부하 큐·동시성 제어 복구) 종단 완주와 B0/B1/A1 비교 증빙 확보를 최우선 목표**로 고정한다.
  - **R6(`safe_degrade`)는 후순위**로 분류하여, R2 종단 검증·크래시 복구 검증이 모두 안정화된 뒤 여유 공수가 있을 때만 추가하거나 12/18 이후(W69·최종 통합) 확장 범위로 명시한다.
- **필수 안전·내결함성 검증 항목 (W51·W54·W55 연계):**
  1. **A19 제출 전제 강제:** 진단 기록 누락·`record_diagnosis` 실패·사건 선점권 만료 시 `submit_agent_plan` 호출 및 예약 생성 **0건** 확인.
  2. **실행기 크래시·상태 불일치 복구:** R2 Redis 토글 적용 직후 워커 강제 종료, `record_application` DB 기록 실패, Redis 재시작/유실 또는 고아 토글(Redis↔DB 불일치) 주입 시 재시작 복구 루프가 **중복 토글 적용 없이 `recovery_attempts=1`과 DB 진실 상태를 수렴**시키는지 확인.
  3. **회복 및 선원복 완주:** 실제 `RealRouteService` R2 토글 적용 상태에서 회복(`normal_recovered`) 및 악화 주입 시 선(先)`record_rollback` → `record_validation(worse)` → `close_incident(unresolved)` 완주 확인.
- **공용 DB 마이그레이션 주의:** 공용/VM 배포 전환은 일회용 Docker 통합 검증과 분리하며, 반드시 `033` 기존 적용 여부와 `migration_meta.schema_migrations` 체크섬 대조를 먼저 확인한 뒤 진행한다.
