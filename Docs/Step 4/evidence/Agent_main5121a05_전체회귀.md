# 최신 main 반영 후 Agent 전체 회귀

## 기준

main 5121a05를 dayoung에 충돌 없이 병합한 8972c65에서 실행했다. main에 RAG 보완 ddb87f9와 복합 요청 e4498d9가 포함되는 것을 Git 조상 관계로 확인했다. safety_gate의 112 안내 마지막에는 안전해진 뒤 앱 신고 문구가 존재한다. 다른 담당자의 제품 코드를 따로 수정하지 않았다.

## 실행과 결과

WSL Python 3.14에서 기존 모의 Agent 시험 전체를 실행했다.

```bash
python -m pytest backend/tests/agents -q --tb=short
```

**464 passed, 1 warning, 39 subtests passed in 6.61s**. 기존 OpenTelemetry 사용 중단 경고와 pytest-asyncio 루프 범위 안내가 있었다. 실제 모델·외부 공급원·공용 DB 호출은 없었다. 이는 main 단독 시험이 아니라 최신 main과 개인 브랜치의 통합 상태에 대한 결과다.

긴급 안내 순서, 인파 호흡 곤란의 119 분기, 복합 추천, RAG 일반 검색·출처 경계, Supervisor 및 Healing Agent 준비 경로의 기존 회귀를 포함한다. 각 경로의 실제 화면·배포 워커·실제 모델 검증을 대신하지 않는다. 과거 별도 실행 통과 수와 합산하지 않는다.

## 남은 확인을 구분

- RAG 보완·복합 요청·긴급 안내 복원: main 코드 반영 및 위 모의 전체 회귀 확인. 코드 병합 대기 아님.
- 실제 A06 워커·DB·브라우저 출처 및 귀가 연결: 화면 담당자와 실제 연속 확인 별도.
- Auto-Healing: yubeen 0a776e44의 공통 정책·Redis 복원·실제 300초 재선점 증빙은 별도 보존. 원본 통합 시험 1건 실패는 유빈님 확인 대기이며 전체 완료로 표시하지 않는다.
- JBB: 기존 실제 모델 235건은 b52de51 고정 결과로 유지. 최종 지시문 기준 새 호출은 태경님 담당이며 여기서 실행하지 않았다.
## 최신 통합 코드의 격리 DB 후속 확인

위 회귀 이후 dayoung 6630db8의 backend와 같은 커밋의 Docs/Step 2/db·rag를 별도 임시 폴더에 추출했다. PostgreSQL 17 pgvector tmpfs 컨테이너를 새로 만들고 마이그레이션 실행기로 39개 SQL을 적용했다. TEST_DB_URL·TEST_DB_APP_URL을 시험 전용 DB로 연결했다. 각 실행 종료 시 컨테이너를 정리했다. 실제 .env·공용 DB·실제 모델·외부 경로 공급원은 사용하지 않았다.

### A06·RAG

```bash
python -m pytest backend/tests/api/test_assistant_rag_postgres.py backend/tests/agents/test_rag_public_boundary.py -q --tb=short
```

**12 passed, 1 warning in 3.74s**. 승인 문서의 실제 A06 큐·권한·출처 반환과 검토용 조회 분리를 확인했다. 기존 경계 8건도 포함돼 있어 앞선 464건과 합산하지 않는다. 모든 12건이 DB 접근 시험이라는 뜻은 아니다. 모델·임베딩은 고정 응답이다.

### A06·A04/A05 귀가 연결

```bash
python -m pytest backend/tests/api/test_assistant_route_postgres.py backend/tests/api/test_assistant_internal_route.py backend/tests/api/test_assistant_supervisor_tools.py -q --tb=short
```

**52 passed, 1 warning in 6.77s**. 실제 격리 DB 등록·같은 실행 재시도·동시 등록, 후속 상태 조회·소유자/대화 접근 제한과 내부 인증 도구 주입 시험을 포함한다. 목적지 처리의 메모리 대체 시험도 포함되므로 전부 실제 Redis 시험으로 표현하지 않는다. 같은 파일의 토큰·개인정보 출력 차단·실패 상태 구분 회귀도 통과했다.

두 실행 모두 기존 OpenTelemetry 경고 1건과 pytest-asyncio 루프 범위 안내가 있었다. 실제 화면 렌더링, 배포된 워커 컨테이너, 실제 지도 공급원 성능, 실제 LLM의 도구 선택은 검증하지 않았다. 브라우저에서 끝까지 확인한 사용자 시연으로 집계하지 않는다.