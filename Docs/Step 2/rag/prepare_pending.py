"""Convert the five reviewed-format Markdown drafts to a pending JSON manifest.

Run with Python and PyYAML. This command reads files and writes JSON to stdout.
It does not embed, approve, or insert documents into a database.
"""

import hashlib
import json
import re
from datetime import date
from pathlib import Path

import yaml


CATEGORIES = {
    "K01": "festival_guide",
    "K02": "accessibility",
    "K03": "festival_safety",
    "K04": "companion_safety",
    "K05": "app_guide",
}
ROOT = Path(__file__).resolve().parent / "pending"
FRONT_MATTER = re.compile(r"\A---[ \t]*\n(.*?)^---[ \t]*\n", re.M | re.S)
COMMENT = re.compile(r"<!--(.*?)-->", re.S)
SECTION = re.compile(r"^## (K\d{2}-\d+)\.[ \t]+(.+)$", re.M)
RECORD = re.compile(
    r"^-\s+record_key:\s+([a-z0-9-]+);\s+event_year:\s+(\d{4});\s+"
    r"valid_from:\s+(\S+);\s+valid_to:\s+(\S+)",
    re.M,
)
RECORD_REF = re.compile(r"\brecord_key: ([a-z0-9-]+)")
HTTPS = re.compile(r"""https://[^\s<>"'()[\]「」]+""")


def prepare(path: Path, category: str) -> list[dict]:
    source = path.read_text(encoding="utf-8-sig")
    header = FRONT_MATTER.match(source)
    if header is None:
        raise ValueError(f"{path.name}: missing YAML front matter")
    metadata = yaml.safe_load(header[1])
    if not isinstance(metadata, dict) or (
        metadata.get("category"), metadata.get("approval_status"), metadata.get("license_status")
    ) != (category, "pending", "pending_review"):
        raise ValueError(f"{path.name}: invalid draft metadata")

    body = source[header.end():]
    editions = {
        key: {"event_year": int(year), "valid_from": start, "valid_to": end}
        for comment in COMMENT.findall(body)
        for key, year, start, end in RECORD.findall(comment)
    }
    body = COMMENT.sub("", body)
    records = {}
    seen_sections = set()
    sections = list(SECTION.finditer(body))
    if not sections:
        raise ValueError(f"{path.name}: no question sections")
    for index, section in enumerate(sections):
        section_id, title = section.groups()
        if not section_id.startswith(path.name[:3] + "-") or section_id in seen_sections:
            raise ValueError(f"{path.name}: unexpected or duplicate section {section_id}")
        seen_sections.add(section_id)
        end = sections[index + 1].start() if index + 1 < len(sections) else len(body)
        text = body[section.end():end].strip()
        if not text:
            raise ValueError(f"{path.name}: empty section {section_id}")
        key = metadata["document_key"]
        extra = {}
        chunk_scope = {}
        if category == "accessibility" and text.startswith("**적용 지역:** 서울\n"):
            chunk_scope["region"] = "seoul"
        if category == "festival_guide":
            refs = set(RECORD_REF.findall(text))
            if len(refs) != 1 or not refs <= editions.keys():
                raise ValueError(f"{path.name}: invalid edition mapping in {section_id}")
            key = refs.pop()
            extra = editions[key]
            text = re.sub(r" · `record_key: [a-z0-9-]+`", "", text)
        content = f"{title}\n\n{text}"
        chunk = {
            "section_id": section_id,
            "content": content,
            "checksum": hashlib.sha256(content.encode("utf-8")).hexdigest(),
            "source_urls": list(dict.fromkeys(HTTPS.findall(content))),
            **chunk_scope,
        }
        record = records.setdefault(
            key, {"metadata": metadata | extra | {"document_key": key}, "chunks": []}
        )
        record["chunks"].append(chunk)

    if category == "festival_guide" and records.keys() != editions.keys():
        raise ValueError(f"{path.name}: some editions have no sections")
    for record in records.values():
        checksums = [chunk["checksum"] for chunk in record["chunks"]]
        if len(checksums) != len(set(checksums)):
            raise ValueError(f"{path.name}: duplicate chunks")
    return list(records.values())


def main() -> None:
    records = []
    for prefix, category in CATEGORIES.items():
        paths = list(ROOT.glob(f"{prefix}_*.md"))
        if len(paths) != 1:
            raise SystemExit(f"Expected exactly one Markdown draft for {prefix}")
        records.extend(prepare(paths[0], category))
    keys = [record["metadata"]["document_key"] for record in records]
    if len(keys) != len(set(keys)):
        raise SystemExit("Duplicate document keys")
    print(json.dumps(records, ensure_ascii=False, indent=2, default=date.isoformat))


if __name__ == "__main__":
    main()
