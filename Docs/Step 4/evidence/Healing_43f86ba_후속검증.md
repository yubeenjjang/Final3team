# STEP 5-11 후속 통합 검증

제품 기준은 yubeen 43f86ba다. backend·마이그레이션·docker·.env.example를 별도 임시 폴더에 추출하고 WSL Python 3.14의 일회용 PostgreSQL·Redis fixture에서 실행했다. 기존 nol-* 및 별도 브라우저 nol-review-* 환경은 변경하지 않았다. 실제 모델·외부 공급원·공용 DB 호출은 없다.

```bash
PYTHONPATH=backend python -m pytest backend/tests/healing/ backend/tests/api/test_route_metrics.py backend/tests/api/test_healing.py -q --tb=short
```

결과: **116 passed, 1 failed, 1 warning in 31.90s**, 건너뜀 0건. [원출력](Healing_43f86ba_통합_출력.txt)을 보존한다. 0a776e44의 111/1과 합산하지 않는다.

새 5건은 적용 직후 20초 안정화 처리, 안정화 중 실제 안전 신호 원복 유지, 안정화 후 지속 완료율 저하 원복, 보류 사건의 5분 자연 회복 판정, 결측·장애 재발 시 정상 시간 연속성 차단을 검증한다. 고정 지표의 판정 함수 시험이므로 실제 시간을 300초 기다려 자연 회복 사건이 DB에서 종료되는 것을 확인한 결과로 표현하지 않는다. 워커의 자연 회복 조정 함수와 호출 연결은 코드에서 확인했으나 새 DB 종료 경계 전용 시험은 추가하지 않았다.

기존 단일 실패 test_pg_redis_r2_rollback_before_validation_on_worse_or_timeout_and_close_unresolved[worse_rejection]는 그대로 재현됐다. 기대 rolled_back_worse, 실제 pending이다. 담당자에게 앞서 요청한 시험 입력의 R2 차단 수 결측 처리 확인은 여전히 필요하다. 이번 커밋을 해당 실패의 해결본이나 전체 통과 상태로 표시하지 않는다.

43f86ba의 구현 설명은 이전 B1 시험에서 초기 원복 반복과 보류 사건 잔류가 발견됐다고 설명한다. 이번 수정 뒤 동일 부하 재시험의 원출력은 확인하지 못했다. 확인 시점 tk aa04a4e에는 main 5121a05 이후 W51·W106 새 원자료 변경이 없다. 따라서 성능 개선·반복 원복 0회·최종 사건 전체 종료는 확정하지 않는다.