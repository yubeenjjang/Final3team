"""Deterministic emergency notice before offline Supervisor/RAG dispatch.

This narrow matcher is intentionally conservative. The live A06 entry point and
screen actions require a separate API/UI contract.
"""

from __future__ import annotations

import re


_IMMEDIATE_THREAT = re.compile(
    r"(?:누가|사람이|모르는\s*사람이)\s*(?:(?:저를|나를|계속)\s*)?"
    r"(?:따라와요|따라오고\s*있어요|쫓아와요|쫓아오고\s*있어요)"
    r"|(?:지금|현재)\s*(?:위협받고|폭행당하고|성추행당하고)\s*있어요"
    r"|(?:살려주세요|도와주세요)[.!\s]*(?:누가\s*)?(?:따라와요|쫓아와요|위협해요)"
)

EMERGENCY_NOTICE = (
    "지금 안전한 곳으로 이동하세요. 바로 112에 전화하세요. "
    "말하기 어려우면 112로 문자 신고하세요. 안전해진 뒤 앱에서 신고하세요."
)


def emergency_notice(message: str) -> str | None:
    """Return fixed guidance for explicit immediate threats, without any I/O."""
    if not isinstance(message, str):
        raise ValueError("message must be a string")
    return EMERGENCY_NOTICE if _IMMEDIATE_THREAT.search(message) else None
