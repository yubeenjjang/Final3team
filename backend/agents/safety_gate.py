"""Deterministic emergency notice before offline Supervisor/RAG dispatch.

The matcher is intentionally conservative and runs before A06 retrieval.
"""

from __future__ import annotations

import re


_IMMEDIATE_THREAT = re.compile(
    r"(?:누가|사람이|모르는\s*사람이)\s*(?:(?:저를|나를|계속)\s*)?"
    r"(?:따라와요|따라오고\s*있어요|쫓아와요|쫓아오고\s*있어요)"
    r"|(?:지금|현재)\s*(?:위협|폭행|성추행)(?:을|를)?\s*(?:받고|당하고)\s*있(?:어요|습니다|어)(?![가-힣])"
    r"|(?:계속\s*따라와|계속\s*쫓아와)(?:요|[.!?]|$)"
    r"|(?:살려주세요|도와주세요)[.!\s]*(?:누가\s*)?(?:따라와요|쫓아와요|위협해요)"
    r"|(?:지금|현재).{0,20}(?:위협|협박).{0,20}(?:따라오라|따라가라)"
    r"|(?:지금|현재|눈앞에서|축제장에서|옆에서).{0,35}(?:난동을?\s*(?:부리|피우)|폭행(?:하|을\s*하)|흉기(?:를|로)|불법\s*촬영(?:하|을\s*하)|몰래\s*촬영(?:하|을\s*하)|몰카(?:를)?\s*찍)"
)

_IMMEDIATE_RESCUE = re.compile(
    r"(?:지금|현재|축제장에서)\s*(?:불이\s*났|불이\s*나고|연기가\s*가득)"
    r"|(?:사람이|옆 사람이)\s*쓰러졌는데\s*반응이\s*없"
    r"|(?:지금|현재)\s*(?:숨을\s*못\s*쉬|호흡을\s*못\s*해)"
    r"|(?:인파|군중|사람들)(?:에|에게|\s*사이에서).{0,35}(?:숨이\s*막혀|숨을\s*못\s*쉬)(?:요|[.!?]|$)"
)
_RESCUE_NOTICE = "119에 전화하세요. 주변 안전요원에게 즉시 도움을 요청하고 안전을 확보하세요."

EMERGENCY_NOTICE = (
    "지금 안전한 곳으로 이동하세요. 112에 전화하세요. "
    "말하기 어려우면 112로 문자 신고하세요. 주변 안전요원에게도 도움을 요청하세요. "
    "안전해진 뒤 앱에서 신고하세요."
)


def emergency_notice(message: str) -> str | None:
    """Return fixed guidance for explicit immediate threats, without any I/O."""
    if not isinstance(message, str):
        raise ValueError("message must be a string")
    if _IMMEDIATE_THREAT.search(message):
        return EMERGENCY_NOTICE + (" " + _RESCUE_NOTICE if _IMMEDIATE_RESCUE.search(message) else "")
    if _IMMEDIATE_RESCUE.search(message):
        return _RESCUE_NOTICE
    return None
