# RAG 8d3f9a1 승인·교체 경계 교차 검토

## 기준·범위

- 검토 코드: yejin `8d3f9a1ec33ed91afc8380abc7b14e5fd00f9814` 별도 소스 폴더. dayoung 제품 코드는 변경하지 않았다.
- 시험: RAG 공개·검토 분리, 청크 출처, 긴급 안내, 검색·답변·앱 안내 기존 회귀 7파일. 67 passed, 12 subtests passed, OpenTelemetry 경고 1건, 0.50초.
- SQL: 기존 별도 시험 환경(nol-review-api/DB)의 서비스 연결에서 임시 rag_documents/rag_chunks 표만 만들었다. 검토 SQL에서 해당 표 참조만 pg_temp로 치환하고 기존 vector 연산·조건을 그대로 실행했다. 실제 자료를 변경하지 않고 마지막에 rollback했다. 전체 A85 승인 API 시험은 아니다.
- PDF: 검토 커밋의 실제 pending PDF/manifest에 prepare()만 실행했다. 임베딩·적재·유료 모델·외부 API 호출은 0건이다.

## 확인 결과

| 조건 | 실제 검색 결과 | 판정 |
|---|---|---|
| 대체 문서 pending, 기존 approved 구간 K04-01/02 | 기존 01/02 유지 | 정상 |
| 대체 approved, supersedes=old-guide, retired_section_ids=[K04-01] | 대체 K04-03 + 기존 K04-02 | 지정 구간만 교체 정상 |
| 같은 대체 문서에서 basis_sources=[] | 기존 K04-02만 반환 | 보완 필요: 대체 문서도 검색 불가인데 기존 01도 숨김 |
| 대체 청크 region=seoul, 질문 region=busan | 기존 K04-02만 반환 | 보완 필요: 대체 청크가 질문 지역에 맞지 않아도 기존 01을 숨김 |

재현은 모두 고정 safety/companion_safety 자료로, 같은 앱 버전·임베딩 모델·임베딩 버전과 정상 효력 구간을 사용했다. 대체 문서 본문의 유사도는 동일하게 유지했다. 출처 결측은 authored_by=team인 경우다.

검색 NOT EXISTS의 대체 문서 자격에는 현재 출처 URL·작성 주체·팀 문서 basis_sources 및 지역 등 외부 검색의 유효 조건 일부가 없다. 문서 승인·효력·이용허락만 확인하므로 위 두 조건에서 답변 공백이 생긴다. 단순 유사도 상한을 교체 정책으로 복제하자는 의미는 아니다. 문서의 유효한 대체 자격과 교체 적용 범위(지역 등)를 명확히 정해 검사해야 한다. 일반 검색/미리보기 분리 방향은 기존 계약과 맞는다.

## PDF 준비 결과

| 문서 키 | 준비 청크 |
|---|---:|
| festival-guide-global-ko | 18 |
| accessibility-global-ko | 17 |
| festival-safety-global-ko | 20 |
| companion-safety-global-ko | 26 |
| app-guide-ko | 21 |
| 합계 | 102 |

이 수치는 검토 커밋의 prepare() 출력 수량이며 승인·DB 적재·사용자 검색 가능한 수량이 아니다. 기존 77개 준비 수량을 이 결과로 소급 대체하지 않는다.

`app-guide-ko` 중 source_urls가 빈 구간은 18개다: K05-01~12, K05-14, K05-16~17, K05-19~21. source_ids는 I01/I02 등으로 존재하지만 해당 근거에 url·internal_paths가 없어 변환 후 빈 목록이 된다. 현재 추가된 검사는 source_ids가 비어 있는지만 검사하므로 이 경우를 제외하지 못한다. source_urls 변환 후 사용 가능한 주소가 남았는지도 확인해야 한다. 답변 단계의 출처 검증이 별도이므로 이번 결과를 곧바로 미검수 내용의 사용자 노출로 해석하지 않는다.

## 재현 안내

검토 커밋의 별도 폴더에서:

```sh
python -m pytest \
  backend/tests/agents/test_rag_public_boundary.py \
  backend/tests/agents/test_rag_provenance.py \
  backend/tests/agents/test_rag_safety_dispatch.py \
  backend/tests/agents/test_rag_retrieve_question.py \
  backend/tests/agents/test_rag_answer_question.py \
  backend/tests/agents/test_rag_app_guide_answer.py \
  backend/tests/agents/test_safety_gate.py -q --tb=short
```

Python 3.14·기존 API/개발 의존성을 사용했다. PDF 준비는 별도 uv 환경의 pypdf를 사용했다. SQL 재현 스크립트는 [임시 표 대조](RAG_8d3f9a1_SQL_재현.py)다. 같은 검토 버전 search.py를 실행 컨테이너의 /tmp/review_search.py에 복사하고, API·pgvector가 준비된 격리 환경에서 실행한다. 표는 임시 표이고 커밋하지 않는다. 실운영 환경에서는 실행하지 않는다.

예진님께 세 경계 보완과 신규 회귀 시험 추가를 요청하며, 제품 수정·브랜치 병합은 이번 검토에서 진행하지 않았다.