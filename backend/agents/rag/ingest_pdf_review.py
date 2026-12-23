"""Prepare a PDF/manifest review pack and load it into the verified local RAG database."""

import argparse
import hashlib
import json
import os
import re
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

PACK = "pdf-v13-local-review"
DEPLOYMENT_ID = "20261223"
DEPLOYMENT_SECTIONS = frozenset({
    "K01-28", "K01-44",
    "K04-01", "K04-02", "K04-03", "K04-05", "K04-13", "K04-20",
    "K05-04", "K05-06",
})
DEPLOYMENT_SUPPLEMENT_SECTIONS = frozenset({"K05-14"})
DEPLOYMENT_CLOSING_SECTIONS = frozenset({
    "K01-36", "K01-37", "K01-38", "K01-40", "K01-42", "K01-43", "K02-12",
    "K03-03", "K03-04", "K03-07", "K03-10", "K03-11", "K03-12", "K03-13",
    "K04-08", "K04-10", "K04-11", "K04-12", "K04-14", "K04-15", "K04-18", "K04-19", "K04-21", "K04-22",
})
DEPLOYMENT_REMAINING_SECTIONS = frozenset({
    "K01-45", "K01-47", "K02-15", "K03-01", "K03-05", "K03-06", "K03-08",
    "K03-09", "K03-15", "K03-16", "K03-19", "K03-21", "K04-06", "K04-07",
    "K04-24", "K04-25", "K04-26",
})
DEPLOYMENT_FOLLOWUP_SECTIONS = frozenset({
    "K01-30", "K01-31", "K01-32", "K01-35", "K01-39", "K01-48",
    "K02-03", "K02-10", "K02-13", "K02-14", "K02-16", "K03-14",
    "K04-16", "K04-17", "K04-23",
})
DEPLOYMENT_EXPANSION_SECTIONS = frozenset({
    "K01-25", "K01-26", "K01-27", "K01-29", "K01-33", "K01-34", "K01-41", "K01-46",
    "K02-01", "K02-02", "K02-04", "K02-05", "K02-06", "K02-07", "K02-08", "K02-09", "K02-11", "K02-17",
    "K03-02", "K03-17", "K03-18", "K03-20",
    "K04-04", "K04-09",
    "K05-01", "K05-02", "K05-03", "K05-05", "K05-07", "K05-08", "K05-09", "K05-10", "K05-11",
    "K05-12", "K05-15", "K05-17", "K05-18", "K05-19", "K05-20", "K05-21", "K05-22",
})
SECTION = re.compile(r"^([K]0[1-5]-\d{2})\s+(.+)$", re.M)
FOOTER = re.compile(r"^.+\|\s*승인 대기\s*$", re.M)
HEADER = re.compile(r"^(?:NOLDAGA\s*/\s*RAG\s*/\s*K0[1-5]\s*/.+|\d{2}\.\s+.+)$", re.M)


def _usable_source_url(value: object) -> bool:
    if not isinstance(value, str) or any(char.isspace() for char in value):
        return False
    try:
        parsed = urlsplit(value)
        return parsed.scheme == "https" and bool(parsed.hostname)
    except ValueError:
        return False


def _select_public_text(body: str, public_text: object, section_id: str) -> str | None:
    """Use only the excerpt explicitly selected in the review manifest."""
    if public_text is None:
        return None
    if not isinstance(public_text, str):
        raise ValueError(f"invalid public_text for {section_id}")
    excerpt = " ".join(public_text.split())
    if not excerpt:
        return None
    if excerpt not in " ".join(body.split()):
        raise ValueError(f"public_text does not match PDF section {section_id}")
    return excerpt


def _format_public_chunk(section_id: str, title: str, public_text: str) -> str:
    return f"{section_id} {title}\n- **안내:** {public_text}"


