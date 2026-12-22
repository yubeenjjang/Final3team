import json
import sys
from types import SimpleNamespace

import pytest

from agents.rag.ingest_pdf_review import load, prepare


PUBLIC_TEXT = "축제 운영 시간은 주최 측 공지에서 확인해요."
INTERNAL_NOTE = "검토 메모: 이 문장은 내부 검토에만 사용해요."
SOURCE_URL = "https://example.org/festival"


@pytest.fixture
def pdf_pack(tmp_path, monkeypatch):
    def make_pack(*, public_text=PUBLIC_TEXT, replaces=False, second_excerpt=None):
        filename = "K05_축제안내_v1.0.pdf"
        pdf_dir = tmp_path / "PDF"
        pdf_dir.mkdir()
        (pdf_dir / filename).write_bytes(b"mock PDF")
        sections = [
            {
                "id": "K05-01", "title": "운영 시간 확인", "page_start": 1,
                "approval_status": "pending", "source_ids": ["S01"],
                "review_note": INTERNAL_NOTE,
            },
            {
                "id": "K05-02", "title": "운영 장소 확인", "page_start": 1,
                "approval_status": "pending", "source_ids": ["S01"],
            },
        ]
        if public_text is not None:
            sections[0]["public_text"] = public_text
        if second_excerpt is not None:
            sections[1]["public_text"] = second_excerpt
        document = {
            "file": filename,
            "metadata": {
                "document_key": "app-guide-ko", "category": "app_guide", "scope": "global",
                "approval_status": "pending", "created_at": "2026-12-22",
                "document_version": "1.0", "publisher": "축제 운영팀",
            },
            "sources": {
                "S01": {"title": "공식 운영 공지", "url": SOURCE_URL, "status": "확인"},
            },
            "sections": sections,
        }
        if replaces:
            document["supersedes"] = ["previous-app-guide"]
            document["retired_section_ids"] = ["K05-03"]
        (tmp_path / "manifest.json").write_text(
            json.dumps({"approval_status": "pending", "documents": [document]}), encoding="utf-8",
        )
        page = (
            "K05-01 운영 시간 확인\n축제 운영 시간은 주최 측\n공지에서 확인해요.\n"
            f"{INTERNAL_NOTE}\n참고 근거: [S01] | 승인 대기\n"
            "K05-02 운영 장소 확인\n운영 장소는 공식 지도에서 확인해요.\n참고 근거: [S01] | 승인 대기\n"
        )
        monkeypatch.setitem(sys.modules, "pypdf", SimpleNamespace(
            PdfReader=lambda _: SimpleNamespace(pages=[SimpleNamespace(extract_text=lambda: page)]),
        ))
        return tmp_path

    return make_pack


def test_prepare_keeps_public_excerpt_and_its_source_but_not_review_note(pdf_pack):
    prepared = prepare(pdf_pack())
    [document] = prepared
    [chunk] = document["chunks"]

    assert chunk["content"] == f"K05-01 운영 시간 확인\n- **안내:** {PUBLIC_TEXT}"
    assert chunk["public_text"] == PUBLIC_TEXT
    assert chunk["source_urls"] == [SOURCE_URL]
    assert chunk["pdf_section"] == "K05-01 · PDF 1쪽"
    assert document["metadata"]["approval_status"] == "pending"
    assert INTERNAL_NOTE not in json.dumps(prepared, ensure_ascii=False)


def test_prepare_does_not_export_sections_without_public_text(pdf_pack):
    assert prepare(pdf_pack(public_text=None)) == []
    load([])


def test_prepare_rejects_an_excerpt_missing_from_the_pdf(pdf_pack):
    with pytest.raises(ValueError, match="public_text does not match PDF section K05-01"):
        prepare(pdf_pack(public_text="원본에 없는 시간 안내"))


def test_partial_preparation_cannot_retire_existing_approved_sections(pdf_pack):
    [document] = prepare(pdf_pack(replaces=True))

    assert len(document["chunks"]) == 1
    assert document["supersedes"] == []
    assert document["retired_section_ids"] == []


@pytest.mark.parametrize("legacy", [True, False])
def test_load_rejects_old_or_modified_prepared_body_before_database_access(pdf_pack, legacy):
    prepared = prepare(pdf_pack())
    chunk = prepared[0]["chunks"][0]
    chunk["content"] += "\n" + INTERNAL_NOTE
    if legacy:
        del chunk["public_text"]

    with pytest.raises(ValueError, match="prepare again|prepared content differs"):
        load(prepared)
