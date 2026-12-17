"""Adapt prepared K01–K05 JSON records to the existing pending writer."""

from datetime import date, datetime, timezone

from agents.rag.embedding import MODEL, embed_texts
from agents.rag.ingest_pending import prepare_provenance, store_pending_document
from agents.rag.search import CHAT_CATEGORIES


def _timestamp(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def store_chat_draft(connection, record: dict, *, review: dict, embedding_version: str,
                     api_key: str, embed=embed_texts) -> tuple[str, bool]:
    """Store one versioned draft. Approval still belongs to the administrator."""
    metadata = record["metadata"]
    if metadata.get("approval_status") != "pending":
        raise ValueError("only pending manifests are accepted")
    category = metadata["category"]
    key = metadata["document_key"]
    checked_license = review.get("license_status", "pending_review")
    if checked_license not in ("pending_review", "verified"):
        raise ValueError("unknown license status")
    url = review["source_url"]
    effective_from = _timestamp(review.get("valid_from") or metadata.get("valid_from"))
    effective_to = _timestamp(review.get("valid_to") or metadata.get("valid_to"))
    festival_id = review.get("festival_id")
    if category != "festival_guide" and festival_id is not None:
        raise ValueError("common and app guides must have no festival ID")
    edition = {}
    if category == "festival_guide":
        begins = date.fromisoformat(review["edition_start_date"])
        if not festival_id or begins.year != metadata["event_year"]:
            raise ValueError("a matching festival occurrence is required")
        edition = {"event_year": begins.year, "edition_start_date": begins.isoformat()}
    app_version = review.get("app_version")
    bases = review.get("basis_sources")
    if category == "app_guide" and (not app_version or effective_from is None):
        raise ValueError("app guide requires deployment version and effective date")
    if checked_license == "verified":
        _, checked_sources, recheck = prepare_provenance(key, bases)
        if recheck is None or effective_from is None:
            raise ValueError("verified material needs effective and source review dates")
        if category == "app_guide" and url not in {source["url"] for source in checked_sources}:
            raise ValueError("the published app guide URL must be a reviewed basis source")
    chunks = record["chunks"]
    ids = [item["section_id"] for item in chunks]
    if not ids or len(ids) != len(set(ids)):
        raise ValueError("unique question sections are required")
    if any("region" in item and (category != "accessibility" or item["region"] != "seoul")
           for item in chunks):
        raise ValueError("invalid accessibility region")
    content = [item["content"] for item in chunks]
    vectors, _ = embed(content, api_key)
    return store_pending_document(
        connection, festival_id=festival_id, title=review["title"], category=CHAT_CATEGORIES[category],
        source_url=url, publisher=review.get("publisher") or metadata.get("publisher"),
        published_at=None, effective_from=effective_from, effective_to=effective_to,
        collected_at=datetime.now(timezone.utc), chunks=content, embeddings=vectors,
        embedding_model=MODEL, embedding_version=embedding_version, doc_key=key,
        basis_sources=bases, authored_by=metadata["author_type"], app_version=app_version,
        chunk_metadata=[{
            "section_id": item["section_id"], "knowledge_category": category,
            "document_version": metadata["document_version"], "scope": metadata["scope"],
            "license_status": checked_license,
            "source_urls": item["source_urls"] or ([url] if category == "app_guide" else []),
            **({"region": item["region"]} if "region" in item else {}),
            **edition,
        } for item in chunks],
    )


def main() -> None:
    import argparse
    import json
    import os
    from contextlib import closing
    from pathlib import Path

    from shared.db import session as sessions

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("review", type=Path, help="Reviewed record settings keyed by document_key")
    parser.add_argument("--embedding-version", required=True)
    args = parser.parse_args()
    api_key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not api_key:
        parser.error("OPENAI_API_KEY must be set")
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    reviewed = json.loads(args.review.read_text(encoding="utf-8"))
    records = {record["metadata"]["document_key"]: record for record in manifest}
    if not reviewed or not reviewed.keys() <= records.keys():
        parser.error("review must select existing document keys")
    with closing(sessions._service_engine().raw_connection()) as connection:
        for key, review in reviewed.items():
            document_id, created = store_chat_draft(
                connection, records[key], review=review, api_key=api_key,
                embedding_version=args.embedding_version,
            )
            print(key, document_id, "pending inserted" if created else "existing")


if __name__ == "__main__":
    main()
