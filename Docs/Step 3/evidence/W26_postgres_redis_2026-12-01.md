# W26 A06 PostgreSQL·Redis 연속 질문 시험 — 2026-12-01

- 코드 커밋: `dayoung 113754d`
- 실행 환경: macOS, Python 3.14.7, 일회용 `pgvector/pgvector:pg17` PostgreSQL, 일회용 `redis:7-alpine`
- DB 준비: 마이그레이션 001~030 적용, `noldaga_app` 시험 비밀번호 설정
- 명령: `python -m pytest tests/api/test_assistant_conversation_postgres_redis.py -q -rs` (`backend/`에서 가상환경 Python 사용)
- 결과: **1 passed, 17 warnings in 0.22s**. 경고는 LangSmith의 Python 3.14 관련 DeprecationWarning이다.

시험은 실제 PostgreSQL A06 등록·대화 소유권 검사·작업 claim/load/finish와 실제 Redis 저장·재조회·7일 TTL을 연결했다. 같은 사용자의 후속 질문에 축제 ID가 이어지고, 명시적으로 축제를 바꾸면 새 ID가 이어지며, 다른 사용자의 대화 이어쓰기는 403으로 거절되는 것을 검사했다.

답변은 고정 시험값이다. OpenAI 모델 호출, 예진님 자연어 챗봇, 화면, 동시 요청의 선택 순서, Redis 장애 복구는 이 시험에 포함되지 않았다. 일회용 컨테이너 종료는 사용자 확인 전이다.

## 같은 대화의 겹친 요청 순서

- 코드 커밋: `dayoung ba51267`
- 명령: `python -m pytest tests/api/test_assistant_conversation_postgres_redis.py -q -rs` (`backend/`에서 가상환경 Python 사용)
- 실행 환경: macOS, Python 3.14.7, 일회용 PostgreSQL 17·Redis 7, 마이그레이션 001~030 적용
- Mac 터미널 결과: **1 passed, 17 warnings in 0.29s**. LangSmith의 Python 3.14 관련 경고 17개가 출력됐다.

기존 A06 등록·소유권·Redis 저장 시험에 같은 대화의 겹친 요청을 추가했다. 축제 B로 변경하는 작업을 claim한 상태에서 뒤따른 후속 질문은 claim되지 않았고, 변경 작업을 finish한 뒤에야 후속 질문이 claim되어 Redis의 B를 읽었다. 큐는 같은 대화의 앞선 queued/retrying/running 작업이 있는 동안 뒤 작업을 선택하지 않는다. 답변은 고정 시험값이며 실제 동시 워커 프로세스의 경합·모델·화면은 이 실행에서 확인하지 않았다.

## Redis 초기화 오류 회귀 시험

- 코드 커밋: `dayoung 9a8fc10`
- 명령: `python -m pytest tests/api/test_assistant_conversation_redis_failure.py -q` (`backend/`에서 가상환경 Python 사용)
- Mac 실행 결과: **2 passed, 17 warnings in 0.13s**. Redis 클라이언트 생성 실패를 주입했을 때 명시적 축제 ID는 유지하고, 명시된 ID가 없으면 임의의 선택을 만들지 않는 두 사례다. DB·Redis 컨테이너 없이 실행한 단위 시험이다.
