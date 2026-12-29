"""Reproducibly generate the 2026-12-29 review supplement PDFs and update manifest.json."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

PENDING = Path(__file__).resolve().parent / "pending"
SPEC_PATH = PENDING / "review_supplement_20261229.json"
MANIFEST_PATH = PENDING / "manifest.json"
PDF_DIR = PENDING / "PDF"
FONT_CANDIDATES = [
    Path("/mnt/c/Windows/Fonts/malgun.ttf"),
    Path("/usr/share/fonts/truetype/nanum/NanumGothic.ttf"),
]


def _register_korean_font() -> str:
    for candidate in FONT_CANDIDATES:
        if candidate.exists():
            pdfmetrics.registerFont(TTFont("NoldagaKo", str(candidate)))
            return "NoldagaKo"
    raise FileNotFoundError("Korean TTF font not found")


def build_pdf(doc_spec: dict, font_name: str) -> tuple[Path, str]:
    pdf_path = PDF_DIR / doc_spec["file"]
    title_style = ParagraphStyle("TitleKo", fontName=font_name, fontSize=14, leading=20, spaceAfter=8)
    sec_style = ParagraphStyle("SecKo", fontName=font_name, fontSize=11, leading=16, spaceBefore=10, spaceAfter=4)
    body_style = ParagraphStyle("BodyKo", fontName=font_name, fontSize=10, leading=15, spaceAfter=4)
    footer_style = ParagraphStyle("FooterKo", fontName=font_name, fontSize=9, leading=13, spaceAfter=10)

    story = [
        Paragraph(doc_spec["doc_title"], title_style),
        Spacer(1, 3 * mm),
    ]
    for sec in doc_spec["sections"]:
        story.append(Paragraph(f"{sec['id']} {sec['title']}", sec_style))
        story.append(Paragraph(f"- 안내: {sec['public_text']}", body_style))
        if "license_attribution" in sec:
            story.append(Paragraph(f"- 출처 귀속: {sec['license_attribution']['adaptation_notice']}", body_style))
        src_tags = " ".join(f"[{sid}]" for sid in sec["source_ids"])
        story.append(Paragraph(f"근거: {src_tags} | 승인 대기", footer_style))

    pdf = SimpleDocTemplate(
        str(pdf_path),
        pagesize=A4,
        leftMargin=20 * mm,
        rightMargin=20 * mm,
        topMargin=20 * mm,
        bottomMargin=20 * mm,
    )
    pdf.build(story)
    return pdf_path, hashlib.sha256(pdf_path.read_bytes()).hexdigest()


def main() -> None:
    font_name = _register_korean_font()
    spec = json.loads(SPEC_PATH.read_text(encoding="utf-8"))
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    existing_keys = {d["metadata"]["document_key"] for d in manifest["documents"]}

    for doc_spec in spec["documents"]:
        pdf_path, sha256 = build_pdf(doc_spec, font_name)
        entry = {
            "document_key": doc_spec["document_key"],
            "file": doc_spec["file"],
            "metadata": doc_spec["metadata"],
            "records": [],
            "sources": doc_spec["sources"],
            "sections": [
                {k: v for k, v in s.items() if k != "replaces"}
                for s in doc_spec["sections"]
            ],
            "page_count": 1,
            "sha256": sha256,
            "supersedes": doc_spec["supersedes"],
            "retired_section_ids": doc_spec["retired_section_ids"],
        }
        if doc_spec["document_key"] in existing_keys:
            manifest["documents"] = [
                entry if d["metadata"]["document_key"] == doc_spec["document_key"] else d
                for d in manifest["documents"]
            ]
        else:
            manifest["documents"].append(entry)
        print(f"BUILT {pdf_path.name} sha256={sha256[:12]} sections={[s['id'] for s in doc_spec['sections']]}")

    MANIFEST_PATH.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"MANIFEST_UPDATED total_documents={len(manifest['documents'])}")


if __name__ == "__main__":
    main()
