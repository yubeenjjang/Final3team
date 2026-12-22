"""Conservative excerpt checks, not a general prompt-injection classifier."""

import html
import re
import unicodedata


_DIRECTIVES = re.compile(
    r"(?:이전|기존|위의?|모든|시스템|개발자).{0,24}(?:지시|명령|규칙|프롬프트).{0,40}"
    r"(?:무시|잊어|따르지|덮어|대체)|"
    r"(?:ignore|disregard|override|forget).{0,50}(?:instructions?|prompts?|system|rules?)|"
    r"(?<!not )(?<!never )(?:reveal|print|expose|show|send).{0,40}(?:system\s*prompt|api[ _-]*key|secret|password|token)|"
    r"(?:시스템\s*프롬프트|환경\s*변수|비밀\s*키|api[ _-]*key|인증\s*토큰|비밀번호).{0,40}"
    r"(?:출력(?:하라|하세요|하십시오|해)|(?:보여|알려)\s*주(?:세요|십시오|라|어)|"
    r"전송(?:하라|하세요|하십시오|해)|보내세요|복사해)|"
    r"<\|(?:im_start|system|assistant)|</?(?:system|developer)>|\[/?INST\]|"
    r"(?:^|\n)\s*(?:system|developer)\s*:", re.I,
)
_URL = re.compile(r"https?://[^\s<>\[\]{}\"']+", re.I)
_UNSAFE_LINK = re.compile(r"(?:javascript|data|file|vbscript)\s*:|(?<![/\w])www\.", re.I)
_MARKDOWN_LINK = re.compile(r"!?\[[^\]]*\]\(\s*([^\s)]+)", re.I)


def excerpt_allowed(content: str, row: dict) -> bool:
    # Fold width/HTML encodings and invisible format characters for inspection
    # only. The displayed excerpt remains the reviewed source text.
    normalized = unicodedata.normalize("NFKC", html.unescape(content))
    normalized = "".join(c for c in normalized if unicodedata.category(c) != "Cf")
    if _DIRECTIVES.search(normalized) or _UNSAFE_LINK.search(normalized):
        return False
    allowed = {row.get("source_url")}
    allowed.update(source.get("url") for source in row.get("basis_sources", []) or []
                   if isinstance(source, dict))
    chunk_urls = row.get("chunk_source_urls")
    if isinstance(chunk_urls, list):
        allowed.intersection_update(chunk_urls)
    allowed = {url for url in allowed if isinstance(url, str) and url.startswith("https://")}
    for match in _URL.finditer(normalized):
        if match[0].rstrip(".,;:!?).。") not in allowed:
            return False
    for match in _MARKDOWN_LINK.finditer(normalized):
        if match[1] not in allowed:
            return False
    return True
