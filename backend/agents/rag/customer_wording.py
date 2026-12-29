"""Present verified public excerpts in polite Korean without adding facts.

Keep retrieval, public-line boundaries, source validation and attribution intact.
These rules apply only after evidence and the original excerpt are accepted.
"""
import re

_PLAIN_LANGUAGE = {
    "출발지부터 관람 구역까지 단차 없는 연속 동선이 있는지 확인한다.":
        "휠체어로 방문하신다면 출발지부터 관람 구역까지 계단이나 턱 없이 이동할 수 있는지 확인해 주세요.",
    "출입구의 경사로·폭, 바닥 상태, 이동 중 계단 유무와 장애인 화장실 위치를 함께 확인한다.":
        "출입구 경사로의 폭과 바닥 상태, 이동 중 계단이 있는지, 장애인 화장실은 어디에 있는지도 함께 확인해 주세요.",
    "주최 측의 무장애 동선과 해당 회차 출입구 운영 정보를 요청한다.":
        "자세한 이동 경로와 이용 가능한 출입구는 방문할 축제의 운영팀에 문의해 주세요.",
    "경사로가 하나 있다고 해서 전체 동선이 이용 가능하다고 단정하지 않는다.":
        "입구에 경사로가 있어도 중간에 계단이 있을 수 있으니, 전체 이동 경로를 확인해 주세요.",
}
_ENDINGS = {
    "확인한다": "확인해 주세요", "문의한다": "문의해 주세요", "요청한다": "요청해 주세요",
    "살핀다": "살펴보세요", "따른다": "따라 주세요", "이용한다": "이용해 주세요",
    "알린다": "알려 주세요", "신고한다": "신고해 주세요", "조회한다": "조회해 주세요",
    "접수한다": "접수해 주세요", "확정한다": "확정해 주세요", "정한다": "정해 주세요",
    "줄인다": "줄여 주세요", "쉰다": "쉬어 주세요", "피한다": "피해 주세요",
    "중단한다": "중단해 주세요", "식힌다": "식혀 주세요", "묻는다": "물어보세요",
    "세운다": "세워 주세요", "반영한다": "반영해 주세요",
    "우선한다": "우선해 주세요", "만난다": "만나 주세요",
    "안내한다": "안내해요", "제공한다": "제공해요", "뜻한다": "뜻해요",
    "의미한다": "의미해요", "판단한다": "판단해요", "받는다": "받아요",
    "설계되었다": "설계되어 있어요", "달라진다": "달라져요", "다르다": "달라요",
    "별개다": "별개예요", "중심이다": "중심이에요", "지표다": "지표예요",
    "것이다": "것이에요", "우선이다": "우선이에요",
    "아니다": "아니에요", "없다": "없어요", "있다": "있어요",
    "않는다": "않아요", "않았다": "않았어요", "못했다": "못했어요",
    "이다": "이에요", "한다": "해요",
}
_SENTENCE_END = re.compile(
    "(" + "|".join(re.escape(value) for value in sorted(_ENDINGS, key=len, reverse=True))
    + r")(?=[.!?](?:\s|$))"
)


def customer_wording(text: str) -> str:
    for original, replacement in _PLAIN_LANGUAGE.items():
        text = text.replace(original, replacement)
    parts = re.split(r"(https?://\S+)", text)
    return "".join(part if index % 2 else _SENTENCE_END.sub(
        lambda match: _ENDINGS[match.group()], part
    ) for index, part in enumerate(parts))
