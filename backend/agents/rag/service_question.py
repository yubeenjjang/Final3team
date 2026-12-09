"""Read-only bridge from a published festival to approved RAG evidence."""

from __future__ import annotations

import argparse
import json
import os
from contextlib import closing
from datetime import datetime, timezone

from agents.rag.answer_question import answer_app_guide_question, answer_festival_question
from api.festival_visibility import PUBLIC_FESTIVAL_SQL


def answer_published_festival_question(
    connection, *, festival_id: str, question: str, as_of: datetime,
    embedding_version: str, api_key: str, generate=None,
) -> dict:
    """Answer only for a festival visible in the public catalog."""
    if not festival_id or not festival_id.strip():
        raise ValueError("festival_id is required")
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT f.title FROM public.festivals f "
            f"WHERE f.festival_id = %s AND {PUBLIC_FESTIVAL_SQL}",
            (festival_id,),
        )
        festival = cursor.fetchone()
    if festival is None:
        return {
            "decision": "abstain",
            "answer": "공개된 축제 정보를 확인할 수 없습니다.",
            "citation_ids": [],
            "source_urls": [],
            "festival_id": festival_id,
        }
    return answer_festival_question(
        connection, festival_id=festival_id, selected_festival_name=festival[0],
        question=question, as_of=as_of, embedding_version=embedding_version,
        api_key=api_key, generate=generate,
    )


def answer_current_app_guide_question(
    connection, *, question: str, as_of: datetime,
    embedding_version: str, api_key: str, generate=None,
) -> dict:
    """Use only the server's configured guide version, never a client value."""
    app_version = os.environ.get("APP_GUIDE_VERSION", "").strip()
    if not app_version:
        raise ValueError("APP_GUIDE_VERSION must be configured on the server")
    return answer_app_guide_question(
        connection, app_version=app_version, question=question, as_of=as_of,
        embedding_version=embedding_version, api_key=api_key, generate=generate,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Check an approved RAG answer")
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument("--festival-id")
    scope.add_argument("--app-guide", action="store_true")
    parser.add_argument("--question", required=True)
    parser.add_argument("--embedding-version", required=True)
    args = parser.parse_args()

    from getpass import getpass

    import psycopg
    from sqlalchemy.exc import SQLAlchemyError

    from shared.config import load_db_settings
    from shared.db.connection import create_service_engine

    key = os.environ.get("OPENAI_API_KEY") or getpass("OpenAI API key (hidden): ")
    if not key.strip():
        raise SystemExit("OpenAI API key is required")
    settings = load_db_settings()
    engine = create_service_engine(settings, connect_args={
        "connect_timeout": 5,
        "options": "-c default_transaction_read_only=on",
    })
    try:
        with closing(engine.raw_connection()) as connection:
            common = {"question": args.question, "as_of": datetime.now(timezone.utc),
                      "embedding_version": args.embedding_version, "api_key": key}
            if args.app_guide:
                result = answer_current_app_guide_question(connection, **common)
            else:
                result = answer_published_festival_question(
                    connection, festival_id=args.festival_id, **common)
    except (psycopg.Error, SQLAlchemyError):
        raise SystemExit("RAG service database check failed; inspect DB connection and approved documents") from None
    finally:
        engine.dispose()
    print(json.dumps(result, ensure_ascii=False, default=str, indent=2))


if __name__ == "__main__":
    main()
