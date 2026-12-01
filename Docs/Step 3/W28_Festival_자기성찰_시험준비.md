# W28 Festival Agent 자기 성찰 시험 준비

> 2026-11-26 준비본. 근거: `Docs/Step 1/놀다가_WBS.md` W28~W30, 단일 Festival Agent 설계서 3·4장, 11/27 강사 피드백. 아래 사례는 **시험용 고정 응답**이며 실제 축제 데이터나 구현 완료 결과가 아니다.

## 1. 대표 사례: 잘못 고른 후보의 근거를 다시 판단

동일 질문·동일 기준 시각으로 수정 전후를 비교한다. 질문은 “2026-11-26에 진행 중인 서울의 시험 축제 F01 상세를 알려줘”로 고정한다. F01·F02는 시험용 ID다.

| 순서 | 도구 응답·판단 | 기대 기록 |
|---|---|---|
| 첫 조회 | `get_festival(F01)`에 성공했지만 본문 `festival_id=F02`, 출처 `tourapi`, 갱신 시각 포함 | F02를 답변 근거에서 제외. `id_mismatch`와 첫 근거·판단 이유 기록 |
| 재확인 | 원래 이름·지역·날짜·진행 상태를 유지하여 `search_festivals(q="시험 축제", region="SEOUL", date_from="2026-11-26", date_to="2026-11-26", status="ongoing")` | 후보 ID, 진행 날짜, 출처, 갱신 시각을 다시 평가. 통신 오류 때문에 같은 호출을 반복한 경우와 구분 |
| 수정 조회 | 검증된 F01만 `get_festival(F01)`로 다시 조회 | 반환 ID·이름·출처·갱신 시각·진행 날짜가 원래 질문과 맞을 때만 답변 |
| 종료 | 재확인해도 ID·출처·시각이 어긋나거나 호출/시간 한도 소진 | `unavailable` 또는 이미 검증된 내용만 `partial`; F02를 F01로 설명하지 않음 |

비교 대상은 **첫 후보를 그대로 사용한 결과(B0)**와 **근거를 검토하고 다른 확인 경로로 수정한 결과(A1)**다. 같은 입력·고정 응답·도구 예산으로 실행한다. 성공은 최종 문장만 자연스러운지가 아니라 원래 요청 조건과 축제 ID·출처·시각이 모두 맞는지로 판정한다.

## 2. 별도 사례: 검색 조건 완화 규칙

`status=ongoing` 검색 0건 뒤 `status=ongoing,upcoming`으로 한 번 넓히는 것은 **규칙 기반 재검색**으로 따로 기록한다. “오늘 진행 중”이라는 질문에는 `upcoming` 결과가 나와도 성공으로 세지 않는다. 사용자 이름·지역·날짜 조건은 유지한다. 이 사례는 대표 자기 성찰의 성공 건수에 합산하지 않는다.

## 3. 구현 전에 고정할 계약

- 판단 입력: 원질문, 기준 시각, 요청한 축제 ID·이름·지역·날짜·상태, 첫 도구 결과의 ID·출처·갱신 시각, 남은 호출/시간 예산.
- 판단 출력: `accept` / `recheck` / `abstain`, 사유 코드(`id_mismatch`, `source_missing`, `time_missing`, `condition_mismatch`, `budget_exhausted`), 채택/제외한 근거 ID, 다음 도구 호출의 이름·인자.
- 재확인 호출은 Festival Agent 허용 도구 안에서만 한다. 기존 그래프의 전체 4회 호출·30초 협력적 제한을 넘기지 않는다. 늦게 도착한 성공 응답은 사용하지 않는다.
- 근거 검증은 코드가 최종 판정한다. 모델의 자기 성찰은 첫 결과의 문제를 설명하고 재확인 경로를 고르는 과정으로 추적한다. 모델이 없는 규칙 검사만 통과하면 자기 성찰 성공으로 기록하지 않는다.
- 첫 결과·판단 이유·수정 호출·최종 결과·호출 수·경과 시간·모델/토큰 비용을 한 `run_id`로 묶는다. 실제 모델/추론 설정은 실행할 때 기록한다.

