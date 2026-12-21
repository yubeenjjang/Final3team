"""규칙 점수의 원문 근거를 추천 카드의 문장으로 바꾼다."""

from collections.abc import Iterable
from string import ascii_letters, digits

from .classifier import Evidence

QUOTE_LIMIT = 300
PET_QUOTE_KINDS = frozenset({"pet_allow", "pet_park", "pet_facility"})
QUOTE_KINDS = PET_QUOTE_KINDS | {"word", "title_kid"}
NON_NOUN_WORDS = frozenset({
    "거닐며", "걷고", "걷는", "걸으며", "놀이로", "달리며", "달콤한", "만드는",
    "만들어보는", "맛보고", "맛보는", "맛있는", "먹고", "미디어아트로", "배우고",
    "배우는", "배울", "산책하는", "전시는", "참가자들이", "탐방하며", "펼쳐지며",
})


def josa_i_ga(word: str) -> str:
    for char in reversed(word):
        if "가" <= char <= "힣":
            return "이" if (ord(char) - ord("가")) % 28 else "가"
        if char in digits:
            return "이" if char in "013678" else "가"
        if char in ascii_letters:
            return "이" if char.upper() in "LMNR" else "가"
    return "이(가)"


def _sentence(evidence: Evidence) -> str | None:
    kind = evidence["kind"]
    if kind == "kid_target":
        return "어린이 대상 프로그램이 안내돼 있어요"
    if kind == "subway":
        return f"지하철역에서 약 {evidence['value']}m 거리예요"
    if kind == "pet_eco":
        return "자연·생태 축제예요"

    if kind not in QUOTE_KINDS or not evidence["word"]:
        return None
    word = evidence["word"][:QUOTE_LIMIT]
    subject = f"'{word}' 같은 표현이" if word in NON_NOUN_WORDS else f"'{word}'{josa_i_ga(word)}"
    if kind == "title_kid" or (kind in {"word", "pet_allow"} and evidence["field"] == "title"):
        return f"축제 이름에 {subject} 들어가 있어요"
    if kind == "pet_park":
        return f"행사 장소에 {subject} 있어요"
    return f"공식 안내에 {subject} 있어요"


def build_reasons(evidence: Iterable[Evidence]) -> list[str]:
    reasons: list[str] = []
    for item in evidence:
        sentence = _sentence(item)
        if sentence and sentence not in reasons:
            reasons.append(sentence)
            if len(reasons) == 3:
                break
    return reasons
