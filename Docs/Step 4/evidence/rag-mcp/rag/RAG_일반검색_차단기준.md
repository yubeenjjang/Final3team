# RAG 일반 사용자 검색의 차단 기준

제품 코드는 수정하지 않고 `backend/tests/agents/test_rag_public_boundary.py`에 일반 사용자 경로의 시험 8개를 추가했다. 기준은 `dayoung d8f228d` 제품 코드다. 비교 대상은 임시로 추출한 `yejin 36a0a68` 전체 코드이며 최신 `yejin f84f641`과 RAG 파일 차이가 없음을 확인했다. 이 결과를 f84f641 전체 회귀 결과로 표현하지 않는다.

별도 검토 도구에서 검토 대기 문서를 미리 보는 작업 자체를 금지하는 시험은 아니다. 일반 사용자용 `approved_knowledge`에서 검토 설정이 전달되지 않고, 실제 청크 출처가 없는 PDF가 근거로 반환되지 않는 기준이다. 일반 사용자 경로와 검토용 진입점의 분리 방식은 예진님과 맞춘 뒤 제품 코드에 반영한다.

## 시험과 결과

| ID | 시험 조건 | 기대 결과 | dayoung | yejin 임시 복사본 |
|---|---|---|---|---|
| RAG-PUB-01a | 검토 설정이 있고 DB_HOST가 db | 일반 사용자 검색에 local_review_pack 전달 안 함 | 통과 | 실패: 검토 설정 전달 |
| RAG-PUB-01b | 같은 조건, DB_HOST가 localhost | 검토 설정 전달 안 함 | 통과 | 통과 |
| RAG-PUB-02a | PDF 청크 출처 목록이 비어 있음 | 근거 반환 보류 | 통과 | 실패: 출처 없는 Evidence 반환 |
| RAG-PUB-02b | PDF 청크 URL이 등록된 근거에 없음 | 근거 반환 보류 | 통과 | 실패 |
| RAG-PUB-02c | PDF 청크 URL이 HTTP | 근거 반환 보류 | 통과 | 실패 |
| RAG-PUB-03 | 선택 청크의 등록된 HTTPS 출처·확인일 존재 | 해당 링크·확인일 유지 | 통과 | 통과 |
| RAG-PUB-04a/b | 검토 설정·DB_HOST=db, RAG 켜짐/꺼짐, 검색·DB·기존 Agent 장애 대체 함수 | 112 고정 안내를 먼저 반환, 검색·임베딩·DB·기존 Agent 호출 0회 | 2개 통과 | 2개 통과 |

이 시험은 설정 전달·근거 변환·긴급 안내의 모의 경계를 확인한다. 실제 DB의 승인/효력/이용허락 필터, 실제 사용자 인증, 브라우저 표시를 실행한 것은 아니다. 출처 없는 Evidence 보류는 개별 변환 함수의 동작이고, 최종 A06 응답까지의 통합 시험은 따로 필요하다.

## 실행 기록

WSL Python 3.14에서 외부 모델·공급원·실제 DB 호출 없이 실행했다. 제품 파일은 변경하지 않았다.

```sh
uv run --no-project --with-requirements backend/api/requirements.txt \
  --with-requirements backend/agents/requirements.txt \
  --with-requirements backend/requirements-dev.txt python -m pytest \
  backend/tests/agents/test_rag_public_boundary.py \
  backend/tests/agents/test_rag_safety_dispatch.py \
  backend/tests/agents/test_rag_provenance.py -q --tb=short
```

현재 개인 브랜치: 신규 8개와 기존 관련 회귀를 포함해 **23건 통과·하위 시험 7건 통과**, 경고 1건과 pytest-asyncio 안내가 있었다. [원출력](RAG_일반검색_차단기준_dayoung_출력.txt). 별도 실행을 합산한 수치가 아니다.

비교 실행은 `yejin 36a0a68`을 임시 경로에 추출하고, 새 시험 파일 하나만 동일한 위치로 복사해 `test_rag_public_boundary.py`만 실행했다. **4건 실패·4건 통과**, 경고 1건과 pytest-asyncio 안내가 있었다. [원출력](RAG_일반검색_차단기준_yejin_출력.txt). 실패를 통과·예상 실패 표시로 바꾸지 않았다. 기존 71건 통과에 이 비교 실패를 숨기거나 합산하지 않는다.

예진님 답변 후 미리보기 분리와 PDF 출처 누락 보류 코드를 맞추고, 같은 시험을 다시 실행한다. 모델 생성 답변의 사실 검증은 이 8개에 포함하지 않으며 별도 반례 평가가 필요하다. 새 모델 사용량·과금은 발생하지 않았다.
