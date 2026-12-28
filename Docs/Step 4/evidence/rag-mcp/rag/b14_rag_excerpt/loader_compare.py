"""B-14: 같은 PDF·manifest를 두 적재기(prepare 단계만)로 준비해 청크 수·교체 절·공개 문구 밖 본문을 비교. DB·임베딩·외부 호출 0회.
사용: python loader_compare.py <main 적재기.py> <9bb87fd7 적재기.py> <pending 폴더> <출력.json>"""
import importlib.util, json, sys
from pathlib import Path
def load(p):
    s = importlib.util.spec_from_file_location(Path(p).stem, p); m = importlib.util.module_from_spec(s); s.loader.exec_module(m); return m
pkg = Path(sys.argv[3]); man = json.loads((pkg / "manifest.json").read_text())
pub = {s["id"]: " ".join(s["public_text"].split()) for d in man["documents"] for s in d.get("sections", []) if s.get("public_text")}
out = {}
for name, path in (("main", sys.argv[1]), ("r01_9bb87fd7", sys.argv[2])):
    docs = load(path).prepare(pkg)
    chunks = [c for d in docs for c in d["chunks"]]
    no_pub = [c["section_id"] for c in chunks if c["section_id"] not in pub]
    longer = [c["section_id"] for c in chunks if c["section_id"] in pub and len(" ".join(c["content"].split())) > len(pub[c["section_id"]]) + len(c["section_id"]) + 80]
    out[name] = {"documents": len(docs), "chunks": len(chunks), "retired_sections": sum(len(d.get("retired_section_ids") or []) for d in docs),
                 "chunks_without_public_text": len(no_pub), "chunks_much_longer_than_public_text": len(longer),
                 "without_public_text_ids": no_pub}
    print(name, {k: v for k, v in out[name].items() if k != "without_public_text_ids"})
json.dump(out, open(sys.argv[4], "w"), ensure_ascii=False, indent=1)
