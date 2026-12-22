# 실제 Healing 모델 시험의 사용량 기록 준비

정책 통일 전에도 준비할 수 있는 사용량 기록 도구를 추가했다. `backend/agents/healing_usage.py`의 HealingUsageRecorder를 기존 urlopen 인자에 넣는다. 기존 healing_model.py·공유 워커·API 정책·설정 파일은 변경하지 않았다. 기본 실행에 연결하거나 실제 모델을 호출한 것은 아니다.

## 기록과 상한

- HTTP 시도마다 Diagnosis/Recovery 구분, HTTP 응답 수신 여부·오류 코드·경과 시간, 응답 모델 이름과 input/output/total_tokens만 보존한다. 요청·답변·인증 헤더·사건/근거 ID·예외 원문·접속 주소는 기록하지 않는다.
- 재시도도 호출에 포함한다. max_calls 기본 8회이며, 상한 뒤에는 새 HTTP 요청 전에 ModelCallLimitExceeded로 중단한다. 기존 단계별 재시도나 17초 예산을 늘리지 않는다.
- 응답 사용량 누락·요청 실패는 토큰을 null로 둔다. 전체 합계도 누락이 있으면 null이며 개별 확인된 값은 attempts에 남긴다. 비용은 추정하지 않고 cost_usd=null이다. 호출 상한은 달러 비용 상한을 보장하지 않는다.
- http_elapsed_seconds는 HTTP 응답을 읽는 시간이며 모델 판단·DB 저장·전체 복구 시간이 아니다. status=response_received는 유효한 판단 성공을 뜻하지 않으며 기존 모델 함수가 구조·근거를 다시 검사한다.
- summary는 해당 시험의 호출이 모두 끝난 뒤 수집한다. 응답 사용량과 결제 내역의 일치 여부는 실제 시험 뒤 별도로 확인한다.

## 공유 워커에 주입하는 예시

아래 코드는 연결 방법이며 실제 유료 실행 결과가 아니다. 모델·입력·표본 수·호출/비용 범위는 실행 전에 팀에 알리고 고정한다. 운영 설정값이나 비밀값을 공개 문서에 넣지 않는다.

```python
from urllib.request import urlopen
from agents.healing_usage import HealingUsageRecorder
from api.jobs.healing_worker import build_llm_judges

recorder = HealingUsageRecorder(urlopen, max_calls=8)
diagnosis_judge, recovery_judge = build_llm_judges(
    api_key=api_key, model=chosen_model, urlopen=recorder,
)
# 격리 시험 Worker에 두 판단기를 주입하고 종료 후 recorder.summary()를 저장한다.
```

개별 사건별 결과와 비교할 때 한 recorder를 여러 사건에 재사용했다면 누적 범위·시작/끝 시도 번호를 남긴다. 근거 부족으로 Diagnosis가 uncertain을 내면 Recovery·A19를 강제로 실행하지 않는다. 상한·시간 초과·사용량 미확인은 실패 또는 보류로 기록한다.

## 검증

`dayoung d1982a6` 이후 작업본에서 새 도구·시험을 추가했다. WSL Python 3.14, 모의 HTTP 응답만 사용했다.

```sh
uv run --no-project --with-requirements backend/api/requirements.txt \
  --with-requirements backend/agents/requirements.txt \
  --with-requirements backend/requirements-dev.txt python -m pytest \
  backend/tests/agents/test_healing_usage.py backend/tests/agents/test_healing_model.py \
  backend/tests/agents/test_healing_worker_adapter.py -q --tb=short
```

**33건 통과·실패 0건**, 경고 1건과 pytest-asyncio 안내. 신규 10개를 포함한 관련 회귀 수치다. [원출력](Healing_사용량_회귀_출력.txt). 재시도 집계·상한 전 차단·원문 비저장·사용량 미확인 처리·HTTP 오류·잘못된 JSON을 확인했다.

이후 `yubeen dd6a666c` 임시 복사본에 이 도구와 [연결 시험](../Healing_사용량_워커연결_시험.py)을 복사해 build_llm_judges에 주입했다. 별도 **1건 통과**로 Diagnosis·Recovery 2회와 합성 30토큰 집계를 확인했다. [원출력](Healing_사용량_워커연결_출력.txt). 시험은 임시 복사본의 backend/tests/agents/test_healing_usage_worker_connection.py에 놓고 실행했다. 33건과 별도 실행이며 실제 과금·토큰·Worker DB 연속 시험으로 집계하지 않는다.

## 후속 시험 조건

HTTP·Worker 정책 기준과 적용 커밋, 선택 모델, 관측값의 실제/합성 범위, 예상 사건 수와 유료 호출 범위를 먼저 맞춘다. 실제 모델 결과·사용량·실패·보류를 남긴 뒤 300초 제어 시험 및 실제 경로 성능 비교와 구분해 결과서에 연결한다. 이번 준비로 HTTP 정책 통일이나 실제 모델 연속 검증이 완료된 것은 아니다.
