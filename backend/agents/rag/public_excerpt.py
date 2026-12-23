"""Reviewed public lines shared by relevance selection and answer extraction."""

import re

_PUBLIC_NOTE = re.compile(
    r"^-[ \t]*\*\*(?:안내|행동|행동요령|대응|주의|주의사항|안전 안내|후속 조치|답변|확인 필요|긴급|"
    r"핵심 안내|현재 확인된 내용|공식 확인|바로 할 일|유의사항|즉시 행동|예방|안내 한계|확인 방법|단계|이용 방법)[ \t]*[:：]?\*\*[ \t]*[:：]?[ \t]*([^\r\n]+)\r?$", re.M
)


def public_excerpt(content: str) -> str:
    return "\n".join(line.strip() for line in _PUBLIC_NOTE.findall(content) if line.strip())
