# STEP 5-8 정책·DB·Redis 교차 검증

## 기준

제품 코드 yubeen `0a776e449588cc5a95f30948bb6cda001d4c6fe6`을 별도 임시 폴더에 추출했다. backend·마이그레이션·docker·.env.example만 사용했으며 실제 .env는 복사하지 않았다. WSL Python 3.14와 시험 fixture의 일회용 PostgreSQL 17 pgvector·Redis를 사용했다. 실제 모델·외부 경로 API·공용 DB·운영 배포는 사용하지 않았다.

## 원본 통합 시험

```bash
PYTHONPATH=backend python -m pytest backend/tests/healing/ backend/tests/api/test_route_metrics.py backend/tests/api/test_healing.py -q --tb=short
```

추가 대조 시험 파일을 넣기 전의 원본 제품 시험 구성은 **111 passed, 1 failed, 1 warning in 29.39s**, 건너뜀 0건이었다. 추가 실제 대기 파일은 --ignore로 제외했다. [원출력](Healing_0a776e4_통합_출력.txt)을 보존한다. 최초 실행은 임시 복사본의 Compose 누락 때문에 110건 통과·2건 실패였고, 같은 커밋의 docker 자료를 보완한 최종 결과가 111/1이다. 준비 오류를 제품 결함으로 세지 않는다.

- HTTP A18과 워커의 W48 정책 일치: 정상/상류 장애/표본 부족/중복률 조건 및 설정 대조 통과.
- 실제 격리 DB에서 HTTP A18→A19 202 예약→같은 키 재전송→워커 예약 선점과 중복 계획 409 확인.
- Redis 유실·재시작 복원, 원래 적용 시각 보존 및 만료 뒤 DB의 미완료 적용 재검증 시험 통과.
- 새 R2 평가 및 중복 사건 억제의 고정 시험 통과. 실제 8분 B1 부하 재시험을 뜻하지 않는다.

## 남은 원본 시험 실패 1건

`test_pg_redis_r2_rollback_before_validation_on_worse_or_timeout_and_close_unresolved[worse_rejection]`는 30% 거절 증가에서 rolled_back_worse를 기대하지만 실제 pending이었다. 새 기준은 R2 의도적 차단 수를 별도로 보며 Redis saved 자료가 없으면 차단 수가 미확인이다. 원본 시험은 그 정보를 제공하지 않는다.

이를 구분하기 위해 [대조 시험](Healing_0a776e4_차단수대조_시험.py)에서 `_load_r2_shed_counts`만 각 창의 알려진 0건으로 대체한 뒤 원본 실패 사례를 호출했다. **1 passed, 1 warning in 3.79s**로 즉시 원복과 DB 종료 이력이 확인됐다. DB·Redis는 실제 격리 자원을 사용했으나 차단 수는 고정 입력이다. 이는 실패 원인을 좁히는 별도 대조이며 원래 실패를 통과로 바꿔 집계하지 않는다. 담당자가 시험 입력·결측 처리 기준을 맞추기 전 전체 통과 또는 main 병합 준비 완료로 판정하지 않는다.

## 실제 300초 재선점 대조

실행기는 [실제 대기 시험](Healing_0a776e4_실제대기_시험.py)이며 제품 복사본의 backend/tests/healing/test_dayoung_wallclock_defer.py로 복사해 실행한다.

```bash
PYTHONPATH=backend python -m pytest backend/tests/healing/test_dayoung_wallclock_defer.py -q -s --tb=short
```

실행 결과는 [JSON](Healing_0a776e4_실제대기_결과.json)에 보존했다. **1 passed, 1 warning in 304.24s**. 시계를 바꾸지 않고 301.009초를 기다린 뒤 같은 사건을 새 토큰으로 재선점했다. 해제 시각은 2026-12-17T03:18:27.635193Z, 재시도 가능 시각은 03:23:27.635193Z, 재선점 확인 시각은 03:23:28.647804Z다. 해제 직후에는 재선점이 없었고, 대기 후 Agent 실행·진단·계획·예약·적용 기록은 모두 0건이었다. 이 시험의 300초는 보류 후 재시도 대기이며, 복구 성공 판정의 300초 정상 유지와 다른 조건이다. 원인 판단·성능 개선을 측정하지 않는다.

## 후속 범위

태경님의 동일 부하 B1 재시험, 잠정 완료율/차단율 기준 확정, 실제 모델 및 운영 배포는 별도다. HTTP·워커 코드가 W48로 통일된 것은 확인했지만 원본 통합 시험 1건 실패를 숨기지 않는다.