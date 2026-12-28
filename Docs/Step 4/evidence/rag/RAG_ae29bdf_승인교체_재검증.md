# RAG 승인·교체 보완 재검증

- 검토 코드: `yejin ae29bdf`, 2026-12-18 원격 기준 별도 소스 폴더.
- 앞선 문제: [8d3f9a1 검토](RAG_8d3f9a1_승인교체_교차검토.md)의 출처 결측·지역 불일치 교체 및 PDF 출처 주소 결측.
- dayoung 제품 코드는 수정하거나 예진님 코드를 병합하지 않았다.

## 기존 회귀

앞선 증빙과 같은 7개 파일(test_rag_public_boundary, test_rag_provenance, test_rag_safety_dispatch, test_rag_retrieve_question, test_rag_answer_question, test_rag_app_guide_answer, test_safety_gate)을 별도 소스에서 실행했다.

`67 passed, 1 warning, 12 subtests passed in 0.51s`.

Python 3.14·기존 API/개발 의존성 환경이다. OpenTelemetry 경고 1건 및 별도 pytest-asyncio 기본 루프 범위 설정 경고가 있었다.

## 같은 SQL 재현 대조

[기존 SQL 재현 스크립트](RAG_8d3f9a1_SQL_재현.py)에 수정 커밋의 search.py를 넣어 실행했다. 기존 격리 DB 연결의 임시 표에서 실제 pgvector 검색 SQL을 실행했으며 마지막에 rollback했다. 기존 저장 자료 변경은 없다.

| 조건 | 수정 후 결과 | 판정 |
|---|---|---|
| 대체 pending | 기존 K04-01/02 유지 | 통과 |
| 대체 approved·정상 출처·동일 적용 범위 | 신규 K04-03 + 기존 K04-02 | 지정한 K04-01만 교체, 통과 |
| 대체 team 문서 basis_sources=[] | 기존 K04-01/02 유지 | 출처 결측 대체 문서가 기존 자료를 숨기지 않음 |
| 대체 청크 서울 전용·부산 질문 | 기존 K04-01/02 유지 | 지역 불일치 대체 문서가 기존 자료를 숨기지 않음 |

추가된 조건은 작성 주체·근거·HTTPS 출처, 지식 분류·지역·공통 범위·행사 판본을 확인한다. 위 네 고정 조건에서 기존 문제 해소를 확인했으며 가능한 모든 판본·지역 조합이나 동시 승인 경합을 검증한 것은 아니다.

## 실제 PDF prepare() 결과

별도 pypdf 환경에서 검토 커밋의 `Docs/Step 2/rag/pending` PDF·manifest를 읽어 prepare()까지만 실행했다.

| 문서 | 준비 청크 |
|---|---:|
| festival-guide-global-ko | 18 |
| accessibility-global-ko | 17 |
| festival-safety-global-ko | 20 |
| companion-safety-global-ko | 26 |
| app-guide-ko | 3 |
| 합계 | 84 |

앱 안내는 기존 준비 21개 중 유효한 출처 주소가 없던 18개가 제외돼 3개다. 전체 84개에서 source_urls가 빈 청크는 0개다. 이 숫자는 적재 전 준비 수량이며 DB 적재·승인·사용자 검색 가능한 수량이 아니다. 임베딩·적재·실제 모델·외부 API 호출은 실행하지 않았다.

## 결론·범위

지적한 세 경계 문제는 이번 코드·SQL·PDF 대조에서 해결됐다. 기존 승인 검색/검토 검색 분리와 문서 교체 방향이 다영 측 검토 기준에 맞는다. A85 승인 API 전체 흐름·브라우저·운영 DB·배포 완료를 확인한 결과는 아니며 해당 범위는 별도 통합 시험 대상이다. 이번 검토는 SYSTEM_PROMPT·safety_gate를 수정하지 않아 JBB 최종 지시문 기준도 변경하지 않는다.
