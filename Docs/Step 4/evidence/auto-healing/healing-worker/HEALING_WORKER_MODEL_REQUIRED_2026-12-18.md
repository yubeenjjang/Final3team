# Healing Worker 모델명 필수 설정 검증 (2026-12-18)

## 기준과 재현

- 작업 브랜치: `codex/healing-model-required`, 기준 `origin/yubeen 1732048b`. 비교한 `origin/main`은 `2f9a29e9`이며 전용 `healing_worker.py`가 아직 없다.
- `dayoung 985eef7b`는 MCP·RAG 검증 커밋으로 Healing Worker 설정 변경은 없다.
- 수정 전 yubeen 코드에서 `OPENAI_MODEL=''`, `APP_ENV=prod`, `HEALING_JUDGE_MODE=llm`, 시험용 API 키로 `resolve_worker_judges()`만 실행했다. 실제 모델 요청 없이 반환된 판단기의 캡처 모델명이 **`gpt-6.2-sol`**임을 확인했다. 원인은 `healing_worker.py`의 `...strip() or DEFAULT_HEALING_MODEL`이다.

## 변경

- `backend/api/jobs/healing_worker.py`: LLM 판단 모드의 빈·누락·공백 모델명을 `RuntimeError`와 `OPENAI_MODEL` 명시 메시지로 시작 전에 차단한다. `build_llm_judges()`도 기본 모델 인자를 제거해 직접 호출 시 암묵적 기본값을 쓰지 않는다.
- B1의 규칙 판단 경로, `W48RecoveryPolicy`, R2 실행·재검증·원복 코드는 변경하지 않았다. B1은 모델 설정 없이 계속 시작한다.
- `docker/compose/compose.yaml`의 healing-worker는 `OPENAI_MODEL: ${OPENAI_MODEL:-}`를 전달한다. 빈 값이 컨테이너로 전달되더라도 이제 LLM 모드는 시작을 거부한다. `.env.example`에는 `OPENAI_MODEL=gpt-4o-mini`가 명시돼 있다. 두 파일은 변경하지 않았다.
- 기존 `test_w49_w50_step5_3_reconcile.py`의 운영 LLM 기본 모드 시험에 명시적 시험 모델명을 전달했다. 신규 `test_healing_worker_model_config.py`는 정상값, 누락, 빈값, 공백, 실제 시작 차단, B1 비의존, Compose·예제 설정을 검증한다.

## 시험 결과

실제 LLM·유료 API 호출은 없었다. 시험용 URL 핸들러는 호출되면 실패하도록 설정했다.

| 실행 | 결과 |
|---|---|
| 신규 모델 설정 시험 + 운영 기본 모드 회귀 | 7 passed |
| 신규 모델 설정 시험 + 운영 기본 모드 + B1 + HTTP/Worker 정책 동등성 | **21 passed, 0 failed** |

후속 확인: 배포 시 `HEALING_DECISION_MODE=agent` 및 `HEALING_JUDGE_MODE=llm`인 환경에는 비어 있지 않은 `OPENAI_MODEL`이 필요하다. 모델명이 없으면 워커가 Redis 연결·사건 선점·LLM 호출 전에 설정 오류로 종료한다. `HEALING_DECISION_MODE=b1`은 이 값에 의존하지 않는다.
