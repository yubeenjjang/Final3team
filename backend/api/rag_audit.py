"""현재 유효한 RAG 승인 문서를 A85 승인 검사와 같은 기준으로 점검합니다."""

import argparse
import json
from collections.abc import Sequence

from sqlalchemy.exc import TimeoutError as DBPoolTimeout

from api.errors import ApiError
from api.repositories.rag_documents import postgres_store


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m api.rag_audit",
        description=__doc__,
        epilog=("저장소의 backend/에서 서비스 DB 연결 설정으로 실행합니다. "
                "읽기 전용 트랜잭션을 사용하며 문서 ID·문서 키·청크 번호·사유만 JSON 배열로 출력합니다. "
                "발견 건이 없으면 []를 출력합니다. 점검 성공은 종료 코드 0, DB 오류는 1입니다."),
    )
    parser.parse_args(argv)
    try:
        issues = list(postgres_store.audit_active_content())
    except (ApiError, DBPoolTimeout):
        parser.exit(1, "RAG 문서 점검을 완료하지 못했습니다. 서비스 DB 연결 설정을 확인해 주세요.\n")
    print(json.dumps(issues, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
