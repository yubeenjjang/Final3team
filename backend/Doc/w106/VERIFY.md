# W106 귀가 경로 부하·장애 재현 — 최소판 결과 (2026-12-14)

이 폴더는 W106 도구(`backend/tests/load/w106_route_fault_probe.py`)를 처음 돌린 결과다. Diagnosis 연결 시험에 쓸 **정상/장애 관측값 1세트**를 먼저 공유하려고 만들었다.

## 무엇을 했나

- 실제 귀가 경로 API 코드(접수·중복 병합·캐시·한도)를 프로세스 안에서 띄우고, 공급원만 시험용으로 바꿨다. 외부 API(TMAP·카카오)와 DB 저장은 쓰지 않았다. 방식은 W96 측정기를 따른다.
- 정상 30초 → 장애 주입 30초 → 주입 종료 30초. 초당 4건을 응답을 기다리지 않고 일정 간격으로 보냈다(단계마다 120건, 30초 창마다 30건 이상: POLICY-v1 3절).
- 장애 종류
  - `upstream_delay`: 시험용 공급원 응답을 2초 늦춤
  - `internal_delay`: 서버 안쪽 단계(축제 통제 정보 조회)를 2초 늦춤
- 기준 코드: `main` `7931099`, 비교군 B0(감지·기록만, 조치 없음), seed 4801, `unique_keys`, cold.

## 결과

| 파일 | 부하 시험 ID | 정상 p95 | 장애 중 p95 | 오른 지표 | 실패 |
|---|---|---|---|---|---|
| `RESULT-2026-12-14-upstream_delay.json` | `sim_NC4MIPYOH27WPYKCRYLA` | 약 60ms | 약 2,060ms | `upstream_p95_ms` 55→2,055ms, `internal_p95_ms`는 그대로 | 0 |
| `RESULT-2026-12-14-internal_delay.json` | `sim_G4FH39LTLJSUNKWPRWLY` | 약 61ms | 약 4,070ms | `internal_p95_ms` 6→4,016ms, `upstream_p95_ms`는 그대로 | 0 |

두 장애가 서로 다른 지표에만 나타나므로, Diagnosis가 내부 병목과 외부 공급원 문제를 나누는 입력으로 쓸 수 있다.

### 시간 초과·완료율 저하 사례 (다영님 요청으로 추가)

장애 구간에서 공급원 호출의 30%만 12초 늦췄다(`--fault-delay-s 12 --fault-ratio 0.3`). 늦어진 요청은 10초 완료 한도를 넘겨 시간 초과가 된다.

| 파일 | 부하 시험 ID | 정상 | 장애 구간 | 주입 종료 |
|---|---|---|---|---|
| `RESULT-2026-12-14-upstream_timeout.json` | `sim_BR0W9J2YCJAP8WTECX2O` | 120건, 유효 완료율 1.0 | 120건, 유효 84 · 시간 초과 36 → 유효 완료율 0.70, 오류율 0.30 | 120건, 유효 완료율 1.0 |

- 장애 구간의 10초 창 세 개는 시간 초과가 각각 12·10·14건이다. `upstream_p95_ms`는 약 12,055ms다.
- `p95_ms`는 **유효 완료만** 계산해서 약 62ms 그대로다. 느려진 요청은 시간 초과 칸에 잡힌다.
- 시간 초과 요청은 측정기가 10초에 기다림을 멈춘 시점의 상태가 `processing`이다.
- 지연을 받을 호출은 seed로 정해지는 추첨이라, 같은 seed면 같은 비율이 나온다.

### 전면 장애 사례 (다영님 요청으로 추가)

장애 구간에서 공급원 호출 **전부**를 12초 늦췄다(`--fault-delay-s 12 --fault-ratio 1.0`).

| 파일 | 부하 시험 ID | 정상 | 장애 구간 | 주입 종료 |
|---|---|---|---|---|
| `RESULT-2026-12-14-upstream_outage.json` | `sim_Y00VODEIZ90F848WLS6O` | 120건, 유효 완료율 1.0 | 120건, 유효 11 · 시간 초과 109 → 유효 완료율 0.09 | 120건, 유효 완료율 1.0 |

