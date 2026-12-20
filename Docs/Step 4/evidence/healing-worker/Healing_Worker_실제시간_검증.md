# 실제 경과 시간 300초 정상 조건과 자동 종료 점검

## 실행 기준과 한계

제품 코드 `yubeen dd6a666c`의 임시 복사본에서 고정 Diagnosis·Recovery와 합성 과부하 사건을 사용했다. WSL Python 3.14, 새 일회용 PostgreSQL 17 pgvector·Redis, 마이그레이션 001~037이다. 실제 모델·경로 API·공용 DB는 사용하지 않았다. HTTP 정책 통일 전이므로 워커 내부 W48 경로만 사용했다.

이번 시험은 시계를 바꾸지 않고 실제로 기다렸다. R2 적용 뒤 첫 정렬된 10초 창부터 실제 창 종료 시각이 지난 후에만 다음 시험 지표를 제공했다. 30개 창의 p95 850ms·요청 20·유효 완료 19·거절/시간 초과 0은 **시험용 합성값**이며 실제 경로 요청에서 수집한 값이 아니다. 기존 fixture의 is_mock=False는 파이프라인 시험 조건이며 실관측을 증명하지 않는다.

따라서 실제 시간의 재검증·종료 제어는 확인했지만 서비스 성능 개선·실제 사용자 장애 복구율·AI 기여도를 측정한 것은 아니다. 실제 LLM·실제 경로 지표 기반 300초 정상 복귀는 후속 범위다.

## 결과

- 독립 시험 **1건 통과·실패 0건·건너뜀 0건**, pytest 총 311.97초. 경고 1건과 pytest-asyncio 안내가 있었다.
- R2 적용 시각: `2026-12-16T12:38:12.270472+00:00`, 초기 Redis TTL 420초.
- 정상 확인 구간: `12:38:20`부터 `12:43:20`까지 연속 10초 창 30개, 300초.
- 마지막 평가: `2026-12-16T12:43:20.156425+00:00`, 측정 경과 307.913초. 첫 창 정렬 대기와 평가 비용이 포함된다.
- 29번째 창까지 pending, 30번째에 improved·normal_recovered, 사건 closed와 활성 R2 토글 해제 확인.
- 실행 기록 2건·진단 1건·계획 1건·예약 1건·적용 1건. Diagnosis·Recovery 고정 판단은 각 1회였다.
- 정상 조건 300초, 조치 한도 360초, Redis 안전 TTL 420초를 유지했다. HTTP A18/A19 경로는 실행하지 않았다.

원 JSON의 elapsed_seconds는 마지막 조회까지의 전체 경과이며 마지막 표본의 307.913초와 소폭 차이가 날 수 있다. action_restored는 이 시험에서 활성 토글이 제거됐다는 뜻이다. 실제 공급원·서버의 모든 설정이 이전 값으로 돌아왔다는 포괄 검증이 아니다. 시험 fixture는 종료 시 새 임시 컨테이너를 정리했다.

## 재현과 증빙

[시험 코드](../Healing_Worker_실제시간_시험.py)를 `dd6a666c` 임시 복사본의 `backend/tests/healing/test_dayoung_wallclock.py`로 복사한다. 기존 fixture를 사용하므로 해당 고정 커밋 전체가 필요하다. 실제 `.env`를 복사하지 않는다.

```sh
export NOL_HEALING_RESULT=/tmp/healing-wallclock-result.json
uv run --no-project --with-requirements backend/api/requirements.txt \
  --with-requirements backend/agents/requirements.txt \
  --with-requirements backend/requirements-dev.txt python -m pytest \
  backend/tests/healing/test_dayoung_wallclock.py -q -s --tb=short
```

[결과 JSON](Healing_Worker_실제시간_결과.json)에는 코드·정책·사건/시도 ID·실제 시각·30개 창과 상태·최종 DB 건수를 남겼다. [원출력](Healing_Worker_실제시간_출력.txt)을 보존했다. 앞선 84건 재현과 별도 실행이며 통과 수를 합산하지 않는다. 서비스 복구 성공률과 MTTR의 모집단에 이 합성 제어 시험을 넣지 않는다.
