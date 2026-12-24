# Healing 7e90f24 B1·재시작 복원 교차 검증

## 기준과 범위

원격 yubeen 7e90f24를 별도 임시 복사본으로 추출했다. 제품 코드를 개인 브랜치나 main에 병합하지 않았다. WSL Python 3.14, 시험 fixture가 만든 일회용 PostgreSQL·Redis, 모의 Agent 판단으로 실행했다. 실제 모델·외부 경로 API·공용 DB·운영 배포는 사용하지 않았다.

```bash
python -m pytest backend/tests/healing/test_w49_w50_step5_b1.py backend/tests/healing/test_w49_w50_step5_3_reconcile.py -q --tb=short
```

결과: **9 passed, 1 warning in 8.05s**. 기존 OpenTelemetry 사용 중단 경고 1건과 pytest-asyncio 루프 범위 설정 안내가 있었다.

## 확인한 경계

- B1은 검증된 관측과 최신 정책을 확인하며 전용 규칙 경로로 제출한다. Recovery Agent 실행을 꾸며 기록하지 않는다.
- Diagnosis 시간 초과는 단순 후보 없음과 구분된다. 명시적으로 허용한 B1 전환도 공통 시간 예산을 초과하지 않는다.
- 일회용 DB·Redis의 B1 워커가 규칙 계획을 기록하며 Agent 실행 기록을 만들지 않는 경우를 확인했다.
- 재시작 시 claimed 토글의 원래 적용 시각을 유지한다.
- Redis 토글이 만료돼 사라져도 DB의 미완료 적용 시도를 찾아 검증·종료 처리한다.

위 내용은 9개 고정 시험의 범위다. 실제 LLM 실패 후 운영 전환, 장애 전후 성능 개선, 실제 경과 300초 정상 복귀를 새로 측정한 것은 아니다. 기존 dd6a666의 84건이나 실제 시간 시험과 합산하지 않는다.

## 정책 통일과 구분

같은 커밋의 HTTP 전역 healing_service는 HealingService(MockA2Policy())이며, 전용 워커는 W48RecoveryPolicy 파사드를 사용한다. 따라서 이번 통과를 HTTP·워커 정책 통일 완료로 표시하지 않는다. W51의 같은 부하에서 B0/B1/M1 성능 비교도 별도다.