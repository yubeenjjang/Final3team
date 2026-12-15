# 서버 계측 → Diagnosis 연결 시험 실행기 보존 및 재현

## 기준

`backend/agents/evaluate_server_metrics.py`를 보존했다. 실행 당시 HEAD는 `c94df42`였으며 새 실행기는 작업본이었다. [결과 JSON](MA-02_server_metrics_reproducible_2026-12-15.json)의 source_sha256에 실행기·핵심 계측/입력 파일·SQL 해시를 저장했다. 이후 커밋에 포함된 실행기와 해당 해시를 대조할 수 있다. 기존 `248059e` 기반 임시 실행기의 결과와 다른 신규 실행이다.

Linux/WSL·Python 3.14·Docker에서 실행한다. 명령의 출력 경로는 사용자가 정한다. 루트 .env·기존 DB/Redis 접속 설정은 사용하지 않는다. 기본값은 사전 점검이며 Docker·API·모델을 시작하지 않는다.

```sh
PYTHONPATH=backend PYTHON_DOTENV_DISABLED=1 uv run --no-project --python 3.14 \
  --with-requirements backend/api/requirements.txt \
  --with-requirements backend/requirements-dev.txt \
  python -m agents.evaluate_server_metrics --output /tmp/server-metrics-preflight.json

PYTHONPATH=backend PYTHON_DOTENV_DISABLED=1 uv run --no-project --python 3.14 \
  --with-requirements backend/api/requirements.txt \
  --with-requirements backend/requirements-dev.txt \
  python -m agents.evaluate_server_metrics --execute --output /tmp/server-metrics-result.json
```

## 자체 격리와 모의 범위

실행기는 무작위 이름의 PostgreSQL 17(pgvector)·Redis 7 컨테이너를 새로 만들고 외부 포트를 게시하지 않는다. 새 DB에 현재 SQL 001~035를 순서대로 적용한다. 별도 API는 루프백의 임의 포트로 열며, 인증값은 실행 중 생성한다. 기존 컨테이너·DB를 찾아 쓰거나 변경하지 않는다. 종료 시 이번 호출이 만든 API·컨테이너·익명 볼륨만 정리한다.

실제 경로 서비스·Redis 집계·감지기·DB 저장을 사용하고 공급원만 기존 FakeProvider로 대체한다. 정상 40초 → 호출당 3.5초 지연 70초에 초당 2건, 마지막 35초 집계 대기를 사용한다. 목적지는 요청마다 0.001도씩 바꿔 캐시 재사용으로 지속 지연이 사라지지 않게 한다. 실제 모델·외부 경로 API·자동 Agent 워커·A19 제출은 실행하지 않는다. Docker 이미지가 없는 환경에서는 공식 레지스트리 이미지 준비가 필요하다.

## 결과

- 새 DB의 마이그레이션 35개 적용.
- 요청 220건, HTTP 200 80건·202 140건. 접수 202는 유효 완료로 간주하지 않는다.
- 새 사건 1건, 감지 구간 표본 60개·p95 3517.869ms·초과 지속 30초.
- Diagnosis 입력 어댑터 검증, 대표 지표/영향 집계/감지 근거 ID 정합성 확인.
- 고정 uncertain 판단을 직접 호출해 defer/cause_uncertain. 계획·예약·적용 0건.
- 결과 JSON에 요청별 HTTP 응답 시간과 10초 지표·설정·소스 해시를 보존했다. 응답 시간은 경로 수령 지연이 아니며, 목적지·토큰·경로 응답 본문은 보존하지 않았다.
- 실행 후 해당 접두어의 일회용 컨테이너가 남지 않은 것을 확인했다.

기본 무실행·환경 비밀값 비노출·예외 원문 차단·평가 앱 보호를 검사하는 `test_evaluate_server_metrics.py`는 **3 passed**였다. 라이브러리 경고 1건과 pytest-asyncio 설정 안내가 있었다. 이 단위 시험 수와 실제 요청 220건은 별도 집계다.

## 해석

passed는 서버 관측 → 사건 → 고정 불확실 판단 → 제안 없음이라는 이 실행기의 조건만 충족했다는 의미다. 모델 원인 판별·자동 조치·5분 정상 복귀 성공을 뜻하지 않는다. 기존 임시 실행을 재현 가능한 것으로 소급 변경하지 않고, 이번 신규 실행을 별도로 인용한다. 종료 정리는 정상 종료·예외 처리 경로를 대상으로 하며 호스트 강제 종료까지 보장하지 않는다.
