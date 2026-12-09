# W45 Agent A18→Recovery→A19 본문 인계 검증

- 범위: A18 정책 응답 정규화와 Recovery `select` 제안을 A19 요청 **본문**으로 만드는 순수 코드. HTTP 요청·조치 실행·재검증은 하지 않는다.
- 환경: Windows, Python 3.14.10. 외부 모델·경로 공급원·DB를 호출하지 않았다.
- 실행 명령(저장소 `backend/` 기준): `uv run --python 3.14 python -m unittest tests.agents.test_healing_handoff tests.agents.test_healing_model tests.agents.test_healing_contract tests.agents.test_a19_plan -q`. 이 PC의 기존 가상환경 경로가 끊겨 있어 `UV_CACHE_DIR`·`UV_PYTHON_INSTALL_DIR`는 임시 폴더로 지정했다.
- 결과: 23개 통과. 이 중 한 시험은 Diagnosis→A18 정규화→Recovery→A19 본문 생성을 같은 사건·근거 ID로 연속 확인한다.

## 확인한 경계

1. A18의 사건 ID·정책 버전·허용/금지 목록·활성 조치·남은 시도를 검사한다. 같은 조치를 허용과 금지에 동시에 넣거나, 금지 이유가 없으면 거부한다. 금지 조치와 이유는 Recovery 판단 입력 및 기각 기록으로 전달한다. 독립 R1 토글이 확인되지 않으면 `singleflight_enable`을 후보에서 제외한다.
2. Diagnosis의 사건 ID·원인·근거 ID와 Recovery 제안의 사건 ID·정책 버전·근거 ID가 일치할 때만 A19 `select` 본문을 만든다. 불확실한 원인, 오래된 정책, 금지 조치, 소진된 예산, 형태가 틀린 기각 이유는 거부한다.
3. 모델이 적은 자유 문장형 `stop_condition`은 A19 객체로 임의 변환하지 않는다. 본문에서 생략하고, A19의 정책 통제 기본 중단·원복 조건을 사용하도록 한다.

## 아직 확인되지 않은 연결

- 실제 A15/A16 사건·30초 관측 근거 조회와 실제 A18 HTTP 조회. 금지 사유를 **입력으로 전달하는 시험**은 했지만 모델이 올바르게 활용하는지에 대한 실제 모델 시험은 하지 않았다.
- A19 제출·멱등 키·서버 정책 게이트의 실제 허용/거부, 조치 실행·원복·5분 복귀 판정.
- `defer`·`reject`·`rollback`의 A19 본문 변환. 현재 순수 변환기는 `select`만 처리한다.

이 시험의 통과는 **Agent의 제안 본문 준비**를 뜻한다. 실제 Auto-Healing 성공이나 A19 접수 성공으로 집계하지 않는다.