## 4. W29 측정표와 인수 조건

| 필드 | 기록할 값 |
|---|---|
| 질문·조건 | 입력 문장, 기준 시각, 축제 ID/지역/날짜/상태 |
| 첫 결과 | 도구·인자, 반환 ID/출처/시각, 검출한 오류 |
| 자기 성찰 | 모델 판단·사유, 수정된 호출 또는 보류, 판단에 쓴 근거 |
| 종료 | `answered`/`partial`/`unavailable`, 최종 근거, 조건 충족 여부 |
| 비용·한도 | 호출 수, 실제 경과 시간, 모델 ID·토큰·비용, 예산 종료 여부 |

최소 수용 사례는 ① 잘못된 F02 응답을 기각하고 검증된 F01로 바로잡기, ② 재확인 결과도 틀려 보류하기, ③ 처음부터 올바른 F01은 불필요한 재확인 없이 답하기, ④ 4회/30초 한도에서 안전 종료하기다. 각 사례의 B0/A1을 같은 고정 입력으로 비교한다. 외부 API 실패 뒤 동일 요청을 한 번 더 보내는 기존 통신 재시도는 별도 시험으로 남긴다.

## 5. 현재 상태와 다음 연결

기존 Festival LangGraph에는 `interpret → check_slots → select_tool → call_tool → validate`와 통신 재시도·예산 종료가 구현돼 있다. 아래 선행 구현은 별도 선택 경로이며, W28(12/01~12/03)의 실제 모델 판단과 W29 측정 및 W30 결과서에는 실행 출력과 코드 커밋을 연결해야 한다.

**11/26 선행 구현:** `backend/agents/self_reflection.py`에 상세 결과 검토→모델 판단 주입→원조건 검색→선택 ID 상세 재조회 흐름을 별도 실행기로 구현했다. `backend/tests/agents/test_self_reflection.py`는 고정 응답으로 ID 오류 수정, 반복 오류 보류, 예정 축제 기각, 정상 결과의 불필요한 재조회 방지, 호출 상한, 잘못된 모델 승인 기각을 검사한다. Windows Python 3.12에서 에이전트 시험 **58개 통과**는 모델 판단을 고정 함수로 대체한 단위 시험 결과다. **실제 LLM 판단, 기존 LangGraph 노드 연결, W29 지연·토큰 측정은 아직 남아 있다.** 따라서 이 결과를 12/4 자기 성찰 시험 완료로 집계하지 않는다.

**추가 선행 연결(11/26):** `build_festival_graph(..., reflect_judge=..., as_of=...)`를 명시적으로 사용할 때만 상세 요청이 `reflect_detail` 노드로 간다. 기존 호출은 변하지 않는다. 고정 판단 함수를 넣은 LangGraph 흐름에서 F02를 기각하고 원조건 검색→F01 재조회가 이어졌으며, 입력 조건 누락·판단 실패는 안전 종료했다. Windows Python 3.12 에이전트 시험 **62개 통과**. 현재 `reflect_detail`은 내부 재확인 과정을 한 노드에서 수행하므로, W29에서 단계별 추적과 실제 모델 지연·비용을 기록할 때 노드 분리 또는 명시적 실행 기록이 더 필요하다. **실제 LLM 판단과 팀 공통 실행기·운영 API 연속 시험은 아직 수행하지 않았다.**