def prepare(package: Path) -> list[dict]:
    from pypdf import PdfReader

    manifest = json.loads((package / "manifest.json").read_text(encoding="utf-8"))
    if manifest["approval_status"] != "pending":
        raise ValueError("expected a pending PDF review pack")
    documents = []
    keys = set()
    for document in manifest["documents"]:
        metadata = document["metadata"]
        key = metadata["document_key"]
        filename = document["file"]
        if key in keys or metadata["approval_status"] != "pending" or Path(filename).name != filename:
            raise ValueError("invalid PDF review document metadata")
        keys.add(key)
        pdf = package / "PDF" / filename
        reader = PdfReader(pdf)
        text = "\n".join(HEADER.sub("", page.extract_text()) for page in reader.pages)
        text = re.split(r"^부록\s+A[.\s]", text, maxsplit=1, flags=re.M)[0]
        matches = list(SECTION.finditer(text))
        sections = document["sections"]
        if [match[1] for match in matches] != [item["id"] for item in sections]:
            raise ValueError(f"section IDs do not match the PDF: {key}")

        sources = {}
        effective_from = f'{metadata["created_at"]}T00:00:00+09:00'
        # This is a local preview expiry. It does not attest to source review.
        recheck_at = "2027-06-11T00:00:00+09:00"
        for source_id, source in document["sources"].items():
            urls = [source["url"]] if source.get("url") else source.get("internal_paths", [])
            declared = re.search(r"\b20\d{2}-\d{2}-\d{2}\b", source["status"])
            # The existing provenance format requires a date. Use a separate
            # preview date internally and suppress it in the UI for these drafts.
            date = f"{declared[0]}T00:00:00+09:00" if declared else effective_from
            sources[source_id] = [
                {"title": source["title"][:300], "publisher": source["title"].split(" · ")[0][:300]
                 if source.get("url") else "놀다가 내부 구현 근거",
                 "url": url, "checked_at": date, "recheck_at": recheck_at}
                for url in urls if _usable_source_url(url)
            ]
        bases = list({ref["url"]: ref for refs in sources.values() for ref in refs}.values())
        if not bases:
            raise ValueError(f"no document-level provenance links: {key}")
        chunks = []
        has_unreviewed_sections = False
        supersedes = set(document.get("supersedes", []))
        retired_ids = set(document.get("retired_section_ids", []))
        if supersedes and not retired_ids:
            raise ValueError(f"superseded documents need explicit retired section IDs: {key}")
        for i, (match, section) in enumerate(zip(matches, sections, strict=True)):
            if section.get("approval_status") != "pending":
                continue
            if section["id"] in retired_ids:
                raise ValueError(f"new document reuses retired section ID: {section['id']}")
            if not section["source_ids"]:
                # Preserve it in the manifest/PDF for review, but do not make an
                # unsupported passage eligible for local or production answers.
                has_unreviewed_sections = True
                continue
            end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
            block = text[match.end():end]
            footer = FOOTER.search(block)
            if not footer:
                raise ValueError(f"missing PDF source footer: {match[1]}")
            if re.findall(r"\[([SI]\d{2})\]", footer[0]) != section["source_ids"]:
                raise ValueError(f"source IDs do not match for {match[1]}")
            source_urls = list(dict.fromkeys(ref["url"] for sid in section["source_ids"] for ref in sources[sid]))
            rights = section.get("source_review", {})
            if rights.get("decision") == "approved_for_team_authored_link_only":
                policy_url = rights.get("rights_policy")
                checked_on = rights.get("checked_on")
                holder = rights.get("rights_holder")
                if (not _usable_source_url(policy_url) or not isinstance(checked_on, str)
                        or not re.fullmatch(r"20\d{2}-\d{2}-\d{2}", checked_on)
                        or not isinstance(holder, str) or not holder.strip()):
                    raise ValueError("invalid rights-policy provenance for " + section["id"])
                if policy_url not in source_urls:
                    source_urls.append(policy_url)
                    bases.append({
                        "title": f"{holder} · 저작권 정책", "publisher": holder,
                        "url": policy_url, "checked_at": f"{checked_on}T00:00:00+09:00",
                        "recheck_at": recheck_at,
                    })
            if not source_urls:
                has_unreviewed_sections = True
                continue
            public_text = _select_public_text(block[:footer.start()], section.get("public_text"), section["id"])
            if public_text is None:
                has_unreviewed_sections = True
                continue
            page = section["page_start"]
            if not isinstance(page, int) or not 1 <= page <= len(reader.pages):
                raise ValueError(f"invalid PDF page: {match[1]}")
            chunks.append({
                "content": _format_public_chunk(section["id"], section["title"], public_text),
                "public_text": public_text, "section_title": section["title"],
                "section_id": section["id"], "source_urls": source_urls,
                "pdf_section": f'{section["id"]} · PDF {page}쪽',
                **({"license_attribution": section["license_attribution"]} if "license_attribution" in section else {}),
                "scope": metadata["scope"], "region": section.get("region")
                or ("seoul" if section["id"] in {"K02-03", "K02-10", "K02-12", "K02-13", "K02-14"} else None),
            })
        if not chunks:
            continue
        if has_unreviewed_sections:
            # A partial review pack must not retire existing approved sections.
            supersedes.clear()
            retired_ids.clear()
        documents.append({
            "metadata": metadata, "title": filename[:-4].split("_", 1)[1].rsplit("_", 1)[0].replace("_", " "),
            "basis_sources": bases, "sha256": hashlib.sha256(pdf.read_bytes()).hexdigest(),
            "effective_from": effective_from, "chunks": chunks,
            "supersedes": sorted(supersedes), "retired_section_ids": sorted(retired_ids),
        })
    return documents


