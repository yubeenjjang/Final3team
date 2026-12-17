# 예진 RAG 수정본 경계 대조

## 기준과 실행 범위

검토 대상은 원격 yejin `ddb87f9`이다. 개인 브랜치의 `test_rag_public_boundary.py`(51d1440 도입)를 같은 위치에 복사한 별도 임시 코드에서 실행했다. 제품 파일을 개인 브랜치에 병합하거나 공통 API·화면 코드를 수정하지 않았다.

WSL Python 3.14에서 임베딩·관련 청크 선택·DB 연결을 모의 처리했다. 실제 모델·외부 API·DB 호출은 없다. 예진님이 공유한 PostgreSQL 시험 74건·하위 12건은 이번에 재현하지 않았으므로 아래 결과에 합산하지 않는다.

## 결과

| 경계 | 결과 |
|---|---|
| 검토 설정 활성화, DB_HOST=db/localhost에서도 일반 검색에 검토 묶음 전달 안 함 | 2건 통과 |
| PDF 청크 출처 비어 있음·등록되지 않은 HTTPS·HTTP 출처 보류 | 3건 통과 |
| 등록된 선택 청크 HTTPS 출처와 확인일 유지 | 1건 통과 |
| RAG 켜짐/꺼짐과 검색·DB 장애 대체 함수에서도 긴급 고정 안내 선처리 | 2건 통과 |

기존 경계 8건 모두 통과했다. 앞선 36a0a68 임시 복사본에서는 같은 시험이 4건 실패·4건 통과였다. 비교는 같은 시험의 고정 조건이며 실제 모델 성능 개선 수치가 아니다.

관련 시험 4개 파일을 함께 실행한 결과는 **44 passed, 1 warning, 7 subtests passed in 2.10s**이다. 8개 경계 시험이 이 44건에 포함되며 별도로 더하지 않는다. 경고 1건은 기존 OpenTelemetry 사용 중단 안내이며 pytest-asyncio 기본 루프 범위 안내도 별도 출력됐다.

```bash
python -m pytest backend/tests/agents/test_rag_public_boundary.py backend/tests/agents/test_rag_answer_question.py backend/tests/agents/test_rag_safety_dispatch.py backend/tests/agents/test_rag_provenance.py -q --tb=short
```

## 코드 대조

- 일반 검색 SQL은 approved·승인 시각·재확인 기한·verified 이용허락 조건을 사용한다. 검토 대기 조회는 별도 내부 함수 search_chat_review_candidates로 분리됐다. 이는 코드 확인이며 실제 DB 필터 재현 결과가 아니다.
- PDF도 청크별 등록 출처가 없으면 Evidence 반환을 보류한다. 문서 대표 출처로 대체하지 않는다.
- 관련성 모델은 청크 ID만 선택한다. 사용자 답변은 선택된 안내 본문을 발췌한다. 새 회귀 시험의 '24시간 무료 운영합니다'를 포함한 잘못된 모델 응답 형식은 보류됐으며 사용자 답변에 해당 문장이 노출되지 않았다. 모든 원문 자체의 사실 정확성을 보장하는 시험은 아니다.

## 남은 확인

수정본 main 병합 후 실제 A06 워커·DB 승인 필터·화면 출처 표시의 연속 확인이 남아 있다. 이번 검토는 수정본의 병합 가능 여부에 대한 Agent 경계 확인이며 운영 배포 완료를 뜻하지 않는다.