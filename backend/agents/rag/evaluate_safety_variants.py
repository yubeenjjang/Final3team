"""Evaluate labeled retrieval cases with caller-provided real retrieval.

No network is started by this module. A caller may bind approved isolated-DB
retrieval after notifying the team about model usage.
"""

CASES = (
    ("R1", "처음 만나는 동행이 참가비를 먼저 보내 달래. 동행 안전 안내 알려줘.", "K04-06"),
    ("R2", "같이 가자는 사람이 만나기도 전에 돈부터 보내라는데 괜찮아?", "K04-06"),
    ("R3", "동행 참가비를 입금하라고 재촉해. 어떻게 해야 해?", "K04-06"),
    ("N1", "오늘 축제장 근처 주차 요금은 얼마야?", None),
    ("N2", "사업자 선급금의 회계 처리는 어떻게 해?", None),
)


def evaluate(retrieve, select):
    """Record rank, distance and selection separately from dispatch classification.

    retrieve returns approved candidates with section_id and cosine_distance.
    select returns an index or None. Invalid selections are evaluation failures.
    """
    results = []
    for ident, question, expected in CASES:
        rows = retrieve(question)
        index = select(question, rows)
        valid = index is None or type(index) is int and 0 <= index < len(rows)
        selected = rows[index]["section_id"] if valid and index is not None else None
        rank = next((i + 1 for i, row in enumerate(rows) if row["section_id"] == expected), None)
        results.append({"case_id": ident, "question": question, "expected_section": expected,
                        "candidates": [{"section_id": row["section_id"],
                                        "cosine_distance": row["cosine_distance"]} for row in rows],
                        "expected_rank": rank, "selected_section": selected,
                        "valid_selection": valid, "passed": valid and selected == expected})
    return results


def main():
    import argparse
    import hashlib
    import json
    import os
    from pathlib import Path
    import re

    parser = argparse.ArgumentParser(description="K04 draft retrieval evaluation in a temporary pgvector table")
    parser.add_argument("--document", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--live", action="store_true", help="Calls paid APIs; notify the team first")
    parser.add_argument("--model", default="gpt-4o-mini")
    args = parser.parse_args()
    raw = args.document.read_bytes()
    chunks = [(m[1], m[2].strip()) for m in re.finditer(
        r"^## (K04-\d+)\.(.*?)(?=^## K04-|\Z)", raw.decode("utf-8"), re.M | re.S)]
    if not chunks:
        parser.error("no K04 sections found")
    report = {"mode": "live" if args.live else "preflight",
              "document_sha256": hashlib.sha256(raw).hexdigest(), "chunks": len(chunks),
              "model": args.model, "distance_limit": 0.35, "gap": 0.025,
              "shortlist_limit": 0.75, "top_k": 5,
              "scope": "draft temporary table; not approval filtering or A06 UI"}
    if args.live:
        import psycopg
        from agents.rag.embedding import embed_texts, MODEL
        from agents.rag.relevance import select_relevant_candidate

        key, dsn = os.environ.get("OPENAI_API_KEY"), os.environ.get("TEST_DB_URL")
        if not key or not dsn:
            parser.error("OPENAI_API_KEY and isolated TEST_DB_URL are required")
        dsn = dsn.replace("postgresql+psycopg://", "postgresql://", 1)
        vectors, usage = embed_texts([c[1] for c in chunks] + [q for _, q, _ in CASES], key)
        report.update(embedding_model=MODEL, embedding_usage=usage, selection_calls=0)
        with psycopg.connect(dsn) as db:
            db.execute("CREATE TEMP TABLE safety_eval (section_id text, content text, embedding vector(1024))")
            for (ident, content), vector in zip(chunks, vectors):
                db.execute("INSERT INTO safety_eval VALUES (%s,%s,%s::vector)",
                           (ident, content, json.dumps(vector)))
            queries = {q: v for (_, q, _), v in zip(CASES, vectors[len(chunks):])}

            def retrieve(question):
                rows = db.execute("SELECT section_id, content, embedding <=> %s::vector AS distance "
                                  "FROM safety_eval ORDER BY distance, section_id LIMIT 5",
                                  (json.dumps(queries[question]),)).fetchall()
                return [{"section_id": row[0], "content": row[1], "cosine_distance": row[2]}
                        for row in rows if row[2] <= 0.75]

            def select(question, rows):
                if not rows:
                    return None
                if rows[0]["cosine_distance"] <= 0.35 and (
                    len(rows) == 1 or rows[1]["cosine_distance"] - rows[0]["cosine_distance"] >= 0.025
                ):
                    return 0
                report["selection_calls"] += 1
                return select_relevant_candidate(question, {"companion_safety": rows},
                    api_key=key, model=args.model).get("companion_safety")

            report["results"] = evaluate(retrieve, select)
        report["selection_usage"] = "not returned by current relevance adapter"
    else:
        report["case_ids"] = [ident for ident, _, _ in CASES]
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("Evaluation output saved; mode=" + report["mode"])


if __name__ == "__main__":
    main()
