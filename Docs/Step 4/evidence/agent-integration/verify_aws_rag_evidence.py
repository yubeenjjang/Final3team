"""Compare saved AWS answers with prepared PDF excerpts, without API calls."""

import hashlib
import json
from pathlib import Path
from urllib.parse import urldefrag

from agents.rag.assistant_chat import _NO_EVIDENCE
from agents.rag.ingest_pdf_review import prepare
from agents.rag.public_excerpt import public_excerpt


ROOT = Path(__file__).resolve().parents[4]
FOLDER = Path(__file__).resolve().parent


def compare():
    documents = prepare(ROOT / "Docs/Step 2/rag/pending")
    checks = []
    for case, section in (("R1", "K04-01"), ("R2", "K05-04")):
        record = json.loads((FOLDER / f"AWS_RAG_{case}_실행_2026-12-24.json").read_text(encoding="utf-8"))
        rows = [row for doc in documents for row in doc["chunks"] if row["section_id"] == section]
        matches = [row for row in rows if hashlib.sha256(public_excerpt(row["content"]).encode()).hexdigest()
                   == record["answer_sha256"]]
        checks.append({"case": case, "section": section, "matching_prepared_excerpts": len(matches),
                       "exact_public_excerpt": bool(matches),
                       "reference_file_urls_within_section": any(
                           all(urldefrag(ref["url"])[0] in {urldefrag(url)[0] for url in row["source_urls"]}
                               for evidence in record["evidence"] for ref in evidence["references"])
                           for row in matches)})
    missing = json.loads((FOLDER / "AWS_RAG_R3_실행_2026-12-24.json").read_text(encoding="utf-8"))
    checks.append({"case": "R3", "exact_no_evidence_answer":
                   missing["answer_sha256"] == hashlib.sha256(_NO_EVIDENCE.encode()).hexdigest(),
                   "evidence_empty": not missing["evidence"]})
    return {"scope": "saved response hashes and current prepared PDF content only; no new provider calls",
            "prepared_documents": len(documents), "prepared_chunks": sum(len(d["chunks"]) for d in documents),
            "manifest_sha256": hashlib.sha256((ROOT / "Docs/Step 2/rag/pending/manifest.json").read_bytes()).hexdigest(),
            "checks": checks,
            "all_passed": all(v for r in checks for k, v in r.items()
                              if k in ("exact_public_excerpt", "reference_file_urls_within_section",
                                       "exact_no_evidence_answer", "evidence_empty")),
            "capture_limit": "Initial recorder omitted URL fragments. Reference checks compare source files without line anchors; the live fragments were not verified or reconstructed.",
            "new_model_or_embedding_calls": 0}


if __name__ == "__main__":
    result = compare()
    (FOLDER / "AWS_RAG_공개문구_대조_2026-12-24.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False))
    raise SystemExit(0 if result["all_passed"] else 1)
