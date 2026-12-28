# W93 공식 공지 확인 상태의 Agent 반영

## 기준과 변경 범위

main `8b79cd1`을 반영한 dayoung `8ce0631` 이후 작업본에서 실행했다. W93 API·모의 표본은 main 반영본을 사용하고, Agent·관련 시험만 수정했다. API·공통 응답 스키마·화면·DB는 변경하지 않았다.

- `notice_evidence.py`: 공지 확인 상태와 필수 자료가 일치하는지 검사하고 코드로 문구·근거를 구성한다.
- `roles/festival.py`: targets·source_published_at·verification을 내부 FestivalResult 근거에 보존한다.
- `festival_agent.py`: 공지 도구 호출 뒤에는 단일 역할과 같은 검증 경로로 답변을 반환한다. 공지 원문을 추가 답변 모델에 전달하지 않는다.
- 확인 상태가 없거나 unverified인 공지, 시각·대상·출처가 모순되거나 오래된 공지는 현재 통제를 확정하지 않는다. 확인되지 않은 제목은 답변·A06 출처 제목에서 확정 문구로 재사용하지 않는다.
- source_published_at은 원문 게시 시각, published_at은 서비스 승인 시각으로 따로 표시한다. 대상 ID·이름·노선은 공지 근거이며 경로와 일치한다고 추측하지 않는다.

## 표시 규칙과 호환성

| 입력 | 처리 |
|---|---|
| verified + 원문/효력 시각·출처 주소·유효 대상 ID 있음 | 공지 근거 확인됨, 대상·원문 게시·서비스 승인·효력 시각 표시. operation은 API 계약대로 대상 필수 검사에서 제외 |
| unverified 또는 verification 없음 | 확인 불가. 제목만으로 통제 중을 단정하지 않음 |
| verified인데 원문 시각·출처·대상 ID 누락 | 실제 누락을 다시 확인해 미확인 처리 |
| 대상 이름만 있거나 종류/ID 체계 불일치 | 대상 확인 불가. 이름만으로 경로 충돌 판정하지 않음 |
| stale | 오래된 자료와 확인 불가 표시, 현재 통제 확정 안 함 |
| 기존 형식의 필수 근거까지 없음 | 기존처럼 unavailable |
| 확인/미확인 공지 혼합 | 확인된 항목과 확인 불가 항목을 분리해 표시 |

공지 내용과 임의 추가 필드는 근거에 복사하지 않는다. 출처 주소는 HTTP/HTTPS만 허용하고 인증정보가 포함되면 전달하지 않는다. 화면 문구에는 최대 10건을 표시하고 나머지 건수를 안내한다.

A06의 기존 evidence 형식은 그대로 사용한다. 공지 ID·출처 URL·안전한 제목·조회 시각을 전달하고, targets·verification 등의 새 기계 판독 필드를 공통 Evidence 모델에 추가하지 않았다. 새 필드는 FestivalResult 내부 근거와 답변 문구에 반영했다. 프론트가 A06 구조화 필드로 이 값을 직접 사용하려면 별도 API 계약이 필요하다.

공지 도구를 선택한 대화형 경로는 공지에 대한 코드 생성 답변으로 종료한다. 날씨·시설 등과 섞인 질문의 다른 부분은 추가 질문이 필요할 수 있다. 전체 일반 답변의 사실 검증을 구현한 것이 아니다.

## 실행 명령과 결과

WSL Python 3.14, pytest의 외부 통신 차단 환경에서 실행했다.

```sh
PYTHONPATH=backend PYTHON_DOTENV_DISABLED=1 uv run --no-project --python 3.14 \
  --with-requirements backend/api/requirements.txt \
  --with-requirements backend/requirements-dev.txt python -m pytest \
  backend/tests/agents/test_notice_evidence.py \
  backend/tests/agents/test_festival_flow.py \
  backend/tests/agents/test_festival_graph.py \
  backend/tests/agents/test_festival_agent.py \
  backend/tests/agents/test_festival_injection_boundary.py \
  backend/tests/agents/test_festival_agent_entrypoint.py -q --tb=short
```

**85 passed, 2 subtests passed**. [실행 로그](W93_Agent_notice_2026-12-15.txt)에 라이브러리 경고 1건과 pytest-asyncio 설정 안내를 보존했다. 최초 81건 통과 뒤 A07 표본 연결·기존 금지 도구 경계·출처 URL 사례를 추가해 최종 재실행했다. 두 실행의 시험 수를 합산하지 않는다.

## 실제 API 라우터 표본 연결

FastAPI TestClient의 모의 A07 응답을 실제 ToolExecutor transport에 연결하고 FestivalAgentRunner의 응답 검증까지 실행했다. 외부 네트워크 서버를 띄운 시험이나 DB 승인 시험은 아니다.

| 모의 표본 | Agent 표시 |
|---|---|
| ntc_W93001 여의나루역 무정차 | 대상·5호선·원문 시각 구분 표시 |
| ntc_W93002 753번 버스 우회 | 대상·원문 시각 구분 표시 |
| ntc_W93003 도로 통제, 원문 게시 시각 누락 | 확인 불가, 미확인 제목을 확정 안내로 표시하지 않음 |

공지 도구 뒤 주입된 추가 모델 응답은 요청하지 않는 것으로 기존 모의 주입 시험을 갱신했다. 최초 모델이 금지 도구를 선택하면 기존 허용 목록이 계속 거부하는 시험도 유지했다. 실제 모델 인젝션 시험(AT-09) 완료로 집계하지 않는다.

## 남은 범위

실제 기관 자료·실제 모델·브라우저 화면·실제 배포 워커는 시험하지 않았다. 통제 공지의 대상이 실제 귀가 경로와 충돌하는지(W105), 공급원별 ID 매칭, 공지의 현재 효력에 대한 외부 사실 검증은 별도다. 원문 게시 시각과 대상이 채워졌다는 이유만으로 도로 좌표 일치나 카카오 동명 장소를 확정하지 않는다. 이번 결과는 Auto-Healing 조치·정상 복귀 실적이 아니다.