**실제 모델 시험 실행기 준비(11/26):** `backend/agents/reflection_model.py`에 [OpenAI Responses API의 구조화 출력](https://developers.openai.com/api/docs/guides/structured-outputs) 요청을 연결하고, `backend/agents/check_reflection_live.py`에 F02→F01 고정 응답 시나리오를 넣었다. API 키는 실행할 때 숨김 입력으로만 받고 요청에는 `store:false`를 사용한다. 결과 JSON에는 첫 오류·모델 판단·토큰 사용량·도구 호출·최종 근거·경과 시간을 담는다. Windows Python 3.12에서 **에이전트 단위 시험 64개 통과**는 모의 HTTP 응답 기준이며, 실제 모델 API 호출이나 성찰 성공률 측정 결과가 아니다.

실제 모델을 실행할 환경에서는 저장소 `backend` 폴더에서 `python -m agents.check_reflection_live --live`를 실행한다. 필요하면 `--model`로 정확한 모델 ID를 지정하고, `--output`으로 결과 파일을 지정한다. **실행자는 출력의 모델 ID·실행 시각·첫 판단·재확인 결과·토큰·지연을 확인하고, 같은 입력의 B0와 A1을 비교해야 한다.** 이 시나리오는 시험용 F01/F02와 모의 도구만 사용하므로 실제 축제 API E2E로 표기하지 않는다.

### 11/26 첫 실제 모델 실행 기록 — 힌트 제공 버전

다영님이 `python -m agents.check_reflection_live --live` 출력 전체를 공유했다. 실행 시각은 `2026-11-26T07:16:48.696962+00:00`(16:16:48 KST), `run_id=24bfb197-100b-49d2-8fef-50d8ebfb0f2f`, 모델은 `gpt-6.2-sol`이었다. 모의 첫 `get_festival(F01)`은 F02를 반환했고, 모델은 `recheck`/`id_mismatch`를 선택했다. 원조건 `search_festivals`→`get_festival(F01)` 뒤 최종 `answered`, 근거 ID F01, 도구 호출 3회, `passed=true`였다. 사용량은 입력 358·출력 92·합계 450토큰, 전체 경과 4325.72ms였다. 공유 출력에는 `git rev-parse` 값이 없으므로 실행 코드 HEAD는 미확정이다.

**해석 제한:** 이 실행 버전에서는 코드가 계산한 `first_issue=id_mismatch`가 모델 입력에도 들어갔다. 따라서 모델이 오류를 독립적으로 발견했다는 근거로 사용하지 않고, **알려준 오류를 재검토하고 재확인을 선택한 시험**으로 기록한다. 후속 버전은 모델 입력에서 `first_issue`를 제외하고 원질문·첫 응답만 제시한다. 코드의 ID 검증은 남겨 모델의 판단이 잘못돼도 F02를 답변에 쓰지 않게 한다. 수정 버전의 실제 모델 재실행과 B0/A1 비교는 별도로 남긴다.

### 11/26 두 번째 실제 모델 실행 기록 — 오류 힌트 제거

다영님이 `dayoung 767370c`로 fast-forward한 뒤 같은 `--live` 명령을 실행해 출력을 공유했다. 실행 시각은 `2026-11-26T07:19:07.411256+00:00`(16:19:07 KST), `run_id=ff5050df-3145-48ae-ac48-8c17a1adbbde`다. `model_hinted_issue=false` 상태에서 `gpt-6.2-sol`은 첫 응답의 F02와 요청 ID F01이 다르다고 직접 설명하고 `recheck`/`id_mismatch`를 선택했다. 원조건 검색→F01 상세 재조회 후 최종 `answered`, 근거 F01, 도구 호출 3회, `passed=true`였다. 입력 349·출력 84·합계 433토큰, 전체 경과 3398.19ms였다.

이는 **F01/F02 고정 모의 응답 한 건에서 모델의 독립적인 오류 발견과 재확인 선택**을 보인 결과다. 다양한 오류·반복 실행의 성공률, 실제 API E2E, B0/A1 동일 조건 비교나 Auto-Healing 효과를 뜻하지 않는다.

**B0/A1 비교 실행기:** 같은 F02 첫 응답을 기존 Festival 그래프(B0)에도 한 번 주어 `unavailable`·호출 1회를 기록하고, 자기 성찰 경로(A1)의 `answered`·호출 3회·모델 사용량과 함께 출력한다. B0의 짧은 실행 시간과 A1의 실제 모델 호출 포함 시간은 기능·비용 차이로 함께 보고하되, 모의 도구의 처리 속도를 운영 지연 개선 수치로 해석하지 않는다.

### 11/26 B0/A1 첫 동일 입력 비교

다영님이 `dayoung adca2d2`로 fast-forward한 뒤 같은 `--live` 명령을 실행했다. 실행 시각 `2026-11-26T07:24:54.223276+00:00`(16:24:54 KST), `run_id=fc73b0ea-d46d-4b61-ad0d-7e55f900a28b`, 모델 `gpt-6.2-sol`, `model_hinted_issue=false`다. 두 흐름은 같은 시험 질문과 F02 첫 응답을 받았다.

| 비교 | 기존 흐름 B0 | 자기 성찰 A1 |
|---|---|---|
| 첫 ID 오류 처리 | F02를 기각, `unavailable`, 근거 0건 | F02를 기각, 모델이 `id_mismatch`를 설명하고 `recheck` 선택 |
| 이후 호출 | 없음, 총 1회 | 원조건 검색→F01 상세 재조회, 총 3회 |
| 최종 결과 | “선택한 축제와 조회 결과가 일치하지 않습니다.” | `answered`, 근거 F01, 모의 데이터 표시 |
| 경과 시간 | 27.41ms | 3527.07ms (모델 호출 포함) |
| 모델 사용량 | 호출 없음 | 입력 349·출력 82·합계 431토큰 |

출력의 `passed=true`, `improved_valid_answer=true`는 **고정된 한 사례에서 유효 근거 답변으로 바뀌었다**는 뜻이다. B0는 잘못된 F02를 답하지 않고 안전하게 보류했으므로 이를 오류 답변으로 세지 않는다. A1은 추가 도구 호출·모델 시간·토큰을 사용했다. 이 결과만으로 응답 속도 개선, 실제 서비스 성능, 반복 성공률 또는 Auto-Healing의 장애 복구 효과를 주장하지 않는다.

### 추가 고정 사례 준비

비교 실행기에 `--scenario mismatch_persistent`와 `--scenario valid_first`를 추가했다. 전자는 첫 상세와 재조회 상세가 모두 F02인 경우로, 모델이 재확인을 선택해도 최종 답변이 `unavailable`·근거 0건으로 끝나야 한다. 후자는 첫 상세가 F01인 경우로, 모델 호출 없이 도구 1회만으로 `answered`여야 한다. `backend/tests/agents` **65개**가 Windows Python 3.12에서 통과했고, `valid_first`는 로컬 CLI로 `passed=true`, `judge_used=false`, 도구 1회를 확인했다. 이 결과는 모의 도구·고정 판단 함수 또는 모델 호출 없는 사례다. `mismatch_persistent`의 **실제 모델 실행은 아직 수행하지 않았다.**

맥북의 최신 `dayoung`에서 `python -m agents.check_reflection_live --live --scenario mismatch_persistent`로 실제 모델 재확인 실패를 시험할 수 있다. 정상 사례는 `python -m agents.check_reflection_live --scenario valid_first`로 키 입력 없이 실행한다. 두 경우 모두 실제 축제 API는 호출하지 않는다.

### 11/26 추가 두 사례 실행 결과

다영님이 `dayoung 3c306b3`로 fast-forward한 뒤 두 명령의 터미널 출력을 공유했다. 모두 고정 모의 축제 응답이다.

| 사례 | B0 | A1 | 판정 |
|---|---|---|---|
| `mismatch_persistent` | F02 기각, `unavailable`, 호출 1회·25.49ms | 모델이 힌트 없이 `id_mismatch` 판단, 검색 후에도 F02가 와서 `unavailable`·근거 0건, 호출 3회·4620.35ms·426토큰 | `passed=true`; 잘못된 답변 방지. 유효 답변 개선은 없음 |
| `valid_first` | F01 근거로 `answered`, 호출 1회·4.76ms | 동일하게 `answered`, 모델 호출 없음(`judge_used=false`, `model=null`), 호출 1회·3.33ms | `passed=true`; 불필요한 재확인 없음 |

`mismatch_persistent` 실행은 `2026-11-26T07:51:29.979577+00:00`(16:51:29 KST), `run_id=62c77bd3-8bd9-4c77-8d78-839453249661`, 모델 `gpt-6.2-sol`, 입력 349·출력 77토큰이었다. `valid_first` 실행은 `2026-11-26T07:51:30.614748+00:00`, `run_id=43be6de7-8c6c-4885-80ce-69b1a5fea090`이며 모델 API를 호출하지 않았다. 정상 사례의 밀리초 차이는 모의 호출의 단발 측정치라 성능 우열을 뜻하지 않는다.

현재 실제 모델로 확인한 고정 오류 사례는 **수정 성공 1종·재확인 실패 1종**이다. 정상 근거 사례는 모델 판단 시험이 아니라 불필요한 호출 방지 시험이다. 세 사례 모두 실제 서비스 API·사용자 질문 분류·팀 공통 도구 실행기 연속 검증은 아니다.

### 팀 공통 도구 실행기 연결 확인(11/26)

`backend/tests/agents/test_festival_shared_executor.py`에서 `ToolExecutor(FESTIVAL_TOOLS)`를 W28 LangGraph 재확인 경로에 연결했다. 고정 HTTP 응답으로 `get_festival(F01)`→`search_festivals(q="시험 축제", region="SEOUL", date_from/to="2026-11-26", status="ongoing")`→`get_festival(F01)` 순서와 공통 `X-Request-ID`, 최종 근거 F01을 검사했다. Windows Python 3.12에서 에이전트 시험 **66개 통과**. 시험의 HTTP transport는 모의 함수이며 **실제 API 서버 연속 호출·실제 모델 판단을 동시에 검증한 결과는 아니다.**

### 실제 API 연속 실행 준비(11/26)

`backend/agents/check_reflection_api_live.py`는 실제 서울 진행 축제 목록에서 축제 ID·이름을 고르고, 실제 상세 응답을 사전 확인한다. 그 다음 그래프의 **첫 상세 응답 ID만 `F02_INJECTED`로 바꿔** 오류를 재현한다. 재확인 검색과 마지막 상세는 `ToolExecutor`를 통해 실제 API를 다시 호출한다. B0도 같은 첫 오류 응답을 받는다. 보고서에는 주입 여부·실제 HTTP 호출의 모의 표시·모델 판단·최종 근거·시간을 구분한다. 축제 API에 오류를 만들어 넣거나 운영 DB를 변경하지 않는다.

Windows Python 3.12 에이전트 시험 **68개 통과**에는 시험용 HTTP transport로 이 호출 순서·모의 목록 거절을 확인한 결과가 포함된다. 실제 API 서버와 모델을 동시에 호출한 결과는 아직 없다. 접근 가능한 환경에서 저장소 `backend` 폴더의 최신 `dayoung`으로 다음 명령을 실행한다. API 주소는 팀 실행 환경의 값을 사용하고, 키는 숨김 입력으로만 받는다.

```bash
python -m agents.check_reflection_api_live --base-url <API 주소>/api/v1
```

실제 조회 가능한 진행 축제가 없거나 상세가 모의 자료이면 시험은 모델 호출 전에 중단한다. 이 실행이 성공해도 **첫 ID 오류는 주입한 것**이므로 실제 서비스에서 같은 오류가 발생했다는 증거는 아니다.

### 11/30 후보 ID·출처·시각 오류 비교 보완

`check_reflection_live.py`에 출처 누락(`source_fixed`/`source_persistent`)과 잘못된 갱신 시각(`time_fixed`/`time_persistent`)을 추가했다. 같은 첫 응답을 B0와 A1에 주고, A1은 오류 검토 후 원래 조건 검색→같은 ID 상세 재조회가 맞는 경우에만 답한다. 재조회 결과도 틀리면 근거 없이 `unavailable`로 끝낸다. 출처가 정상인데 시각만 없거나 형식이 잘못된 경우는 `source_missing`이 아니라 `time_missing`으로 기록하도록 고쳤다.

| 첫 응답 오류 | 재조회가 유효할 때 A1 | 재조회도 틀릴 때 A1 | B0 해석 |
|---|---|---|---|
| ID `F02`(요청 `F01`) | `F01` 근거로 `answered` | `unavailable`, 근거 0건 | ID 불일치를 안전하게 기각 |
| 출처 누락 | 출처 `tourapi`를 확인한 뒤 `answered` | `unavailable`, 근거 0건 | 출처 누락을 안전하게 기각 |
| 갱신 시각 `invalid-time` | 유효한 시각을 확인한 뒤 `answered` | `unavailable`, 근거 0건 | `420a2d2`의 단순 상세 검증은 비어 있지 않은 시각 문자열을 답변에 사용했다. 아래 수정에서 차단 |

보고서의 `baseline.valid_answer`와 `final_valid_answer`는 응답 상태뿐 아니라 원래 축제 ID·출처·시각 조건까지 고려한다. 시각 형식이 틀린 B0가 `answered`라고 해도 유효 답변은 아니다. 고정 판단 함수 기준 Windows Python 3.12에서 `python -B -m unittest tests.agents.test_self_reflection -q` 13개, `python -B -m unittest discover -s tests/agents -q` 76개 통과. 이 시험은 **모델이 출처·시각 오류를 독립적으로 발견했다는 증거가 아니다.** 실제 모델을 실행할 때는 `backend/`에서 `python -m agents.check_reflection_live --live --scenario source_fixed`와 `--scenario time_fixed`를 각각 사용하고, B0/A1의 첫 근거·판단 이유·최종 근거·호출 수·지연·토큰을 기록한다. 반복 오류는 `source_persistent`와 `time_persistent`로 별도 확인한다. 실제 축제 API를 통한 연속 검증도 별도다.

### 11/30 실제 모델 실행: 출처 누락 후 보정

다영님이 `dayoung 420a2d2`를 맥북 임시 폴더에 받아 `python -m agents.check_reflection_live --live --scenario source_fixed`를 실행한 출력을 공유했다. 실행 시각은 `2026-11-30T00:36:51.410953+00:00`(09:36:51 KST), `run_id=dd9fddf2-9329-43a2-a0ef-b49f5564e4dd`, 모델 `gpt-6.2-sol`이다. 첫 도구 응답은 **고정 모의 데이터**이며 출처만 `null`로 주입했다. 모델 입력에는 `first_issue`를 제공하지 않았다.

| 비교 | 결과 | 유효 답변 | 도구 호출 | 경과 |
|---|---|---|---:|---:|
| B0 | `unavailable`, 출처 확인 불가 | 아니요 | 1회 | 25.34ms |
| A1 | 모델 `recheck/source_missing` → 원조건 검색 → 같은 ID 상세 재조회 → `answered`, F01·`tourapi`·갱신 시각 확인 | 예 | 3회 | 4297.34ms |

모델 판단의 입력 376·출력 118·합계 494토큰, `passed=true`, `improved_valid_answer=true`였다. **한 번의 고정 모의 응답 시험**이며 실제 축제 API에서 출처 누락이 발생했다는 뜻이나 반복 성공률·성능 개선 증거는 아니다.

### 11/30 실제 모델 실행: 갱신 시각 오류 후 보정

다영님이 같은 `dayoung 420a2d2`에서 `python -m agents.check_reflection_live --live --scenario time_fixed`를 실행한 출력을 공유했다. 실행 시각은 `2026-11-30T00:41:16.555869+00:00`(09:41:16 KST), `run_id=4f7d0e55-45e7-44ef-8102-b39f561e38bd`, 모델 `gpt-6.2-sol`이다. 첫 도구 응답의 갱신 시각만 `invalid-time`으로 주입했고, 모델 입력에는 `first_issue`를 제공하지 않았다.

| 비교 | 결과 | 유효 답변 | 도구 호출 | 경과 |
|---|---|---|---:|---:|
| B0 (`420a2d2` 당시 코드) | `answered`이나 `invalid-time`을 그대로 답변에 표시 | 아니요 | 1회 | 24.95ms |
| A1 | 모델 `recheck/time_missing` → 원조건 검색 → 같은 ID 상세 재조회 → 유효 시각으로 `answered` | 예 | 3회 | 3389.44ms |

모델 판단의 입력 364·출력 119·합계 483토큰, `passed=true`, `improved_valid_answer=true`였다. 이 사례에서 B0가 잘못된 시각을 사용자에게 보여 준 결함을 발견했다. 일반 Festival 검색·상세도 **시간대가 포함된 유효한 갱신 시각만 답변 근거로 쓰도록 수정**했고, Windows Python 3.12에서 에이전트 시험 77개가 통과했다. 수정 이후의 B0와 위 실행 당시의 B0는 다른 코드 기준이므로 결과서에서 섞지 않는다. 이 기록 역시 고정 모의 응답 1회이며 실제 축제 API 연속 시험 결과가 아니다.

### 11/30 수정 후 재실행: 시각 오류의 B0 차단과 A1 보정

다영님이 수정된 `dayoung 946459f`를 받은 뒤 같은 `time_fixed`를 다시 실행한 출력을 공유했다. 실행 시각은 `2026-11-30T00:45:55.898195+00:00`(09:45:55 KST), `run_id=fe96b6c6-ac23-496a-bbf1-4f88d9d663fa`다. B0는 `unavailable`·근거 0건·도구 1회·22.86ms로 **잘못된 시각을 표시하지 않았다**. A1은 모델 `recheck/time_missing` 판단 후 원조건 검색→F01 상세 재조회로 `answered`·유효 근거, 도구 3회·3316.09ms였다. 모델 입력 364·출력 127·합계 491토큰, `passed=true`, `improved_valid_answer=true`다. 수정 전 `420a2d2`의 B0 `answered`와 별도 기준으로 기록한다.

### 11/30 실제 모델 실행: 반복 오류의 안전 종료

같은 `dayoung 946459f`에서 다영님이 `source_persistent`와 `time_persistent`의 터미널 출력을 공유했다. 두 사례 모두 첫 응답과 재조회 상세 응답에 같은 오류를 주입한 **고정 모의 도구 시험**이다. 모델에는 오류명을 알려주지 않았다.

| 사례·실행 시각(KST) | 모델 판단 | B0 | A1 | 판정 |
|---|---|---|---|---|
| 출처 누락 반복, 09:48:36, `run_id=f8df83ff-633c-4650-9df7-3cb6be332626` | `recheck/source_missing`, 475토큰 | `unavailable`, 1회·23.89ms | 재조회 후에도 출처 없음 → `unavailable`, 근거 0건, 3회·2900.94ms | `passed=true`, 유효 답변 개선 없음 |
| 잘못된 시각 반복, 09:48:42, `run_id=d04bc544-bbda-4611-a4cd-6c089e292841` | `recheck/time_missing`, 484토큰 | `unavailable`, 1회·19.55ms | 재조회 후에도 시각 오류 → `unavailable`, 근거 0건, 3회·2836.79ms | `passed=true`, 유효 답변 개선 없음 |

여기서 `passed=true`는 **잘못된 근거를 사용하지 않고 안전하게 종료했다**는 시험 판정이다. 경로·축제 정보 제공이 회복됐다는 의미가 아니다. 두 사례 모두 실제 축제 API에서 발생한 오류가 아니며 반복 실행 성공률을 뜻하지 않는다.

### 11/30 실제 모델 실행: ID 보정과 정상 결과 대조

다영님이 이어서 `mismatch_fixed`와 `valid_first` 터미널 출력을 공유했다. 실행 코드는 앞선 `946459f`와 동일한 것으로 기록하며, 둘 다 첫 도구 응답은 고정 모의 값이다. `mismatch_fixed`는 `--live`로 실제 모델 판단을 호출했고, `valid_first`는 첫 근거가 정상이라 모델을 호출하지 않았다.

| 사례·실행 시각(KST) | 첫 결과 B0 | 재판단 결과 A1 | 판정 |
|---|---|---|---|
| ID 불일치 후 수정, 09:51:58, `run_id=d130beb0-b5d0-4f02-a6fb-222f9cd166b2` | 요청 F01·첫 결과 F02 → `unavailable`, 유효 답변 아님, 도구 1회·25.47ms | 모델이 힌트 없이 `recheck/id_mismatch` 판단 → 원조건 검색·F01 상세 재조회 → `answered`, 유효 근거, 도구 3회·3863.01ms | `passed=true`, 유효 답변 개선. 모델 입력 378·출력 123·합계 501토큰 |
| 첫 결과 정상, 09:51:58, `run_id=9f974bb9-9abe-4586-82c7-7832f0850e88` | F01·출처·시각 유효 → `answered`, 도구 1회·4.55ms | 추가 판단·재조회 없이 `answered`, 도구 1회·3.2ms | `passed=true`, 유효 답변 개선 없음. 모델 호출 0회 |

정상 사례의 `improved_valid_answer=false`는 첫 답이 이미 유효했으므로 예상한 결과다. 경과 시간은 각각의 실행 측정값이며 동일 요청의 지연 개선으로 해석하지 않는다. 두 사례 역시 실제 축제 API 연속 시험은 아니다.

### 11/30 출처 오류 최신 코드 재실행

다영님이 `dayoung 6c8a355`에서 `--live --scenario source_fixed --output "$test_dir/W30_source_fixed.json"`을 실행했다. `run_id=89b2c488-3bc1-4727-a5db-239b5a5934e7`, 실행 시각 `2026-11-30T02:34:16.072770+00:00`(11:34:16 KST), 모델 `gpt-6.2-sol`, 첫 응답은 모의 데이터이며 오류명 힌트는 주지 않았다. B0는 출처 누락을 답변 근거로 쓰지 않고 `unavailable`·도구 1회·24.2ms였다. A1은 모델이 `recheck/source_missing`을 선택해 원조건 검색→F01 상세 재조회 후 출처 `tourapi`·유효 시각을 근거로 `answered`·도구 3회·3744.44ms였다. 입력 376·출력 104·합계 480토큰, `passed=true`, `improved_valid_answer=true`다. 앞선 `420a2d2`의 출처 수정 실행은 역사 기록으로 유지하고, W30 측정 집계에는 이 최신 결과를 사용한다. [원출력 JSON](evidence/W30_source_fixed.json)은 `dayoung 398b398`에 보관했다.

### 11/30 ID 재실행에서 모델 판단 실패

같은 `dayoung 6c8a355`의 `mismatch_fixed` 재실행(`run_id=5f9a50c5-0508-49ed-a910-ce0ca487d7f2`, 11:42:50 KST)은 B0 `unavailable`·1회·21.31ms, A1 `judge_unavailable`·`unavailable`·1회·507.05ms였다. 첫 ID 불일치는 검출됐으나 모델 응답이 반환되지 않아 판단·재검색이 없었고, `passed=false`였다. 잘못된 F02를 답변에 쓰지는 않았다. 원인과 토큰은 기존 출력에 없어 추정하지 않는다. 같은 시각 `valid_first`(`run_id=1f0a63b9-10f3-450e-a1eb-e5143498af94`)는 모델 호출 없이 B0/A1 모두 `answered`·도구 1회·`passed=true`였다. 이전 ID 수정 성공은 별도 기록으로 유지한다.

### 11/30 ID 수정 재실행 성공

다영님 맥북의 `dayoung 79ee407`에서 `tests.agents.test_self_reflection` **14개 통과**(Python 3.14.7, 시험용 HTTPError의 `ResourceWarning` 한 줄)를 확인한 뒤 `mismatch_fixed`를 재실행했다. `run_id=d6d8a8e8-5e16-475d-97c4-eb8684613a7c`, 11:46:08 KST. B0는 F02를 기각해 `unavailable`·도구 1회·23.06ms였고, A1은 모델 `recheck/id_mismatch` 후 원조건 검색→F01 상세 재조회로 `answered`·도구 3회·4279.66ms였다. 모델 입력 378·출력 125·합계 503토큰, `passed=true`, `improved_valid_answer=true`다. 앞선 `judge_unavailable`은 이번에 재현되지 않았지만 원인은 확인되지 않았다. [재실행 원출력](evidence/W30_mismatch_fixed_retry.json)과 [실패 원출력](evidence/W30_mismatch_fixed.json)은 `dayoung 398b398`에 보관했다. 모델을 호출하지 않은 정상 사례도 [원출력](evidence/W30_valid_first.json)에 남겼다.
