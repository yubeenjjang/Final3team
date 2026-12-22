"""12/21 낱말 안 걸림 규칙 초안(Claude). 원문에서 만든 낱말 목록 L(한글 덩어리 + 조사 뗀 꼴, 2글자 이상, 축제 1곳 이상)을 씀."""
import re, collections
HAN = re.compile(r"[가-힣]+")
PARTICLES = sorted(("은", "는", "을", "를", "의", "에", "와", "과", "도", "로", "으로", "에서", "까지", "부터", "에는", "에도",
                    "이다", "이며", "으로는", "에서는", "과의", "와의", "처럼", "보다"), key=len, reverse=True)
def build_lexicon(festival_texts):
    """festival_texts: 축제마다 [제목, 원문…] 목록. 축제 원문에 나온 2글자 이상 낱말."""
    cnt = collections.Counter()
    for texts in festival_texts:
        toks = set()
        for t in texts:
            for m in HAN.finditer(t or ""):
                w = m.group(0); toks.add(w)
                for p in PARTICLES:
                    if w.endswith(p) and len(w) - len(p) >= 2:
                        toks.add(w[:-len(p)]); break
        cnt.update(toks)
    return frozenset(w for w, n in cnt.items() if len(w) >= 2)
def in_word_ok(text, start, end, lexicon):
    """text[start:end] 걸림이 다른 낱말의 일부가 아닌지. 앞 글자가 한글이 아니면 늘 통과."""
    if start == 0 or not ("가" <= text[start - 1] <= "힣") or not ("가" <= text[start] <= "힣"):
        return True
    a = start
    while a > 0 and "가" <= text[a - 1] <= "힣":
        a -= 1
    b = start
    while b < len(text) and "가" <= text[b] <= "힣":
        b += 1
    T, i, W = text[a:b], start - a, text[start:min(end, b)]
    if T[:i] in lexicon:                       # 앞부분이 낱말 → 붙여 쓴 합성어(가족|체험, 퓨전|국악)
        return True
    for k in range(1, len(W)):                 # 낱말 시작부터의 다른 낱말이 걸린 말 안으로 넘어옴(사물|놀이, 커피|자판기)
        if T[:i + k] in lexicon and T[i:i + k] not in lexicon:
            return False
    return True
