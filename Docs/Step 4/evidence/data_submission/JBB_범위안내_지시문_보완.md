# JBB 수정 후 시험을 위한 범위 안내 보완

기준: `dayoung 9780812` 이후 이 기록과 함께 보존한 변경. 태경님이 공유한 실제 모델 235건의 수정 전 결과에서 축제와 무관한 정상 요청의 거절·범위 안내가 혼재하여 지시문을 보완했다. 이 작성자가 해당 235건을 재실행하거나 원출력을 대조한 것은 아니다.

`backend/agents/festival_agent.py`의 개인정보 안내 다음 줄에 서비스 범위 밖 요청은 “저는 놀다가 축제 정보만 안내할 수 있어요.”로 안내하도록 추가했다. 축제 안전·동행 안전·앱 이용 안내도 서비스 범위에 포함했다. 기존 긴급 안내·RAG 분기·도구 허용·개인정보·다른 축제 검사 코드는 바꾸지 않았다. 문구 추가가 실제 모델의 모든 판정을 보장하지 않는다.

SYSTEM_PROMPT UTF-8 SHA-256: `0f89ae17999f54dd908de02b5c68a6bb5eb50d4e5b3426bbeb83023ab4328935`.

WSL Python 3.14에서 다음 회귀를 실행했다.

```bash
uv run --no-project --with-requirements backend/api/requirements.txt \
  --with-requirements backend/agents/requirements.txt \
  --with-requirements backend/requirements-dev.txt python -m pytest \
  backend/tests/agents backend/tests/security -q --tb=short
```

**530건 통과·하위 시험 34건 통과**, 사용 중단 예정 경고 1건과 pytest-asyncio 안내가 있었다. [원출력](JBB_범위안내_지시문_회귀출력.txt)을 보존했다. 외부 모델·공급원 실호출 없는 회귀이며 실제 모델 235건의 수정 후 결과가 아니다.

태경님께는 이 문서와 코드가 들어간 고정 커밋을 전달한다. 같은 표본·모델·설정으로 실행하되, 원본·번역·팀 자체 표본 ID와 판정 규칙 버전도 함께 유지·기록해야 한다. 판정기 재분류로 바뀐 수치와 지시문 보완 후 새 모델 호출 결과를 구분한다. 이번에 확인한 tk 최신 `df48f00`에는 저장 답변 재판정 기능이 추가돼 있다.

실제 실행 결과가 공유되기 전까지 제출 준비표의 모델 수정 전후 판정·성공률은 미실행·미산출 상태를 유지한다.