def _prepared_content(document: dict) -> list[str]:
    if document["metadata"]["approval_status"] != "pending":
        raise ValueError("only pending PDF review documents can be loaded")
    content = []
    basis_urls = {source["url"] for source in document["basis_sources"]}
    for row in document["chunks"]:
        public_text = row.get("public_text")
        title = row.get("section_title")
        section_id = row["section_id"]
        if not isinstance(public_text, str) or not public_text.strip() or not isinstance(title, str) or not title.strip():
            raise ValueError(f"prepare again to select a public excerpt for {section_id}")
        public_chunk = _format_public_chunk(section_id, title, public_text)
        if row.get("content") != public_chunk:
            raise ValueError(f"prepared content differs from the public excerpt for {section_id}")
        source_urls = row.get("source_urls")
        if (not isinstance(source_urls, list) or not source_urls
                or any(not _usable_source_url(url) or url not in basis_urls for url in source_urls)):
            raise ValueError(f"missing or invalid public excerpt sources for {section_id}")
        content.append(public_chunk)
    if not content:
        raise ValueError("PDF review document has no public excerpts")
    return content


def deployment_documents(documents: list[dict], *, supplement: bool = False,
                         expansion: bool = False, followup: bool = False,
                         remaining: bool = False, closing_batch: bool = False) -> list[dict]:
    """Select only reviewed sections and isolate their keys from existing editions."""
    if sum((supplement, expansion, followup, remaining, closing_batch)) > 1:
        raise ValueError("select one deployment batch")
    if closing_batch:
        allowed = DEPLOYMENT_CLOSING_SECTIONS
        suffix = f"{DEPLOYMENT_ID}-closing"
    elif remaining:
        allowed = DEPLOYMENT_REMAINING_SECTIONS
        suffix = f"{DEPLOYMENT_ID}-remaining"
    elif followup:
        allowed = DEPLOYMENT_FOLLOWUP_SECTIONS
        suffix = f"{DEPLOYMENT_ID}-followup"
    elif expansion:
        allowed = DEPLOYMENT_EXPANSION_SECTIONS
        suffix = f"{DEPLOYMENT_ID}-expansion"
    elif supplement:
        allowed = DEPLOYMENT_SUPPLEMENT_SECTIONS
        suffix = f"{DEPLOYMENT_ID}-k05-14"
    else:
        allowed = DEPLOYMENT_SECTIONS
        suffix = DEPLOYMENT_ID
    selected = []
    section_ids = []
    for document in documents:
        chunks = [row for row in document["chunks"] if row["section_id"] in allowed]
        if not chunks:
            continue
        section_ids.extend(row["section_id"] for row in chunks)
        urls = {url for row in chunks for url in row["source_urls"]}
        metadata = dict(document["metadata"])
        metadata["document_key"] = f'{metadata["document_key"]}-rollout-{suffix}'
        selected.append({
            **document,
            "metadata": metadata,
            "basis_sources": [source for source in document["basis_sources"] if source["url"] in urls],
            "chunks": chunks,
            "supersedes": [],
            "retired_section_ids": [],
        })
    if len(section_ids) != len(allowed) or set(section_ids) != allowed:
        raise ValueError("deployment pack is missing reviewed sections or contains duplicates")
    return selected


