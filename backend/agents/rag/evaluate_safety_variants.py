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