- 장애 구간 첫 두 창은 유효 완료가 0건이라 `p95_ms`·`internal_p95_ms`가 `null`(미측정)이다. 0이 아니다.
- **주입을 끈 뒤에도 지연이 남았다.** 장애 구간 세 번째 창에서 유효 완료 11건의 p95가 약 9.9초였고, 주입 종료 첫 창의 p95도 약 6.7초였다. 두 창 모두 공급원은 정상(약 55ms)이었다.
  - 원인: 공급원 호출과 서버의 다른 단계(통제 정보 조회, 저장, 결과 조회)가 **같은 기본 작업 스레드 묶음**(`asyncio.to_thread`)을 쓴다. 이 컴퓨터에서 그 수는 19개다. 12초짜리 호출이 스레드를 다 붙잡으면 관계없는 단계도 줄을 선다. 실제로 54~55초에 제출된 요청들이 67.2초에 한꺼번에 끝났다.
  - 그래서 공급원 장애가 `internal_p95_ms` 상승으로 보일 수 있다. Diagnosis가 이 경우를 내부 병목으로 잘못 나눌 위험이 있다.
  - 주의: 실제 TMAP 연결의 HTTP 시간 한도는 5초(`api/providers/tmap.py`)다. 시험용 공급원은 이 한도 없이 12초를 기다리므로, 이 번짐은 실제보다 크게 나왔을 수 있다. 실제 공급원이 5초에 끊길 때의 모습(오류·대체 공급원 전환)은 이 도구가 아직 재현하지 않는다.
- 장애 주입은 호출이 **시작될 때**의 단계를 따른다. 장애 구간에 줄을 섰다가 주입 종료 뒤에 시작된 호출은 늦춰지지 않는다.

## 파일 구조

- `manifest`: 시험 ID, 비교군, 시나리오, seed, 속도, 단계 길이, 장애 종류·크기·비율, 코드 커밋, 한계
  - `client_inflight_peak`: **측정기**가 동시에 기다린 최대 요청 수
  - `server_settings`: **서버** 쪽 설정. 분당 요청 한도(측정용 100,000, 기본 10), 동기 대기 3초, 요청 한도 10초, 공급원 호출 한도 12초. 경로 서비스에는 동시 처리 수를 제한하는 설정이 따로 없다. 공급원 호출은 asyncio 기본 실행기 스레드에서 돈다. 큐 깊이는 미확인으로 둔다.
  - `server_settings`는 2026-12-14 첫 두 결과(지연 사례)를 만든 뒤에 추가해서, 그 두 파일에는 없다.
- `windows`: 10초 창 지표. 칸 이름은 `route_query_metrics`와 같다(`offered_requests`, `valid_completed_count`, `p95_ms`, `upstream_p95_ms`, `internal_p95_ms` …)
- `impact_30s`: 단계별 30초 영향. 형식과 비율 규칙은 Diagnosis 입력 검증(`dayoung` `agents/healing_input.py`)과 같다
- `requests`: 요청마다의 원시 기록(제출 시각, 상태, 완료 시간)

## 한계 (판정에 쓰기 전에 꼭 읽을 것)

1. **측정기 관측값이다.** 서버가 10초 지표를 `route_query_metrics`에 쓰는 코드(W49)가 아직 없다. 그 코드가 생기면 서버 값이 정식 근거이고, 이 결과는 대조용이다.
2. 2초 주입은 유효 완료 한도(10초) 안이라 **지연만 늘고 실패는 0**이다. 완료율이 떨어지는 사례는 위의 시간 초과 사례를 쓴다.
6. 주입 종료 구간(`after_action`)은 B0라 조치가 없다. 이 구간의 회복은 주입을 끈 결과이지 **복구 조치의 성공이 아니다**.
3. `internal_delay`는 서버가 접수와 결과 조회에서 같은 단계를 거쳐 주입값의 약 2배로 보인다.
4. `internal_p95_ms`는 완료 시간에서 같은 목적지의 공급원 호출 시간을 뺀 추정치다. 대기열 깊이(`queue_depth`)는 서버만 알아서 비웠다.
5. B1/A1 조치 비교, 8개 조건 × seed 3개 반복은 아직이다(W51 전 확장).

## 다시 돌리기

```bash
cd backend
uv run --with-requirements api/requirements.txt \
  python -m tests.load.w106_route_fault_probe --fault upstream_delay --output /tmp/w106-upstream.json
# 옵션: --fault internal_delay, --scenario duplicate_keys, --rps, --phase-s, --fault-delay-s, --fault-ratio, --seed
# 시간 초과 사례: --fault upstream_delay --fault-delay-s 12 --fault-ratio 0.3
# 전면 장애 사례: --fault upstream_delay --fault-delay-s 12 --fault-ratio 1.0
```

시험 ID와 시각은 실행마다 달라진다. 목적지 배정은 seed로 같게 재현된다.
