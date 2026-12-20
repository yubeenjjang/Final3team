# 예진님 RAG 변경 사전 검토

검토 대상은 `yejin 36a0a68`, 비교 기준은 `dayoung 90d2482`와 `main edcda31`이다. 해당 브랜치를 임시 경로에 복사해 실행했으며 개인 브랜치에 병합하거나 제품 코드를 수정하지 않았다. 실제 모델·외부 공급원·DB는 호출하지 않았다. 아래 재현은 기존 코드의 허용 동작을 확인한 것이며 보안 합격 시험이 아니다.

## 확인한 변경

RAG 7개 파일에 PDF 문서 적재·답변 생성, 회차별 축제 정보 조회, 공통 축제 안내, 지역별 검색과 미리보기 분기가 추가됐다. `run_with_knowledge`의 긴급 안내는 기존처럼 RAG 설정·검색보다 먼저 처리된다. 현재 검토는 저장소 코드와 모의 응답 시험이며 실제 브라우저 연동·운영 문서 승인 상태 확인이 아니다.

## 보완 필요 항목

| 우선순위 | 근거와 재현 | 권장 보완 |
|---|---|---|
| 높음: 검토 대기 문서 미리보기 분리 | `assistant_chat.py:210`은 `ASSISTANT_RAG_LOCAL_REVIEW_PACK`과 `DB_HOST == db`로 미리보기를 허용한다. `search.py:209` 부근의 OR 분기는 `pending`·`pending_review` 문서를 포함한다. 팀 일반 Compose도 `DB_HOST: db`이므로 이 주소명만으로 격리 시험 환경을 증명하지 못한다. 설정값이 전달되는 것을 모의 호출로 재현했다. 기본 설정에서 실제 운영 문서가 노출됐다는 뜻은 아니다. | 일반 사용자 검색은 승인·이용허락 확인 조건을 유지하고, 검토용 검색은 별도 진입점·시험 환경·접근 권한으로 분리한다. 일반 워커에서는 해당 설정이 있어도 검토 문서를 반환하지 않는 거부 시험을 추가한다. |
| 중간: PDF 출처 누락 허용 | `assistant_chat.py:131`의 `_as_evidence`는 `pdf_section`이 있으면 청크 출처 검증에 실패해도 `source_url=None`, `references=[]`로 Evidence를 만들 수 있다. 등록된 공식 근거에 없는 청크 URL을 고정 입력해 재현했다. 일반 Markdown 경로의 출처 누락 거부와 달라진다. | 일반 사용자 경로에서는 유효한 선택 청크 출처가 없으면 보류한다. 내부 구현 문서만 근거인 경우 표시 방침과 허용 범위를 별도로 확정한다. 검토용 PDF 페이지 표시는 공식 출처 검증을 대체하지 않는다. |
| 추가 검증: PDF 생성 답변의 사실 일치 | `relevance.py:102` 이후 검사는 후보 ID·구조·말투·URL 포함 여부·길이를 확인한다. 자료에는 운영 여부 미확인이라고 쓰고 고정 모델 응답으로 “24시간 무료 운영”을 넣어도 함수가 반환하는 것을 확인했다. 실제 모델 오답 발생률이나 주입 공격 성공을 측정한 것은 아니다. | 실제 모델 시험 전 반례를 고정하고 근거 밖 수치·장소·운영 단정과 안전 지침 누락을 평가한다. 생성 답변을 쓰는 범위와 코드 검증의 한계를 기록한다. |

위 행의 줄 번호는 `yejin 36a0a68` 기준이며 이후 변경 시 이동할 수 있다. 미리보기 분리와 출처 거부 조건을 먼저 맞춘 뒤 생성 답변 평가를 확대하는 순서를 권장한다. 추가 유료 모델 호출은 이번 검토에 포함하지 않았다.

## 실행 결과

- `backend/tests/agents/test_rag_*.py`: **71건 통과·하위 12건 통과**, 경고 1건과 pytest-asyncio 안내. [원출력](RAG_예진브랜치_단위시험_출력.txt).
- 추가 모의 경계 점검: **3건 재현**, 경고 1건과 pytest-asyncio 안내. [재현 코드](../RAG_예진브랜치_검토_재현.py), [원출력](RAG_예진브랜치_경계점검_출력.txt). 세 점검의 통과는 위 동작이 존재한다는 뜻이며 안전 차단이 통과했다는 뜻이 아니다.

재현 시 저장소의 `yejin 36a0a68`을 별도 임시 경로에 추출한다. 그 복사본의 `backend/tests/agents/test_dayoung_rag_review_probe.py`로 이 재현 코드를 복사하고, 해당 임시 저장소 루트에서 실행한다. 원래 팀원 파일이나 현재 개인 브랜치를 바꾸지 않는다.

```sh
uv run --no-project --with-requirements backend/api/requirements.txt \
  --with-requirements backend/agents/requirements.txt \
  --with-requirements backend/requirements-dev.txt python -m pytest \
  backend/tests/agents/test_rag_*.py -q --tb=short

uv run --no-project --with-requirements backend/api/requirements.txt \
  --with-requirements backend/agents/requirements.txt \
  --with-requirements backend/requirements-dev.txt python -m pytest \
  backend/tests/agents/test_dayoung_rag_review_probe.py -q --tb=short
```

WSL Python 3.14를 사용했다. 기존 conftest의 환경 격리와 모의 응답을 사용했다. 실제 DB에서 `pending` 행이 검색되는 통합 시험은 미실행이며 위 SQL·설정 전달·근거 변환·모델 응답 검증을 각각 확인한 범위로 제한한다.
