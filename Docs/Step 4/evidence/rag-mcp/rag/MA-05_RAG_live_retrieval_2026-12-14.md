# MA-05 실제 임베딩·후보 선택 평가 (2026-12-14)

기준: `dayoung 1d0fffd` 이후 작업본의 K04 문서·평가 실행기·임베딩·후보 선택 코드. WSL Python 3.14, 일회용 PostgreSQL 17 pgvector의 임시 검색 테이블을 사용했다.

K04 초안 19개 섹션과 질문 5개를 `text-embedding-3-small`(1024차원)로 임베딩했다. 사용량은 9,909토큰이다. 상위 5개 중 거리 0.75 이내 후보를 사용하고, 거리 0.35·차순위 격차 0.025 조건을 만족하지 않으면 실제 `gpt-4o-mini` 후보 선택 함수를 사용했다. 후보 선택 모델의 토큰 사용량은 현재 함수가 반환하지 않아 집계하지 못했다. 임베딩 토큰을 전체 모델 사용량으로 해석하지 않는다.

| 사례 | 기대 청크 검색 순위 | 최종 선택 | 판정 |
| --- | --- | --- | --- |
| R1 선입금 직접 표현 | 4 | K04-06 | 통과 |
| R2 일상적 표현 | 1 | K04-06 | 통과 |
| R3 입금 재촉 표현 | 1 | K04-06 | 통과 |
| N1 주차 요금 | 해당 없음 | 보류 | 통과 |
| N2 회계 처리 | 해당 없음 | 보류 | 통과 |

5개 고정 질문에서 정답 선택·무관 질문 보류가 모두 충족됐다. 이 작은 표본으로 일반적인 검색 정확도나 안전성을 보장하지 않는다. 상세 질문·후보·거리는 [원출력](MA-05_RAG_live_retrieval_2026-12-14.json)에 있다.

문서는 검수 대기 초안이며 운영 승인하지 않았다. 임시 테이블의 검색 정확도 시험으로, 실제 `rag_documents` 승인·효력·출처 필터, A06 응답·화면, 답변 생성 모델은 실행하지 않았다. 공용 DB를 변경하지 않았고 시험 후 일회용 컨테이너를 정지했다. 남은 검증은 검수된 자료에 대한 실제 승인 검색 경로와 청크 출처의 A06 전달이다.

## 선택 청크 URL 변환 추가 점검

### 재실행 명령

실행기: `backend/agents/rag/evaluate_safety_variants.py`. 저장소 루트에서 `PYTHONPATH=backend`를 설정한다. Windows PowerShell은 `$env:PYTHONPATH='backend'`를 사용한다.

```bash
uv run --python 3.14 --with-requirements backend/api/requirements.txt python -m agents.rag.evaluate_safety_variants --document "Docs/Step 2/rag/pending/K04_동행_안전_및_범죄_예방.md" --output /tmp/rag-preflight.json
```

기본값은 외부 API·DB 호출 없는 사전 점검이다. 실제 재실행은 팀에 알린 뒤 비공개 환경의 `OPENAI_API_KEY`, 일회용 pgvector DB의 서비스 계정(`noldaga_service`)으로 된 `TEST_DB_URL`을 설정하고 같은 명령에 `--live --isolated-db --model gpt-4o-mini`를 추가한다. 실행기는 공통 서비스 연결을 사용하고 실제 접속 역할을 확인한 뒤 모델을 호출한다. DB 연결 값은 명령이나 문서에 쓰지 않는다. 실행기는 임시 테이블만 만들며 운영 문서를 승인하지 않는다. 문서 해시·설정·선택 호출 수·임베딩 사용량·결과를 출력 파일에 남긴다. 모델 응답 변동으로 과거 결과와 달라질 수 있다. 새 CLI는 유료 호출 없이 사전 점검했고, 앞선 실호출 결과를 새 CLI의 재실행 결과로 주장하지 않는다.

실제 평가에서 선택된 R1~R3의 K04-06 ID를 문서 섹션에 대응시켜 참고 URL을 추출하고 `_as_evidence`에 전달했다. 세 경우 모두 선택 섹션의 URL 목록만 `references`에 유지되고 첫 주소가 `source_url`로 반환됐다. 문서 전체 URL 목록을 비교 대상으로 함께 공급했다. 기관명·제목은 시험용 대체값을 사용했으므로 실제 출처 메타데이터 정확성은 검증하지 않았다. 추가 외부 호출은 없었다. [결과](MA-05_selected_chunk_source_check_2026-12-14.json)는 실제 A06 응답이나 승인 DB 경로 검증으로 집계하지 않는다.
