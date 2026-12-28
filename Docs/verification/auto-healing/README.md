# Auto-Healing 구현·검증

귀가 경로 조회의 과부하를 감지하고, 정책이 허용하는 조치를 적용한 뒤 효과를 확인하는 흐름입니다.

```text
경로 요청 지표 → 장애 감지 → 사건 생성·선점
→ Diagnosis → Recovery 제안 → A18 정책·A19 제출 검증
→ 예약·조치 적용 → 재검증 → 정상 종료 또는 원복
```

| 영역 | 핵심 내용 | 근거 |
| --- | --- | --- |
| 시스템 구조 | FastAPI가 관측·정책 경계를 제공하고 전용 Healing Worker가 사건과 예약을 처리합니다. PostgreSQL에 실행 이력을 남기고 Redis에 활성 조치 상태를 관리합니다. | [구현 결과서](../../Step%204/Auto-Healing_구현_결과서.md) · [Docker Compose](../../../docker/compose/compose.yaml) |
| 멀티 에이전트 | 사용자 요청은 Supervisor → Festival·Route로 분배합니다. 감지 코드가 만든 사건은 Diagnosis가 읽기 전용으로 분석하고 Recovery가 조치 또는 보류를 제안합니다. 서버가 적용 권한을 가집니다. | [협업 아키텍처와 권한 계약](../../Step%204/멀티_에이전트_협업_아키텍처_설계서.md) |
| 장애 감지·복구 정책 | 지연·완료·거절 등 관측 창을 바탕으로 사건과 근거를 기록합니다. W48 정책은 조치 허용 조건과 보류 기준을 정의합니다. R2는 내부 경합 과부하에 적용하는 동시 처리·대기열 제한입니다. | [W48 정책](../../Step%204/evidence/auto-healing/healing-history/W48_복구정책_v1.md) |
| Healing Worker | 사건 선점과 갱신, 실행 이력·진단 저장, 멱등 키로 재제출, 예약 실행, 재시작 시 상태 대조를 담당합니다. Compose에서 `healing` 프로필로 실행합니다. | [Worker 코드](../../../backend/api/jobs/healing_worker.py) · [어댑터 인계](../../Step%204/evidence/auto-healing/healing-worker/Healing_Worker_어댑터_최종인계.md) · [격리 환경 재현](../../Step%204/evidence/auto-healing/healing-worker/Healing_Worker_dd6a666_재현.md) |
| 실행·재검증·원복 | 허용된 예약에 조치를 적용하고 연속 관측 창으로 정상 복귀 여부를 판단합니다. 효과 부족·악화·시간 한도에 따라 원복합니다. 격리 PostgreSQL·Redis에 합성 지표를 넣은 실제 경과 시험에서 300초 정상 조건과 활성 조치 해제를 확인했습니다. | [실제시간 제어 시험](../../Step%204/evidence/auto-healing/healing-worker/Healing_Worker_실제시간_검증.md) |

## B0·B1·A1 비교

| 비교군 | 검증 결과 |
| --- | --- |
| B0 · 감지만 수행 | 고유 경로 부하 3회에서 장애 중 유효 완료율 16.6%, 완료 0건인 관측 창 39개 |
| B1 · 규칙으로 조치 | 고유 경로 부하 3회에서 유효 완료율 82.7%, 완료 0건인 창 0개. 반복 경로 부하에서는 R2를 적용하지 않았으며 B0·B1 모두 유효 완료율 16.8% |
| A1(M1) · 실제 모델로 판단 | 시범 1회에서 모델 판단 → 정책 검사 → R2 적용을 확인. 단일 seed와 다른 코드 기준으로 B1 대비 개선율은 미산출 |

고유 경로 B1은 장애 중 유효 완료를 늘렸습니다. 장애 종료 시점과 조치 시점이 겹친 사례를 제외하면, 조치로 장애를 끝냈다고 판정할 수 있는 사건은 0건입니다. [W51 시험 개요](../../Step%204/evidence/auto-healing/w51/README.md) · [비교 조건·회차별 결과·원자료](../../Step%204/evidence/auto-healing/w51/b1/README.md)

## 구현 범위와 남은 한계

| 검증 범위 | 확인 수준 |
| --- | --- |
| 사건 선점·진단 저장·정책 검증·자동 제출 | 모의 판단·격리 DB·워커 재현 기록으로 검증 |
| R2 적용·재검증·원복 | 시험 부하와 합성 관측 조건에서 검증. 운영 장애 복구율과 MTTR 개선은 미확정 |
| 실제 모델 비교 | 모델 연결과 조치 실행을 시범으로 확인. 동일 코드·부하 조건의 반복 비교는 미완료 |

[시험별 실행 기준과 후속 과제](../../Step%204/Auto-Healing_구현_결과서.md) · [1차 제출 안내](../../Step%204/evidence/auto-healing/healing-history/Auto-Healing_1%EC%B0%A8%EC%A0%9C%EC%B6%9C_%EC%A0%84%EB%8B%AC%EC%95%88%EB%82%B4.md)
