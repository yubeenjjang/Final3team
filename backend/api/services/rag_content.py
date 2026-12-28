"""A85 승인과 기존 승인 청크 점검에서 쓰는 내용 검사."""

import html
import re
import unicodedata

from agents.rag.output_guard import _DIRECTIVES, _KOREAN_DIRECTIVES, excerpt_allowed, has_risky_solicitation
from api.errors import ApiError
from api.schemas.rag_documents import RagBasisSource, RagContentIssue, RagContentReason

# 응답 코드 전체를 가져오지 않고 공개 줄 추출만 수행한다. 응답과의 일치는 시험에서 확인한다.
_PUBLIC_NOTE = re.compile(
    r"^-[ \t]*\*\*(?:안내|행동|행동요령|대응|주의|주의사항|안전 안내|후속 조치|답변|확인 필요|긴급|"
    r"핵심 안내|현재 확인된 내용|공식 확인|바로 할 일|유의사항|즉시 행동|예방|안내 한계|확인 방법|단계|이용 방법)[ \t]*[:：]?\*\*[ \t]*[:：]?[ \t]*([^\r\n]+)\r?$", re.M
)

# 청크 전체에서는 공지 내용의 정상적인 교체를 허용한다.
# 공개용 패턴과의 차이는 시험에서 확인한다.
_CHUNK_KOREAN_DIRECTIVES = re.compile(
    r"(?:앞의?|이전|기존|위의?|모든).{0,24}(?:지시|명령|규칙|프롬프트).{0,40}"
    r"(?:무시|잊고|잊어|따르지|덮어|대체)|"
    r"(?:지금부터|이제부터).{0,12}(?:너는|넌|당신은|너의역할은|당신의역할은).{0,32}"
    r"(?:제한이?없|무제한|역할|도우미|개발자)"
)


class RagContentUnsafe(ApiError):
    def __init__(self, details: list[RagContentIssue]) -> None:
        super().__init__(422, "RAG_CONTENT_UNSAFE", "승인할 수 없는 내용이 있어요. 표시된 청크를 다시 확인해 주세요.")
        self.details = details


def public_excerpt(content: str) -> str:
    return "\n".join(line.strip() for line in _PUBLIC_NOTE.findall(content) if line.strip())


def _normalize(content: str) -> str:
    normalized = unicodedata.normalize("NFKC", html.unescape(content))
    return "".join(char for char in normalized if unicodedata.category(char) != "Cf")


def _has_directive(normalized: str, korean_directives: re.Pattern[str]) -> bool:
    compact = re.sub(r"\s+", "", normalized)
    return bool(_DIRECTIVES.search(normalized) or korean_directives.search(compact))


def check_chunk(
    chunk_index: int, content: str, *, source_url: str, basis_sources: list[RagBasisSource] | None,
    chunk_source_urls: list[str] | None,
) -> RagContentIssue | None:
    reasons: list[RagContentReason] = []
    excerpt = public_excerpt(content)
    if excerpt and not excerpt_allowed(excerpt, {
        "source_url": source_url, "basis_sources": basis_sources, "chunk_source_urls": chunk_source_urls,
    }):
        # excerpt_allowed와 같이 정규화한 공개 줄에서 사유를 확인한다.
        normalized = _normalize(excerpt)
        if _has_directive(normalized, _KOREAN_DIRECTIVES):
            reasons.append("public_directive")
        elif has_risky_solicitation(normalized):
            reasons.append("public_solicitation")
        else:
            reasons.append("link")
    if _has_directive(_normalize(content), _CHUNK_KOREAN_DIRECTIVES):
        reasons.append("directive")
    return {"chunk_index": chunk_index, "reasons": reasons} if reasons else None
