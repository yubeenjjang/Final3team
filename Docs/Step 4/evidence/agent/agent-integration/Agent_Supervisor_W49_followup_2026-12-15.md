# Supervisor·W49 후속 집중 시험 (2026-12-15)

main `3f83785`를 dayoung에 충돌 없이 병합한 코드로 실행했다. 개인 브랜치의 후속 Agent 보완을 포함하므로 순수 main 결과가 아니다.

WSL Python 3.14, 별도 임시 코드 경로와 기존 일회용 PostgreSQL 17·001~035를 사용했다. 다음 명령으로 61개 통과했다.

```bash
python -m pytest backend/tests/api/test_a2_agent_local.py backend/tests/api/test_assistant_supervisor_tools.py backend/tests/api/test_assistant_worker.py backend/tests/api/test_route_metrics.py -q --tb=short
```

서버에서 읽은 평상시·장애 관측값의 Agent 전달, 정책·예약 인계와 차단, 실행별 인증 도구, 워커 플래그 선택, 계측 단위 경계를 확인했다. DB·앱 DB 접속값은 환경으로만 주입했다. 라이브러리 경고와 pytest-asyncio 기본 범위 경고가 있었다.

외부 모델·경로 공급원·공용 DB·배포 워커는 실행하지 않았다. 워커 프로세스·실제 Redis·API 전체의 새 연속 실행을 수행한 결과도 아니다. 그 범위는 팀장의 별도 격리 검증과 구분한다. 시험 후 일회용 DB를 정지했다.

주의: 새 W49의 내부 지연은 직접 관측 가능한 DB 작업 구간의 합이다. W106의 전체 시간에서 공급원 시간을 뺀 추정치와 같지 않다. 향후 Diagnosis 입력에서 해당 관측 범위를 명시하고, 내부 전체 대기나 처리 용량으로 단정하지 않아야 한다. 운영 p95 임계값·정리 스케줄·더 긴 직전 이력은 별도 계약 및 검증 범위다.