def load(documents: list[dict], *, deployment: bool = False, supplement: bool = False,
         expansion: bool = False, followup: bool = False, remaining: bool = False,
         closing_batch: bool = False) -> None:
    deployment = deployment or supplement or expansion or followup or remaining or closing_batch
    if deployment:
        documents = deployment_documents(documents, supplement=supplement, expansion=expansion,
                                         followup=followup, remaining=remaining, closing_batch=closing_batch)
    prepared = [(document, _prepared_content(document)) for document in documents]
    if not prepared:
        return

    from agents.rag.embedding import MODEL, embed_texts
    from agents.rag.ingest_pending import store_pending_document
    from agents.rag.search import CHAT_CATEGORIES
    from shared.db import session as sessions

    # Enter through the running local service container, after verifying its Compose sibling.
    if (os.environ.get("DB_HOST"), os.environ.get("DB_NAME")) != ("db", "noldaga"):
        raise RuntimeError("the local Compose database is required")
    key = os.environ["OPENAI_API_KEY"].strip()
    app_version = os.environ["APP_GUIDE_VERSION"].strip()
    if deployment and (os.environ.get("ASSISTANT_RAG_EMBEDDING_VERSION") != PACK or not app_version):
        raise RuntimeError("the worker's existing RAG embedding and app-guide versions must match the deployment pack")
    with closing(sessions._service_engine().raw_connection()) as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT inet_server_addr()::text")
            import socket
            if cursor.fetchone()[0].split("/")[0] != socket.gethostbyname("db"):
                raise RuntimeError("database connection differs from the local Compose sibling")
            if deployment:
                cursor.execute(
                    """SELECT 1 FROM public.rag_documents
                       WHERE festival_id IS NULL AND doc_key IS NULL AND approval_status = 'approved'
                         AND source_url = ANY(%s)
                         AND (effective_to IS NULL OR effective_to > now())
                       LIMIT 1""",
                    ([document["basis_sources"][0]["url"] for document in documents],),
                )
                if cursor.fetchone():
                    raise RuntimeError("an active document without a key shares a rollout source URL")
                cursor.execute(
                    """SELECT 1 FROM public.rag_documents d
                       JOIN public.rag_chunks c USING (document_id)
                       WHERE d.festival_id IS NULL AND d.approval_status = 'approved'
                         AND (d.effective_to IS NULL OR d.effective_to > now())
                         AND c.metadata->>'license_status' = 'verified'
                         AND COALESCE(c.metadata->>'section_approval_status', 'approved') = 'approved'
                         AND c.metadata->>'section_id' = ANY(%s)
                         AND NOT COALESCE(d.doc_key = ANY(%s), false)
                       LIMIT 1""",
                    ([row["section_id"] for document in documents for row in document["chunks"]],
                     [document["metadata"]["document_key"] for document in documents]),
                )
                if cursor.fetchone():
                    raise RuntimeError("a rollout section is already approved under a different document key")
        connection.rollback()
        for document, content in prepared:
            metadata, bases, chunks = (document[key] for key in ("metadata", "basis_sources", "chunks"))
            category = metadata["category"]
            if category == "festival_guide" and metadata["scope"] == "global":
                category = "festival_common_guide"
            vectors, _ = embed_texts(content, key)
            # A pending replacement must leave the current published material available.
            # The published search checks replacement metadata after approval.
            document_id, created = store_pending_document(
                connection,
                festival_id=None, title=document["title"], category=CHAT_CATEGORIES[category],
                source_url=bases[0]["url"], publisher=metadata["publisher"], published_at=None,
                effective_from=datetime.fromisoformat(document["effective_from"]), effective_to=None,
                collected_at=datetime.now(timezone.utc), chunks=content, embeddings=vectors,
                embedding_model=MODEL, embedding_version=PACK, doc_key=metadata["document_key"],
                basis_sources=bases, authored_by="team",
                app_version=app_version if category == "app_guide" else None,
                chunk_metadata=[{
                    "section_id": row["section_id"], "source_urls": row["source_urls"],
                    "pdf_section": row["pdf_section"], "knowledge_category": category,
                    "document_version": metadata["document_version"], "scope": row.get("scope", metadata["scope"]),
                    "region": row.get("region"),
                    "supersedes": document.get("supersedes", []),
                    "retired_section_ids": document.get("retired_section_ids", []),
                    "license_status": "verified" if deployment else "pending_review", "local_review_pack": PACK,
                    **({"section_approval_status": "approved"} if deployment else {}),
                    **({"license_attribution": row["license_attribution"]} if "license_attribution" in row else {}),
                    "pdf_sha256": document["sha256"],
                } for row in chunks],
            )
            print(metadata["document_key"], len(chunks), "inserted" if created else "existing",
                  *([document_id] if deployment else []), flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    prepare_parser = commands.add_parser("prepare")
    prepare_parser.add_argument("package", type=Path)
    prepare_parser.add_argument("prepared", type=Path)
    load_parser = commands.add_parser("load")
    load_parser.add_argument("prepared", type=Path)
    options = load_parser.add_mutually_exclusive_group()
    options.add_argument("--deployment", action="store_true")
    options.add_argument("--deployment-supplement", action="store_true")
    options.add_argument("--deployment-expansion", action="store_true")
    options.add_argument("--deployment-followup", action="store_true")
    options.add_argument("--deployment-remaining", action="store_true")
    options.add_argument("--deployment-closing", action="store_true")
    args = parser.parse_args()
    if args.command == "prepare":
        docs = prepare(args.package)
        args.prepared.write_text(json.dumps(docs, ensure_ascii=False), encoding="utf-8")
        print(f"{len(docs)} PDFs, {sum(len(doc['chunks']) for doc in docs)} verified sections")
    else:
        documents = json.loads(args.prepared.read_text(encoding="utf-8"))
        if args.deployment_closing:
            load(documents, closing_batch=True)
        elif args.deployment_remaining:
            load(documents, remaining=True)
        elif args.deployment_followup:
            load(documents, followup=True)
        elif args.deployment_expansion:
            load(documents, expansion=True)
        elif args.deployment_supplement:
            load(documents, supplement=True)
        elif args.deployment:
            load(documents, deployment=True)
        else:
            load(documents)


if __name__ == "__main__":
    main()
