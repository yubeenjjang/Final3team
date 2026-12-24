# 8fafcde3 보류 시 선점 해제·사유 기록 교차 검증

## 기준과 실행

제품 코드 yubeen 8fafcde3을 별도 임시 폴더에 추출했다. WSL Python 3.14, 기존 시험 fixture의 일회용 PostgreSQL·Redis를 사용했다. 실제 모델·외부 API·공용 DB 호출과 제품 코드 변경은 없다.

추가 실행기 [Healing_8fafcde_보류DB_시험.py](Healing_8fafcde_보류DB_시험.py)를 해당 코드의 backend/tests/healing/test_dayoung_defer_db.py로 복사한 뒤 실행한다.

```bash
python -m pytest backend/tests/healing/test_w49_w50_step5_b1.py backend/tests/healing/test_dayoung_defer_db.py -q --tb=short
```

최종 **10 passed, 1 warning in 5.66s**. 기존 B1 7건과 추가 DB 3건이며 과거 7e90f24의 9건과 중복 합산하지 않는다. 경고는 기존 OpenTelemetry 안내이며 pytest-asyncio 설정 안내도 별도로 출력됐다.

## DB에서 확인한 것

| 입력 조건 | 해제 사유 |
|---|---|
| 관측 응답이 객체가 아님 | b1_deferred:insufficient_sample |
| 내부 지연 38ms로 내부 장애 근거 부족 | b1_deferred:insufficient_diagnosis |
| 허용 조치 목록 비어 있음 | b1_deferred:policy_rejected |

세 경우 모두 incident_agent_claims.released_at이 저장되고, release_reason이 위 사유와 일치하며, retry_not_before가 해제 시각보다 정확히 300초 뒤였다. 해제 직후 다른 워커의 선점 결과는 없음이었다. 같은 사건의 agent_runs·incident_diagnostics·recovery_plans·recovery_reservations·recovery_attempts는 모두 0건이었다. B1 판단에 모델 호출이 있으면 시험을 실패하도록 했다.

근거 및 정책 입력은 고정하거나 수정한 시험값이지만 해제·사유·재시도 시각·건수와 재선점 차단은 실제 격리 DB 서비스에서 확인했다. 실제 시간을 300초 기다려 재선점한 시험은 아니다. foreign_checkpoint 경로와 선점 해제 DB 장애는 추가 DB 시험 범위에 포함하지 않았다.

## 준비 오류와 한계

첫 추가 시험 실행은 관측 시각이 기존 사례와 겹쳐 1건이 사건 생성 단계에서 실패했다(9건 통과). 테스트별 관측 구간을 분리해 재실행한 최종 결과가 위 10건이다. 제품 코드를 고쳐 통과시킨 것이 아니다.

내부 지연 계측 자체의 정확도·실제 모델·HTTP 정책 통일·운영 배포는 이번 판정 범위 밖이다.